import asyncio
import json
from pathlib import Path
from typing import Any, Dict

from fastapi import status
from fastapi.testclient import TestClient
import geoalchemy2.admin.dialects.sqlite as sqlite_admin
import httpx
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

# Disable SpatiaLite DDL triggers in SQLite for in-memory testing
sqlite_admin.after_create = lambda *args, **kwargs: None
sqlite_admin.before_drop = lambda *args, **kwargs: None

from backend.src.database import Base, get_db
from backend.src.helpers.auth import create_access_token, hash_password
from backend.src.main import app
from backend.src.models import Asset, AssetStatus, AssetType, QALog, Role, Substation, User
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


TestingSessionLocal = sessionmaker(
    autocommit=False, autoflush=False, bind=test_engine
)


@pytest.fixture(autouse=True)
def mock_redis_blacklist(monkeypatch):
    monkeypatch.setattr("backend.src.helpers.auth.is_token_blacklisted", lambda token: False)


@pytest.fixture(scope="function")
def db_session():
    Base.metadata.create_all(bind=test_engine)
    db = TestingSessionLocal()

    role_admin = Role(name="Admin", description="Platform Admin")
    role_engineer = Role(name="Engineer", description="Substation Engineer")
    role_tech = Role(name="Technician", description="Field Technician")
    role_viewer = Role(name="Viewer", description="Read-only Guest")
    db.add_all([role_admin, role_engineer, role_tech, role_viewer])
    db.commit()

    admin_user = User(
        email="admin.ai@gridguard.io",
        hashed_password=hash_password("AdminPass123!"),
        full_name="Grid Admin",
        role_id=role_admin.id,
        is_active=True,
    )
    engineer_user = User(
        email="eng.ai@gridguard.io",
        hashed_password=hash_password("EngPass123!"),
        full_name="Grid Engineer",
        role_id=role_engineer.id,
        is_active=True,
    )
    tech_user = User(
        email="tech.ai@gridguard.io",
        hashed_password=hash_password("TechPass123!"),
        full_name="Field Tech",
        role_id=role_tech.id,
        is_active=True,
    )
    viewer_user = User(
        email="viewer.ai@gridguard.io",
        hashed_password=hash_password("ViewPass123!"),
        full_name="External Viewer",
        role_id=role_viewer.id,
        is_active=True,
    )
    inactive_tech = User(
        email="inactive.ai@gridguard.io",
        hashed_password=hash_password("TechPass123!"),
        full_name="Suspended Tech",
        role_id=role_tech.id,
        is_active=False,
    )
    db.add_all([admin_user, engineer_user, tech_user, viewer_user, inactive_tech])
    db.commit()

    substation = Substation(
        id=1,
        name="Cairo North Primary",
        code="SUB-CAI-01",
        location="30.0444, 31.2357",
        voltage_level_kv=220.0,
        status="OPERATIONAL",
        created_by_id=admin_user.id,
    )
    db.add(substation)
    db.commit()

    asset = Asset(
        id=1,
        asset_id="TR-001",
        name="Main Power Transformer T1",
        asset_type=AssetType.TRANSFORMER.value,
        manufacturer="ABB",
        model_number="TrafoStar-220",
        status=AssetStatus.ACTIVE.value,
        health_score=88.5,
        substation_id=substation.id,
    )
    db.add(asset)
    db.commit()

    try:
        yield {
            "db": db,
            "admin": admin_user,
            "engineer": engineer_user,
            "technician": tech_user,
            "viewer": viewer_user,
            "inactive_tech": inactive_tech,
            "asset": asset,
        }
    finally:
        db.close()
        Base.metadata.drop_all(bind=test_engine)


def _auth_header(user: User) -> Dict[str, str]:
    token = create_access_token({"sub": user.email, "role": user.role.name})
    return {"Authorization": f"Bearer {token}"}


def _make_client(db_session, transport: httpx.AsyncBaseTransport, timeout_seconds: float = 4.0) -> TestClient:
    db = db_session["db"]

    def override_get_db():
        yield db

    async_client = httpx.AsyncClient(transport=transport, timeout=httpx.Timeout(timeout_seconds))
    proxy_service = AIProxyService(
        ai_service_url="http://ai-service.test:8001",
        timeout_seconds=timeout_seconds,
        http_client=async_client,
    )

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_ai_proxy_service] = lambda: proxy_service
    return TestClient(app)


# ==============================================================================
# 1. Proxy Query, Asset Enrichment & QALog Persistence Tests
# ==============================================================================

def test_query_assistant_success_and_persists_qa_log(db_session):
    captured_requests: list[Dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured_requests.append({"url": str(request.url), "body": body})
        return httpx.Response(
            status_code=200,
            json={
                "query": body["query"],
                "answer": "Inspect Buchholz relay gas petcock and perform oil BDV dielectric test (>= 50 kV).",
                "is_grounded": True,
                "max_similarity": 0.87,
                "citations": [
                    {
                        "document_name": "ABB_DIST_TRAFO_01_distribution-transformer-installation-manual.pdf",
                        "manual_id": "ABB-DIST-TRAFO-01",
                        "manufacturer": "ABB",
                        "asset_type": "Transformer",
                        "page_num": 17,
                        "similarity_score": 0.87,
                        "excerpt": "The buchholz relay is connected between the transformer tank and conservator.",
                        "images": [],
                    }
                ],
            },
        )

    client = _make_client(db_session, httpx.MockTransport(handler))
    try:
        tech = db_session["technician"]
        asset = db_session["asset"]
        resp = client.post(
            "/api/v1/ai/assistant/query",
            headers=_auth_header(tech),
            json={
                "query": "Buchholz relay gas alarm troubleshooting",
                "asset_id": asset.id,
            },
        )
        assert resp.status_code == status.HTTP_200_OK
        data = resp.json()

        assert data["query"] == "Buchholz relay gas alarm troubleshooting"
        assert "Buchholz relay" in data["answer"]
        assert data["is_grounded"] is True
        assert data["asset_id"] == asset.id
        assert len(data["citations"]) == 1
        assert data["citations"][0]["page_num"] == 17
        assert data["citations"][0]["document_name"].startswith("ABB_DIST_TRAFO_01")

        # Verify upstream payload was enriched with asset manufacturer & type
        assert len(captured_requests) == 1
        assert captured_requests[0]["url"] == "http://ai-service.test:8001/query"
        assert captured_requests[0]["body"]["manufacturer"] == "ABB"
        assert captured_requests[0]["body"]["asset_type"] == "Transformer"

        # Verify QALog persistence in database
        db = db_session["db"]
        log_row = db.query(QALog).filter(QALog.id == data["log_id"]).first()
        assert log_row is not None
        assert log_row.user_id == tech.id
        assert log_row.asset_id == asset.id
        assert log_row.query == "Buchholz relay gas alarm troubleshooting"
        assert "Buchholz relay" in log_row.ai_response
        stored_citations = json.loads(log_row.citations_json)
        assert len(stored_citations) == 1
        assert stored_citations[0]["page_num"] == 17
        assert log_row.timestamp is not None
    finally:
        app.dependency_overrides.clear()


# ==============================================================================
# 2. Role-Based Access Control (RBAC) Enforcement Tests
# ==============================================================================

@pytest.mark.parametrize("role_key", ["technician", "engineer", "admin"])
def test_authorized_roles_can_query_ai_assistant(db_session, role_key):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"answer": "Check SF6 pressure.", "citations": [], "is_grounded": False, "max_similarity": 0.2})

    client = _make_client(db_session, httpx.MockTransport(handler))
    try:
        user = db_session[role_key]
        resp = client.post(
            "/api/v1/ai/assistant/query",
            headers=_auth_header(user),
            json={"query": "SF6 gas density monitor alarm"},
        )
        assert resp.status_code == status.HTTP_200_OK
    finally:
        app.dependency_overrides.clear()


def test_rbac_blocks_unauthenticated_and_unauthorized_roles(db_session):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"answer": "Should never reach AI", "citations": []})

    client = _make_client(db_session, httpx.MockTransport(handler))
    try:
        # 1. Missing JWT token -> 401
        res_unauth = client.post(
            "/api/v1/ai/assistant/query",
            json={"query": "Buchholz relay trip"},
        )
        assert res_unauth.status_code == status.HTTP_401_UNAUTHORIZED

        # 2. Unauthorized Viewer role -> 403 Forbidden
        viewer = db_session["viewer"]
        res_viewer = client.post(
            "/api/v1/ai/assistant/query",
            headers=_auth_header(viewer),
            json={"query": "Buchholz relay trip"},
        )
        assert res_viewer.status_code == status.HTTP_403_FORBIDDEN

        # 3. Inactive Technician -> rejected (401 from get_current_user)
        inactive = db_session["inactive_tech"]
        res_inactive = client.post(
            "/api/v1/ai/assistant/query",
            headers=_auth_header(inactive),
            json={"query": "Buchholz relay trip"},
        )
        assert res_inactive.status_code in (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN)
    finally:
        app.dependency_overrides.clear()


# ==============================================================================
# 3. Strict 4.0-Second Timeout & Upstream Failure Handling Tests
# ==============================================================================

def test_proxy_enforces_strict_4_second_timeout_bound():
    svc_over = AIProxyService(timeout_seconds=30.0)
    assert svc_over.timeout_seconds == 4.0


def test_proxy_returns_504_on_timeout_without_blocking(db_session):
    async def slow_handler(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.25)
        return httpx.Response(200, json={"answer": "Too late", "citations": []})

    client = _make_client(db_session, httpx.MockTransport(slow_handler), timeout_seconds=0.05)
    try:
        eng = db_session["engineer"]
        resp = client.post(
            "/api/v1/ai/assistant/query",
            headers=_auth_header(eng),
            json={"query": "Check transformer oil BDV limit"},
        )
        assert resp.status_code == status.HTTP_504_GATEWAY_TIMEOUT
        assert "timed out" in resp.json()["detail"].lower()
    finally:
        app.dependency_overrides.clear()


def test_proxy_returns_503_when_ai_service_unreachable(db_session):
    def error_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused", request=request)

    client = _make_client(db_session, httpx.MockTransport(error_handler))
    try:
        tech = db_session["technician"]
        resp = client.post(
            "/api/v1/ai/assistant/query",
            headers=_auth_header(tech),
            json={"query": "Check transformer cooling fans"},
        )
        assert resp.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
    finally:
        app.dependency_overrides.clear()


# ==============================================================================
# 4. Query Input Sanitization & Validation Tests
# ==============================================================================

def test_query_input_sanitization_strips_html_and_control_chars(db_session):
    forwarded_queries: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        forwarded_queries.append(body["query"])
        return httpx.Response(200, json={"answer": "Sanitized OK", "citations": [], "is_grounded": False, "max_similarity": 0.1})

    client = _make_client(db_session, httpx.MockTransport(handler))
    try:
        tech = db_session["technician"]
        dirty = "<script>alert('xss')</script><b>Inspect</b>\x00   8DA10 SF6   pressure"
        resp = client.post(
            "/api/v1/ai/assistant/query",
            headers=_auth_header(tech),
            json={"query": dirty},
        )
        assert resp.status_code == status.HTTP_200_OK
        assert forwarded_queries[0] == "Inspect 8DA10 SF6 pressure"
        assert resp.json()["query"] == "Inspect 8DA10 SF6 pressure"

        # Payload that becomes empty after stripping script/HTML -> 422
        resp_bad = client.post(
            "/api/v1/ai/assistant/query",
            headers=_auth_header(tech),
            json={"query": "<script>alert(1)</script>"},
        )
        assert resp_bad.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    finally:
        app.dependency_overrides.clear()


# ==============================================================================
# 5. History Audit Endpoint & PDF Manual Serving Tests
# ==============================================================================

def test_qa_history_role_scoping_and_asset_filter(db_session):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"answer": "Grounded response.", "citations": [], "is_grounded": True, "max_similarity": 0.9})

    client = _make_client(db_session, httpx.MockTransport(handler))
    try:
        tech = db_session["technician"]
        eng = db_session["engineer"]
        asset = db_session["asset"]

        client.post(
            "/api/v1/ai/assistant/query",
            headers=_auth_header(tech),
            json={"query": "Technician asset query", "asset_id": asset.id},
        )
        client.post(
            "/api/v1/ai/assistant/query",
            headers=_auth_header(eng),
            json={"query": "Engineer global query"},
        )

        # Technician only sees their own log
        tech_hist = client.get("/api/v1/ai/assistant/history", headers=_auth_header(tech))
        assert tech_hist.status_code == 200
        assert len(tech_hist.json()) == 1
        assert tech_hist.json()[0]["query"] == "Technician asset query"

        # Engineer sees all logs, and can filter by asset_id
        eng_hist = client.get(f"/api/v1/ai/assistant/history?asset_id={asset.id}", headers=_auth_header(eng))
        assert eng_hist.status_code == 200
        assert len(eng_hist.json()) == 1
        assert eng_hist.json()[0]["asset_id"] == asset.id
    finally:
        app.dependency_overrides.clear()


def test_manual_pdf_endpoint_traversal_protection_and_real_serve(db_session):
    client = _make_client(db_session, httpx.MockTransport(lambda req: httpx.Response(200)))
    try:
        tech = db_session["technician"]
        viewer = db_session["viewer"]

        # Reject path traversal or non-PDF extension
        bad_non_pdf = client.get("/api/v1/ai/assistant/manuals/secret.env", headers=_auth_header(tech))
        assert bad_non_pdf.status_code == status.HTTP_400_BAD_REQUEST
        bad_traversal = client.get("/api/v1/ai/assistant/manuals/..%2F..%2F.env", headers=_auth_header(tech))
        assert bad_traversal.status_code in (status.HTTP_400_BAD_REQUEST, status.HTTP_404_NOT_FOUND)

        # Viewer forbidden
        forbidden = client.get(
            "/api/v1/ai/assistant/manuals/ABB_DIST_TRAFO_01_distribution-transformer-installation-manual.pdf",
            headers=_auth_header(viewer),
        )
        assert forbidden.status_code == status.HTTP_403_FORBIDDEN

        # Real manual serve if shipped in repo
        abb_pdf = Path("ai-service/data/manuals/ABB/ABB_DIST_TRAFO_01_distribution-transformer-installation-manual.pdf")
        if abb_pdf.exists():
            ok = client.get(
                f"/api/v1/ai/assistant/manuals/{abb_pdf.name}",
                headers=_auth_header(tech),
            )
            assert ok.status_code == 200
            assert ok.headers["content-type"] == "application/pdf"
            assert ok.content.startswith(b"%PDF")
    finally:
        app.dependency_overrides.clear()


def test_proxy_forwards_previous_query_and_language_for_arabic_followups(db_session):
    captured: Dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={
                "query": captured["query"],
                "answer": "قيمة BDV أكبر من 50kV (rms)",
                "citations": [],
                "images": [],
                "is_grounded": True,
                "max_similarity": 0.72,
            },
        )

    client = _make_client(db_session, httpx.MockTransport(handler))
    try:
        tech = db_session["technician"]
        res = client.post(
            "/api/v1/ai/assistant/query",
            headers=_auth_header(tech),
            json={
                "query": "ممكن تشرحلي بي العربي",
                "previous_query": "<script>x</script>Transformer oil BDV limit",
                "language": "ar",
            },
        )
        assert res.status_code == status.HTTP_200_OK
        assert captured["query"] == "ممكن تشرحلي بي العربي"
        assert captured["previous_query"] == "Transformer oil BDV limit"
        assert captured["language"] == "ar"
    finally:
        app.dependency_overrides.clear()
