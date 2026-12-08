from datetime import datetime, timezone
import httpx
import pytest
from fastapi import status
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import geoalchemy2.admin.dialects.sqlite as sqlite_admin
sqlite_admin.after_create = lambda *args, **kwargs: None
sqlite_admin.before_drop = lambda *args, **kwargs: None

from backend.src.database import Base, get_db
from backend.src.helpers.auth import create_access_token, hash_password
from backend.src.main import app
from backend.src.models import Asset, Feeder, Permission, Role, Substation, User
from backend.src.routes.ai_assistant import get_ai_proxy_service
from backend.src.services.ai_proxy_service import AIProxyService

SQLALCHEMY_TEST_DATABASE_URL = "sqlite:///:memory:"

test_engine = create_engine(
    SQLALCHEMY_TEST_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)


@event.listens_for(test_engine, "connect")
def setup_sqlite_spatial_functions(dbapi_connection, connection_record):
    dbapi_connection.create_function("GeomFromEWKT", 1, lambda x: x)
    dbapi_connection.create_function("AsEWKB", 1, lambda x: x)
    dbapi_connection.create_function("ST_AsBinary", 1, lambda x: x)


TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)


@pytest.fixture(scope="function")
def db_session():
    Base.metadata.create_all(bind=test_engine)
    db = TestingSessionLocal()
    try:
        p_read = Permission(name="substations:read", description="Read substations")
        p_write = Permission(name="substations:write", description="Write substations")
        p_ctrl = Permission(name="grid:control", description="Grid control")
        p_alerts = Permission(name="alerts:view", description="View alerts")
        p_audit = Permission(name="audit:read", description="Audit logs")
        db.add_all([p_read, p_write, p_ctrl, p_alerts, p_audit])
        db.flush()

        role_admin = Role(
            name="Admin",
            description="Administrator",
            permissions=[p_read, p_write, p_ctrl, p_alerts, p_audit],
        )
        role_eng = Role(
            name="Engineer",
            description="Field Engineer",
            permissions=[p_read, p_write, p_ctrl, p_alerts],
        )
        role_tech = Role(
            name="Technician",
            description="Field Technician",
            permissions=[p_read, p_alerts],
        )
        db.add_all([role_admin, role_eng, role_tech])
        db.flush()

        admin = User(
            email="admin.engtest@gridguard.io",
            full_name="System Admin",
            hashed_password=hash_password("AdminPass123!"),
            role_id=role_admin.id,
            is_active=True,
        )
        engineer = User(
            email="eng.lead@gridguard.io",
            full_name="Eng. Nadia Ali",
            hashed_password=hash_password("EngineerPass123!"),
            role_id=role_eng.id,
            is_active=True,
        )
        scoped_engineer = User(
            email="eng.sub1@gridguard.io",
            full_name="Eng. Zone One",
            hashed_password=hash_password("EngineerPass123!"),
            role_id=role_eng.id,
            is_active=True,
        )
        scoped_engineer.substation_id = 1
        tech = User(
            email="tech.field@gridguard.io",
            full_name="Tech. Omar",
            hashed_password=hash_password("TechPass123!"),
            role_id=role_tech.id,
            is_active=True,
        )
        db.add_all([admin, engineer, scoped_engineer, tech])
        db.flush()

        sub1 = Substation(
            id=1,
            name="Cairo North Primary",
            code="SUB-CAI-01",
            location="Cairo",
            voltage_level_kv=220.0,
            status="OPERATIONAL",
            created_by_id=admin.id,
        )
        sub2 = Substation(
            id=2,
            name="Alexandria West Terminal",
            code="SUB-ALX-02",
            location="Alexandria",
            voltage_level_kv=132.0,
            status="OPERATIONAL",
            created_by_id=admin.id,
        )
        db.add_all([sub1, sub2])
        db.flush()

        feeder1 = Feeder(
            name="Feeder 33kV-1",
            code="FDR-101",
            voltage_level_kv=33.0,
            nominal_capacity_mva=45.0,
            substation_id=sub1.id,
        )
        db.add(feeder1)
        db.flush()

        asset_sub2 = Asset(
            asset_id="AST-ALX-200",
            name="Alexandria Bus Tie",
            asset_type="Switch",
            manufacturer="Siemens",
            substation_id=sub2.id,
            status="Active",
            health_score=95.0,
        )
        db.add(asset_sub2)
        db.commit()

        yield {
            "db": db,
            "admin": admin,
            "engineer": engineer,
            "scoped_engineer": scoped_engineer,
            "tech": tech,
        }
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


def _hdr(user: User) -> dict[str, str]:
    token = create_access_token(
        data={"sub": user.email, "user_id": user.id, "role": user.role.name}
    )
    return {"Authorization": f"Bearer {token}"}


def test_engineer_rbac_blocks_admin_routes_and_asset_deletion(db_session):
    def override_get_db():
        yield db_session["db"]

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as client:
        eng = db_session["engineer"]
        tech = db_session["tech"]
        admin = db_session["admin"]

        # 1. Engineer logs in via /auth/login & reads own profile
        login_res = client.post(
            "/auth/login",
            json={"email": eng.email, "password": "EngineerPass123!"},
        )
        assert login_res.status_code == status.HTTP_200_OK
        eng_hdr = {"Authorization": f"Bearer {login_res.json()['access_token']}"}
        me_res = client.get("/auth/me", headers=eng_hdr)
        assert me_res.status_code == status.HTTP_200_OK
        assert me_res.json()["role"] == "Engineer"

        # 2. Engineer cannot read Admin Audit Logs -> 403
        assert (
            client.get("/audit-logs", headers=eng_hdr).status_code
            == status.HTTP_403_FORBIDDEN
        )

        # 3. Engineer CAN create and update assets; Technician is blocked (403)
        asset_payload = {
            "asset_id": "AST-ENG-501",
            "name": "Cairo Main Step-Down TX",
            "asset_type": "Transformer",
            "manufacturer": "ABB",
            "model_number": "RESI-2500",
            "voltage_rating_kv": 33.0,
            "capacity_kva": 2500.0,
            "substation_id": 1,
        }
        assert (
            client.post("/assets", json=asset_payload, headers=_hdr(tech)).status_code
            == status.HTTP_403_FORBIDDEN
        )
        created = client.post("/assets", json=asset_payload, headers=eng_hdr)
        assert created.status_code == status.HTTP_201_CREATED
        created_id = created.json()["id"]

        assert (
            client.put(
                f"/assets/{created_id}",
                json={"status": "Maintenance"},
                headers=_hdr(tech),
            ).status_code
            == status.HTTP_403_FORBIDDEN
        )
        assert (
            client.put(
                f"/assets/{created_id}",
                json={"status": "Maintenance"},
                headers=eng_hdr,
            ).status_code
            == status.HTTP_200_OK
        )

        # 4. Asset Deletion is strictly Admin-only -> Engineer & Technician get 403
        assert (
            client.delete(f"/assets/{created_id}", headers=eng_hdr).status_code
            == status.HTTP_403_FORBIDDEN
        )
        assert (
            client.delete(f"/assets/{created_id}", headers=_hdr(tech)).status_code
            == status.HTTP_403_FORBIDDEN
        )
        assert (
            client.delete(f"/assets/{created_id}", headers=_hdr(admin)).status_code
            == status.HTTP_200_OK
        )
    app.dependency_overrides.clear()


def test_scoped_engineer_substation_and_work_order_isolation(db_session):
    def override_get_db():
        yield db_session["db"]

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as client:
        scoped_eng = db_session["scoped_engineer"]
        admin = db_session["admin"]

        # Create a work order in Substation 2 by Admin
        wo_sub2 = client.post(
            "/work-orders",
            json={
                "title": "Alexandria Breaker Inspection",
                "equipment_id": "AST-ALX-200",
                "substation_id": 2,
                "priority": "High",
                "outage_cause": "Equipment Failure",
            },
            headers=_hdr(admin),
        )
        assert wo_sub2.status_code == status.HTTP_201_CREATED
        wo2_id = wo_sub2.json()["id"]

        # Scoped Engineer sees only Substation 1
        subs = client.get("/substations", headers=_hdr(scoped_eng))
        assert subs.status_code == status.HTTP_200_OK
        assert [s["id"] for s in subs.json()] == [1]

        # Blocked from Substation 2 work order retrieval, listing with ?substation_id=2, and creation in sub 2
        assert (
            client.get(f"/work-orders/{wo2_id}", headers=_hdr(scoped_eng)).status_code
            == status.HTTP_403_FORBIDDEN
        )
        assert (
            client.get("/work-orders?substation_id=2", headers=_hdr(scoped_eng)).status_code
            == status.HTTP_403_FORBIDDEN
        )
        assert (
            client.post(
                "/work-orders",
                json={
                    "title": "Unauthorized Sub 2 WO",
                    "equipment_id": "AST-ALX-200",
                    "priority": "High",
                },
                headers=_hdr(scoped_eng),
            ).status_code
            == status.HTTP_403_FORBIDDEN
        )
    app.dependency_overrides.clear()


def test_engineer_work_order_due_date_state_machine_and_qalog_privacy(db_session):
    def override_get_db():
        yield db_session["db"]

    def ai_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "answer": "BDV must exceed 50 kV per ABB manual.",
                "citations": [
                    {
                        "document_name": "ABB_DIST_TRAFO_01_distribution-transformer-installation-manual.pdf",
                        "manual_id": "ABB-DIST-TRAFO-01",
                        "manufacturer": "ABB",
                        "asset_type": "Transformer",
                        "page_num": 23,
                        "similarity_score": 0.91,
                        "excerpt": "BDV > 50kV",
                        "images": [],
                    }
                ],
                "is_grounded": True,
                "max_similarity": 0.91,
            },
        )

    transport = httpx.MockTransport(ai_handler)
    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_ai_proxy_service] = lambda: AIProxyService(
        timeout_seconds=4.0,
        http_client=httpx.AsyncClient(transport=transport),
    )

    with TestClient(app) as client:
        eng = db_session["engineer"]
        tech = db_session["tech"]

        due_iso = datetime(2026, 12, 20, 17, 0, tzinfo=timezone.utc).isoformat()
        wo_res = client.post(
            "/work-orders",
            json={
                "title": "Transformer Dielectric Test",
                "description": "Measure BDV before seasonal peak",
                "substation_id": 1,
                "priority": "Emergency",
                "outage_cause": "Maintenance",
                "scheduled_date": due_iso,
            },
            headers=_hdr(eng),
        )
        assert wo_res.status_code == status.HTTP_201_CREATED
        wo_id = wo_res.json()["id"]
        assert wo_res.json()["scheduled_date"] is not None

        # Assign Technician
        assign_res = client.post(
            f"/work-orders/{wo_id}/assign",
            json={"technician_id": tech.id},
            headers=_hdr(eng),
        )
        assert assign_res.status_code == status.HTTP_200_OK
        assert assign_res.json()["work_order"]["status"] == "Assigned"

        # Illegal state jump Assigned -> Verified -> 422
        bad_jump = client.put(
            f"/work-orders/{wo_id}/status",
            json={"status": "Verified"},
            headers=_hdr(eng),
        )
        assert bad_jump.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY

        # Technician executes In Progress -> Completed, Engineer Verifies
        assert (
            client.put(
                f"/work-orders/{wo_id}/status",
                json={"status": "In Progress"},
                headers=_hdr(tech),
            ).status_code
            == status.HTTP_200_OK
        )
        assert (
            client.put(
                f"/work-orders/{wo_id}/status",
                json={"status": "Completed"},
                headers=_hdr(tech),
            ).status_code
            == status.HTTP_200_OK
        )
        verify_res = client.put(
            f"/work-orders/{wo_id}/status",
            json={"status": "Verified"},
            headers=_hdr(eng),
        )
        assert verify_res.status_code == status.HTTP_200_OK
        assert verify_res.json()["status"] == "Verified"

        # Both Technician and Engineer query AI Assistant; Engineer sees ONLY own QALog
        assert (
            client.post(
                "/api/v1/ai/assistant/query",
                json={"query": "Technician private check"},
                headers=_hdr(tech),
            ).status_code
            == status.HTTP_200_OK
        )
        assert (
            client.post(
                "/api/v1/ai/assistant/query",
                json={"query": "Engineer transformer BDV standard"},
                headers=_hdr(eng),
            ).status_code
            == status.HTTP_200_OK
        )

        hist = client.get("/api/v1/ai/assistant/history", headers=_hdr(eng))
        assert hist.status_code == status.HTTP_200_OK
        queries = [item["query"] for item in hist.json()]
        assert queries == ["Engineer transformer BDV standard"]
        assert hist.json()[0]["citations"][0]["page_num"] == 23

    app.dependency_overrides.clear()


def test_sprint_1_to_4_handoffs_isolation_atomic_wo_and_asset_sync(db_session):
    def override_get_db():
        yield db_session["db"]

    def ai_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "answer": "Verified per manual.",
                "citations": [],
                "is_grounded": True,
                "max_similarity": 0.9,
            },
        )

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_ai_proxy_service] = lambda: AIProxyService(
        timeout_seconds=4.0,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(ai_handler)),
    )

    with TestClient(app) as client:
        db = db_session["db"]
        admin = db_session["admin"]
        scoped_eng = db_session["scoped_engineer"]
        tech = db_session["tech"]
        asset_sub2 = db.query(Asset).filter(Asset.asset_id == "AST-ALX-200").first()

        # 1. Verify persisted substation_id in /auth/me + /auth/register + /assets/summary
        me_res = client.get("/auth/me", headers=_hdr(scoped_eng))
        assert me_res.status_code == 200
        assert me_res.json()["substation_id"] == 1

        reg_tech_sub2 = client.post(
            "/auth/register",
            json={
                "email": "tech.sub2@gridguard.io",
                "password": "TechPass2026!",
                "full_name": "Alexandria Tech",
                "role_name": "Technician",
                "substation_id": 2,
            },
        )
        assert reg_tech_sub2.status_code == 201
        tech_sub2_id = reg_tech_sub2.json()["id"]

        # Create active asset in Substation 1
        a1_res = client.post(
            "/assets",
            json={
                "asset_id": "AST-CAI-100",
                "name": "Cairo North Main TX",
                "asset_type": "Transformer",
                "manufacturer": "ABB",
                "substation_id": 1,
                "status": "Active",
                "health_score": 96.0,
            },
            headers=_hdr(scoped_eng),
        )
        assert a1_res.status_code == 201
        asset1 = a1_res.json()

        # /assets/summary honors substation isolation
        sum_scoped = client.get("/assets/summary", headers=_hdr(scoped_eng))
        assert sum_scoped.status_code == 200
        assert sum_scoped.json()["total"] == 1
        assert sum_scoped.json()["active"] == 1

        sum_admin = client.get("/assets/summary", headers=_hdr(admin))
        assert sum_admin.status_code == 200
        assert sum_admin.json()["total"] == 2

        # Scoped engineer cannot query AI Assistant for Substation 2 asset
        ai_cross = client.post(
            "/api/v1/ai/assistant/query",
            json={"query": "Inspect switch", "asset_id": asset_sub2.id},
            headers=_hdr(scoped_eng),
        )
        assert ai_cross.status_code == 403

        # 2. Cross-substation technician assignment is rejected atomically
        cross_wo = client.post(
            "/work-orders",
            json={
                "title": "Should reject cross-substation tech",
                "equipment_id": "AST-CAI-100",
                "priority": "High",
                "assigned_to_id": tech_sub2_id,
            },
            headers=_hdr(scoped_eng),
        )
        assert cross_wo.status_code == 403

        # 3. Atomic create + assign in same substation & Asset status sync across WO lifecycle
        wo_res = client.post(
            "/work-orders",
            json={
                "title": "Bushing Inspection",
                "equipment_id": "AST-CAI-100",
                "priority": "High",
                "outage_cause": "Maintenance",
                "assigned_to_id": tech.id,
            },
            headers=_hdr(scoped_eng),
        )
        assert wo_res.status_code == 201
        wo_data = wo_res.json()
        assert wo_data["status"] == "Assigned"
        assert wo_data["assigned_to_id"] == tech.id

        # Technician Start Task -> Asset transitions Active -> Maintenance
        start_wo = client.put(
            f"/work-orders/{wo_data['id']}/status",
            json={"status": "In Progress"},
            headers=_hdr(tech),
        )
        assert start_wo.status_code == 200
        assert client.get(f"/assets/{asset1['id']}", headers=_hdr(scoped_eng)).json()["status"] == "Maintenance"

        # Technician Complete Task -> last_inspection_date recorded
        comp_wo = client.put(
            f"/work-orders/{wo_data['id']}/status",
            json={"status": "Completed", "resolution_notes": "Oil BDV tested 65 kV OK."},
            headers=_hdr(tech),
        )
        assert comp_wo.status_code == 200
        assert client.get(f"/assets/{asset1['id']}", headers=_hdr(scoped_eng)).json()["last_inspection_date"] is not None

        # Engineer Verify & Close with restore_asset_active=True -> Asset returns to Active
        ver_wo = client.put(
            f"/work-orders/{wo_data['id']}/status",
            json={"status": "Verified", "restore_asset_active": True},
            headers=_hdr(scoped_eng),
        )
        assert ver_wo.status_code == 200
        assert client.get(f"/assets/{asset1['id']}", headers=_hdr(scoped_eng)).json()["status"] == "Active"

    app.dependency_overrides.clear()
