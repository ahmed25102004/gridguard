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
from backend.src.models import Asset, Permission, Role, Substation, User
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
        p_read = Permission(name="substations:read", description="Read")
        p_alerts = Permission(name="alerts:view", description="Alerts")
        db.add_all([p_read, p_alerts])
        db.flush()

        role_eng = Role(name="Engineer", description="Engineer", permissions=[p_read, p_alerts])
        role_tech = Role(name="Technician", description="Technician", permissions=[p_read, p_alerts])
        db.add_all([role_eng, role_tech])
        db.flush()

        eng = User(
            email="eng.techtest@gridguard.io",
            full_name="Eng. Supervisor",
            hashed_password=hash_password("EngPass123!"),
            role_id=role_eng.id,
            is_active=True,
        )
        tech1 = User(
            email="tech1.field@gridguard.io",
            full_name="Tech One",
            hashed_password=hash_password("TechPass123!"),
            role_id=role_tech.id,
            is_active=True,
        )
        tech2 = User(
            email="tech2.field@gridguard.io",
            full_name="Tech Two",
            hashed_password=hash_password("TechPass123!"),
            role_id=role_tech.id,
            is_active=True,
        )
        db.add_all([eng, tech1, tech2])
        db.flush()

        sub = Substation(
            id=1,
            name="Cairo North Primary",
            code="SUB-CAI-01",
            location="30.0444, 31.2357",
            voltage_level_kv=220.0,
            status="OPERATIONAL",
            created_by_id=eng.id,
        )
        db.add(sub)
        db.flush()

        asset = Asset(
            asset_id="AST-TECH-001",
            name="SF6 Gas Switchgear",
            asset_type="Switch",
            manufacturer="Siemens",
            model_number="8DA10",
            voltage_rating_kv=33.0,
            substation_id=sub.id,
            status="Maintenance",
            health_score=74.0,
        )
        db.add(asset)
        db.commit()

        yield {"db": db, "eng": eng, "tech1": tech1, "tech2": tech2, "asset": asset}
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
    tok = create_access_token(
        data={"sub": user.email, "user_id": user.id, "role": user.role.name}
    )
    return {"Authorization": f"Bearer {tok}"}


def test_technician_login_rbac_and_work_order_execution_flow(db_session):
    def override_get_db():
        yield db_session["db"]

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as client:
        eng = db_session["eng"]
        tech1 = db_session["tech1"]
        tech2 = db_session["tech2"]
        asset = db_session["asset"]

        # 1. Technician logs in & checks /auth/me
        login_res = client.post(
            "/auth/login",
            json={"email": tech1.email, "password": "TechPass123!"},
        )
        assert login_res.status_code == status.HTTP_200_OK
        t1_hdr = {"Authorization": f"Bearer {login_res.json()['access_token']}"}
        assert client.get("/auth/me", headers=t1_hdr).json()["role"] == "Technician"

        # 2. Forbidden Admin/Engineer actions
        assert client.get("/audit-logs", headers=t1_hdr).status_code == 403
        assert client.get("/auth/users", headers=t1_hdr).status_code == 403
        assert client.delete(f"/assets/{asset.id}", headers=t1_hdr).status_code == 403
        assert (
            client.post(
                "/work-orders",
                json={"title": "Illegal Tech WO", "priority": "Low"},
                headers=t1_hdr,
            ).status_code
            == 403
        )

        # 3. Engineer creates two work orders: one for tech1, one for tech2
        wo1 = client.post(
            "/work-orders",
            json={
                "title": "Calibrate 8DA10 Density Sensor",
                "equipment_id": "AST-TECH-001",
                "priority": "High",
                "outage_cause": "Maintenance",
            },
            headers=_hdr(eng),
        ).json()
        wo2 = client.post(
            "/work-orders",
            json={
                "title": "Other Technician Relay Job",
                "priority": "Medium",
            },
            headers=_hdr(eng),
        ).json()

        client.post(
            f"/work-orders/{wo1['id']}/assign",
            json={"technician_id": tech1.id},
            headers=_hdr(eng),
        )
        client.post(
            f"/work-orders/{wo2['id']}/assign",
            json={"technician_id": tech2.id},
            headers=_hdr(eng),
        )

        # 4. Tech1 only sees wo1 in GET /work-orders, and gets 403 on wo2
        my_list = client.get("/work-orders", headers=t1_hdr)
        assert my_list.status_code == 200
        assert [w["id"] for w in my_list.json()] == [wo1["id"]]
        assert client.get(f"/work-orders/{wo2['id']}", headers=t1_hdr).status_code == 403
        assert (
            client.put(
                f"/work-orders/{wo2['id']}/status",
                json={"status": "In Progress"},
                headers=t1_hdr,
            ).status_code
            == 403
        )

        # 5. Technician cannot return Assigned -> Pending (403)
        assert (
            client.put(
                f"/work-orders/{wo1['id']}/status",
                json={"status": "Pending"},
                headers=t1_hdr,
            ).status_code
            == 403
        )

        # 6. Start Task -> Pause (with execution notes) -> Resume -> Mark Completed (with notes)
        start_res = client.put(
            f"/work-orders/{wo1['id']}/status",
            json={"status": "In Progress", "resolution_notes": "Isolated feeder bay 2."},
            headers=t1_hdr,
        )
        assert start_res.status_code == 200
        assert start_res.json()["status"] == "In Progress"
        assert "Isolated feeder bay 2." in start_res.json()["resolution_notes"]

        pause_res = client.put(
            f"/work-orders/{wo1['id']}/status",
            json={"status": "Assigned", "resolution_notes": "Awaiting calibrated gauge."},
            headers=t1_hdr,
        )
        assert pause_res.status_code == 200
        assert pause_res.json()["status"] == "Assigned"
        assert "Awaiting calibrated gauge." in pause_res.json()["resolution_notes"]

        client.put(
            f"/work-orders/{wo1['id']}/status",
            json={"status": "In Progress"},
            headers=t1_hdr,
        )
        complete_res = client.put(
            f"/work-orders/{wo1['id']}/status",
            json={"status": "Completed", "resolution_notes": "SF6 refilled to 0.62 MPa."},
            headers=t1_hdr,
        )
        assert complete_res.status_code == 200
        assert complete_res.json()["status"] == "Completed"
        assert "SF6 refilled to 0.62 MPa." in complete_res.json()["resolution_notes"]
        assert "Isolated feeder bay 2." in complete_res.json()["resolution_notes"]

        # 7. Technician cannot Verify (403)
        assert (
            client.put(
                f"/work-orders/{wo1['id']}/status",
                json={"status": "Verified"},
                headers=t1_hdr,
            ).status_code
            == 403
        )
    app.dependency_overrides.clear()


def test_technician_ai_assistant_and_private_history_isolation(db_session):
    def override_get_db():
        yield db_session["db"]

    def ai_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "answer": "Minimum lockout is 0.50 MPa.",
                "citations": [
                    {
                        "document_name": "SIEMENS_8DA10.pdf",
                        "manual_id": "SIEMENS-8DA10",
                        "manufacturer": "Siemens",
                        "asset_type": "Switch",
                        "page_num": 19,
                        "similarity_score": 0.9,
                        "excerpt": "Lockout 0.50 MPa",
                        "images": [],
                    }
                ],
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
        tech1 = db_session["tech1"]
        tech2 = db_session["tech2"]
        asset = db_session["asset"]

        q1 = client.post(
            "/api/v1/ai/assistant/query",
            json={"query": "8DA10 minimum lockout threshold?", "asset_id": asset.id},
            headers=_hdr(tech1),
        )
        assert q1.status_code == 200
        assert q1.json()["citations"][0]["page_num"] == 19

        client.post(
            "/api/v1/ai/assistant/query",
            json={"query": "Tech2 confidential question"},
            headers=_hdr(tech2),
        )

        hist1 = client.get("/api/v1/ai/assistant/history", headers=_hdr(tech1))
        assert hist1.status_code == 200
        assert [row["query"] for row in hist1.json()] == [
            "8DA10 minimum lockout threshold?"
        ]
    app.dependency_overrides.clear()


def test_unscoped_technician_only_sees_assets_linked_to_assigned_work_orders(db_session):
    def override_get_db():
        yield db_session["db"]

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as client:
        db = db_session["db"]
        eng = db_session["eng"]
        tech1 = db_session["tech1"]
        tech2 = db_session["tech2"]
        assigned_asset = db_session["asset"]

        other_asset = Asset(
            asset_id="AST-OTHER-999",
            name="Unassigned Bus Reactor",
            asset_type="Transformer",
            manufacturer="ABB",
            substation_id=1,
            status="Active",
            health_score=98.0,
        )
        db.add(other_asset)
        db.commit()
        db.refresh(other_asset)

        wo1 = client.post(
            "/work-orders",
            json={"title": "Tech1 Job", "equipment_id": assigned_asset.asset_id, "priority": "High", "assigned_to_id": tech1.id},
            headers=_hdr(eng),
        ).json()
        assert wo1["status"] == "Assigned"

        # tech1 sees ONLY assigned_asset in /assets and /assets/summary; gets 403 on other_asset
        list_t1 = client.get("/assets", headers=_hdr(tech1))
        assert list_t1.status_code == 200
        assert [a["asset_id"] for a in list_t1.json()["items"]] == [assigned_asset.asset_id]
        assert client.get("/assets/summary", headers=_hdr(tech1)).json()["total"] == 1
        assert client.get(f"/assets/{other_asset.id}", headers=_hdr(tech1)).status_code == 403

        # tech2 with zero assigned WOs sees zero assets
        list_t2 = client.get("/assets", headers=_hdr(tech2))
        assert list_t2.status_code == 200
        assert list_t2.json()["items"] == []

    app.dependency_overrides.clear()
