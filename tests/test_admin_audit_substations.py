from datetime import date
import pytest
from fastapi import status
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

# Disable SpatiaLite DDL triggers in SQLite for in-memory testing
import geoalchemy2.admin.dialects.sqlite as sqlite_admin
sqlite_admin.after_create = lambda *args, **kwargs: None
sqlite_admin.before_drop = lambda *args, **kwargs: None

from backend.src.database import Base, get_db
from backend.src.helpers.auth import hash_password
from backend.src.main import app
from backend.src.models import AuditLog, Feeder, Permission, Role, Substation, User

SQLALCHEMY_TEST_DATABASE_URL = "sqlite:///:memory:"

test_engine = create_engine(
    SQLALCHEMY_TEST_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)


@event.listens_for(test_engine, "connect")
def setup_sqlite_spatial_functions(dbapi_connection, connection_record):
    """Registers lightweight spatial stubs for in-memory SQLite test execution."""
    dbapi_connection.create_function("GeomFromEWKT", 1, lambda x: x)
    dbapi_connection.create_function("AsEWKB", 1, lambda x: x)
    dbapi_connection.create_function("ST_AsBinary", 1, lambda x: x)

TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)


@pytest.fixture(scope="function")
def db_session():
    Base.metadata.create_all(bind=test_engine)
    db = TestingSessionLocal()
    try:
        perm = Permission(name="substations:read", description="Read telemetry")
        role_admin = Role(name="Admin", description="Administrator", permissions=[perm])
        role_engineer = Role(name="Engineer", description="Field Engineer", permissions=[perm])
        role_tech = Role(name="Technician", description="Field Technician", permissions=[perm])
        db.add_all([perm, role_admin, role_engineer, role_tech])
        db.flush()

        admin = User(
            email="admin@gridguard.io",
            full_name="Grid Admin",
            hashed_password=hash_password("AdminPass123!"),
            role_id=role_admin.id,
            is_active=True,
        )
        engineer = User(
            email="engineer@gridguard.io",
            full_name="Lead Engineer",
            hashed_password=hash_password("EngineerPass123!"),
            role_id=role_engineer.id,
            is_active=True,
        )
        tech = User(
            email="tech@gridguard.io",
            full_name="Field Tech",
            hashed_password=hash_password("TechPass123!"),
            role_id=role_tech.id,
            is_active=True,
        )
        tech.substation_id = 1
        db.add_all([admin, engineer, tech])
        db.flush()

        sub1 = Substation(
            id=1,
            name="Cairo North Substation",
            code="SUB-CAI-01",
            location="Cairo North Grid Zone",
            voltage_level_kv=220.0,
            status="OPERATIONAL",
            created_by_id=admin.id,
        )
        sub2 = Substation(
            id=2,
            name="Alexandria West Substation",
            code="SUB-ALX-02",
            location="Alexandria Coastal Corridor",
            voltage_level_kv=220.0,
            status="OPERATIONAL",
            created_by_id=admin.id,
        )
        db.add_all([sub1, sub2])
        db.flush()

        feeder1 = Feeder(
            name="Feeder 33kV-A",
            code="FDR-A1",
            voltage_level_kv=33.0,
            nominal_capacity_mva=45.0,
            substation_id=sub1.id,
        )
        db.add(feeder1)
        db.commit()

        yield db
    finally:
        db.close()
        Base.metadata.drop_all(bind=test_engine)


@pytest.fixture(autouse=True)
def mock_redis(monkeypatch):
    import fakeredis
    from backend.src.helpers import login_protection, token_blacklist

    fake_redis = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(login_protection, "redis_client", fake_redis)
    monkeypatch.setattr(token_blacklist, "redis_client", fake_redis)
    return fake_redis


@pytest.fixture(scope="function")
def client(db_session):
    def override_get_db():
        try:
            yield db_session
        finally:
            pass

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def _login(client: TestClient, email: str, password: str) -> str:
    resp = client.post(
        "/auth/login",
        json={"email": email, "password": password},
    )
    assert resp.status_code == status.HTTP_200_OK, resp.text
    return resp.json()["access_token"]


def test_admin_users_directory_and_logout_audit(client: TestClient):
    admin_token = _login(client, "admin@gridguard.io", "AdminPass123!")
    eng_token = _login(client, "engineer@gridguard.io", "EngineerPass123!")
    tech_token = _login(client, "tech@gridguard.io", "TechPass123!")

    # Admin & Engineer can list users; Technician is forbidden
    r_admin = client.get(
        "/auth/users",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert r_admin.status_code == status.HTTP_200_OK
    assert len(r_admin.json()) == 3

    r_filtered = client.get(
        "/auth/users?role=Technician",
        headers={"Authorization": f"Bearer {eng_token}"},
    )
    assert r_filtered.status_code == status.HTTP_200_OK
    assert [u["email"] for u in r_filtered.json()] == ["tech@gridguard.io"]

    r_tech = client.get(
        "/auth/users",
        headers={"Authorization": f"Bearer {tech_token}"},
    )
    assert r_tech.status_code == status.HTTP_403_FORBIDDEN

    # Logout emits AUTH_LOGOUT audit record
    r_logout = client.post(
        "/auth/logout",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert r_logout.status_code == status.HTTP_200_OK

    # Re-login as Admin and verify audit logs contain AUTH_LOGIN and AUTH_LOGOUT
    admin_token2 = _login(client, "admin@gridguard.io", "AdminPass123!")
    logs_resp = client.get(
        "/audit-logs?action_type=AUTH_LOGOUT",
        headers={"Authorization": f"Bearer {admin_token2}"},
    )
    assert logs_resp.status_code == status.HTTP_200_OK
    assert logs_resp.json()["total"] >= 1


def test_substations_admin_vs_scoped_tenant_isolation(client: TestClient):
    admin_token = _login(client, "admin@gridguard.io", "AdminPass123!")
    tech_token = _login(client, "tech@gridguard.io", "TechPass123!")

    # Admin sees all substations across zones
    r_all = client.get(
        "/substations",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert r_all.status_code == status.HTTP_200_OK
    subs = r_all.json()
    assert len(subs) == 2
    assert subs[0]["feeder_count"] == 1

    r_detail = client.get(
        "/substations/1",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert r_detail.status_code == status.HTTP_200_OK
    assert len(r_detail.json()["feeders"]) == 1
    assert r_detail.json()["feeders"][0]["code"] == "FDR-A1"

    # Scoped Technician only sees assigned substation 1 and receives 403 on substation 2
    r_tech_list = client.get(
        "/substations",
        headers={"Authorization": f"Bearer {tech_token}"},
    )
    assert r_tech_list.status_code == status.HTTP_200_OK
    assert [s["id"] for s in r_tech_list.json()] == [1]

    r_tech_forbidden = client.get(
        "/substations/2",
        headers={"Authorization": f"Bearer {tech_token}"},
    )
    assert r_tech_forbidden.status_code == status.HTTP_403_FORBIDDEN


def test_asset_and_work_order_lifecycle_generates_immutable_audit_logs(
    client: TestClient,
    db_session,
):
    admin_token = _login(client, "admin@gridguard.io", "AdminPass123!")
    eng_token = _login(client, "engineer@gridguard.io", "EngineerPass123!")
    tech_token = _login(client, "tech@gridguard.io", "TechPass123!")

    # 1. Create asset
    create_asset = client.post(
        "/assets",
        json={
            "asset_id": "AST-TRF-900",
            "name": "Main Grid Step-Down TX",
            "asset_type": "Transformer",
            "substation_id": 1,
            "manufacturer": "ABB",
            "model_number": "RESI-220",
            "health_score": 98.0,
            "status": "Active",
            "location": {"latitude": 30.0444, "longitude": 31.2357},
        },
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert create_asset.status_code == status.HTTP_201_CREATED, create_asset.text
    created_asset = create_asset.json()

    # 2. Update asset
    update_asset = client.put(
        f"/assets/{created_asset['id']}",
        json={"status": "Maintenance", "health_score": 76.0},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert update_asset.status_code == status.HTTP_200_OK

    # 3. Create Work Order referencing AST-TRF-900 -> Assign -> Progress -> Complete -> Verify
    create_wo = client.post(
        "/work-orders",
        json={
            "title": "Inspect Tap Changer Oil",
            "description": "High dissolved gas concentration alert.",
            "equipment_id": "AST-TRF-900",
            "priority": "High",
            "outage_cause": "Maintenance",
        },
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert create_wo.status_code == status.HTTP_201_CREATED, create_wo.text
    wo_id = create_wo.json()["id"]

    tech_user = db_session.query(User).filter(User.email == "tech@gridguard.io").first()
    assert tech_user is not None

    assign_wo = client.post(
        f"/work-orders/{wo_id}/assign",
        json={"technician_id": tech_user.id},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert assign_wo.status_code == status.HTTP_200_OK, assign_wo.text
    assert assign_wo.json()["work_order"]["status"] == "Assigned"

    start_wo = client.put(
        f"/work-orders/{wo_id}/status",
        json={"status": "In Progress", "resolution_notes": "Dispatch started"},
        headers={"Authorization": f"Bearer {tech_token}"},
    )
    assert start_wo.status_code == status.HTTP_200_OK, start_wo.text

    complete_wo = client.put(
        f"/work-orders/{wo_id}/status",
        json={"status": "Completed", "resolution_notes": "Tap changer calibrated"},
        headers={"Authorization": f"Bearer {tech_token}"},
    )
    assert complete_wo.status_code == status.HTTP_200_OK, complete_wo.text

    verify_wo = client.put(
        f"/work-orders/{wo_id}/status",
        json={"status": "Verified", "resolution_notes": "Supervisor sign-off"},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert verify_wo.status_code == status.HTTP_200_OK, verify_wo.text
    assert verify_wo.json()["status"] == "Verified"

    # 4. Verify non-Admin cannot read audit logs
    assert (
        client.get(
            "/audit-logs",
            headers={"Authorization": f"Bearer {eng_token}"},
        ).status_code
        == status.HTTP_403_FORBIDDEN
    )
    assert (
        client.get(
            "/audit-logs",
            headers={"Authorization": f"Bearer {tech_token}"},
        ).status_code
        == status.HTTP_403_FORBIDDEN
    )

    # 5. Admin inspects filtered audit logs
    today_iso = date.today().isoformat()
    audit_resp = client.get(
        f"/audit-logs?search=AST-TRF-900&date_from={today_iso}&date_to={today_iso}",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert audit_resp.status_code == status.HTTP_200_OK
    data = audit_resp.json()
    actions = {item["action_type"] for item in data["items"]}
    assert "ASSET_CREATE" in actions
    assert "ASSET_UPDATE" in actions
    assert "WORK_ORDER_CREATE" in actions

    update_entry = next(
        item for item in data["items"] if item["action_type"] == "ASSET_UPDATE"
    )
    assert update_entry["asset_id"] == created_asset["id"]
    assert update_entry["ip_address"] is not None
    assert update_entry["before_values"]["status"] == "Active"
    assert update_entry["after_values"]["status"] == "Maintenance"

    # Single log detail
    detail_resp = client.get(
        f"/audit-logs/{update_entry['id']}",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert detail_resp.status_code == status.HTTP_200_OK

    # 6. HTTP write methods against /audit-logs are disallowed (405)
    assert (
        client.delete(
            f"/audit-logs/{update_entry['id']}",
            headers={"Authorization": f"Bearer {admin_token}"},
        ).status_code
        == status.HTTP_405_METHOD_NOT_ALLOWED
    )
    assert (
        client.put(
            f"/audit-logs/{update_entry['id']}",
            json={"details": "tamper"},
            headers={"Authorization": f"Bearer {admin_token}"},
        ).status_code
        == status.HTTP_405_METHOD_NOT_ALLOWED
    )

    # 7. Database triggers strictly block UPDATE/DELETE mutations
    log_row = db_session.query(AuditLog).filter(AuditLog.id == update_entry["id"]).first()
    assert log_row is not None
    log_row.details = "tampered"
    with pytest.raises(DBAPIError, match="append-only"):
        db_session.flush()
    db_session.rollback()

    log_row = db_session.query(AuditLog).filter(AuditLog.id == update_entry["id"]).first()
    db_session.delete(log_row)
    with pytest.raises(DBAPIError, match="append-only"):
        db_session.flush()
    db_session.rollback()
