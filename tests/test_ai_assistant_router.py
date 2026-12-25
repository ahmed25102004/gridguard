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
from backend.src.models import Asset, AssetStatus, AssetType, ChatSession, QALog, Role, Substation, User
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

        # Engineer only sees their own logs (cannot access other users' QALogs without audit:read)
        eng_hist = client.get("/api/v1/ai/assistant/history", headers=_auth_header(eng))
        assert eng_hist.status_code == 200
        assert len(eng_hist.json()) == 1
        assert eng_hist.json()[0]["query"] == "Engineer global query"

        # Admin sees all logs, and can filter by asset_id
        admin = db_session["admin"]
        admin_hist = client.get(f"/api/v1/ai/assistant/history?asset_id={asset.id}", headers=_auth_header(admin))
        assert admin_hist.status_code == 200
        assert len(admin_hist.json()) == 1
        assert admin_hist.json()[0]["asset_id"] == asset.id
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


# ==============================================================================
# 6. Multi-Chat Sessions, Persistence & Strict Per-User Isolation Tests
# ==============================================================================

def test_multi_chat_sessions_create_append_rename_delete_and_user_isolation(db_session):
    captured_bodies: list[Dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured_bodies.append(body)
        return httpx.Response(
            200,
            json={
                "query": body["query"],
                "answer": f"Verified response for: {body['query']}",
                "citations": [
                    {
                        "document_name": "ABB_DIST_TRAFO_01_distribution-transformer-installation-manual.pdf",
                        "manual_id": "ABB-DIST-TRAFO-01",
                        "manufacturer": "ABB",
                        "asset_type": "Transformer",
                        "page_num": 23,
                        "similarity_score": 0.85,
                        "excerpt": "BDV value of the oil should be more than 50kV.",
                        "images": [],
                    }
                ],
                "is_grounded": True,
                "max_similarity": 0.85,
            },
        )

    client = _make_client(db_session, httpx.MockTransport(handler))
    try:
        tech = db_session["technician"]
        eng = db_session["engineer"]
        admin = db_session["admin"]

        # 1. Technician sends first question without session_id -> auto-creates saved ChatSession
        q1 = client.post(
            "/api/v1/ai/assistant/query",
            headers=_auth_header(tech),
            json={"query": "What is transformer oil BDV limit?"},
        )
        assert q1.status_code == 200
        d1 = q1.json()
        sid1 = d1["session_id"]
        assert sid1 is not None
        assert d1["session_title"] == "What is transformer oil BDV limit?"

        # 2. Follow-up inside same session_id inherits previous_query automatically
        q2 = client.post(
            "/api/v1/ai/assistant/query",
            headers=_auth_header(tech),
            json={"query": "اشرح لي بالعربي", "session_id": sid1, "language": "ar"},
        )
        assert q2.status_code == 200
        assert captured_bodies[-1]["previous_query"] == "What is transformer oil BDV limit?"

        # 3. Technician explicitly starts a second separate chat session
        s2_create = client.post(
            "/api/v1/ai/assistant/sessions",
            headers=_auth_header(tech),
            json={"title": "Siemens 8DA10 SF6 Diagnostics"},
        )
        assert s2_create.status_code == 201
        sid2 = s2_create.json()["id"]
        assert sid2 != sid1

        client.post(
            "/api/v1/ai/assistant/query",
            headers=_auth_header(tech),
            json={"query": "8DA10 SF6 low pressure lockout", "session_id": sid2},
        )

        # 4. List technician's saved sessions -> contains 2 distinct threads
        list_resp = client.get("/api/v1/ai/assistant/sessions", headers=_auth_header(tech))
        assert list_resp.status_code == 200
        sessions_data = list_resp.json()
        assert len(sessions_data) == 2
        by_id = {s["id"]: s for s in sessions_data}
        assert by_id[sid1]["message_count"] == 2
        assert by_id[sid2]["message_count"] == 1
        assert by_id[sid2]["title"] == "Siemens 8DA10 SF6 Diagnostics"

        # 5. Fetch full chronological history for chat #1
        detail_resp = client.get(f"/api/v1/ai/assistant/sessions/{sid1}", headers=_auth_header(tech))
        assert detail_resp.status_code == 200
        detail = detail_resp.json()
        assert len(detail["messages"]) == 2
        assert detail["messages"][0]["query"] == "What is transformer oil BDV limit?"
        assert detail["messages"][1]["query"] == "اشرح لي بالعربي"
        assert detail["messages"][0]["citations"][0]["page_num"] == 23

        # 6. Rename chat #1
        rename_resp = client.patch(
            f"/api/v1/ai/assistant/sessions/{sid1}",
            headers=_auth_header(tech),
            json={"title": "Oil BDV Check (Resolved)"},
        )
        assert rename_resp.status_code == 200
        assert rename_resp.json()["title"] == "Oil BDV Check (Resolved)"

        # 7. Strict Per-User Isolation: Engineer AND Admin must NOT see, read, rename, or delete Tech's sessions
        for other_user in (eng, admin):
            other_list = client.get("/api/v1/ai/assistant/sessions", headers=_auth_header(other_user))
            assert other_list.status_code == 200
            assert other_list.json() == []

            assert client.get(f"/api/v1/ai/assistant/sessions/{sid1}", headers=_auth_header(other_user)).status_code == 404
            assert client.patch(
                f"/api/v1/ai/assistant/sessions/{sid1}",
                headers=_auth_header(other_user),
                json={"title": "Hijacked"},
            ).status_code == 404
            assert client.delete(f"/api/v1/ai/assistant/sessions/{sid1}", headers=_auth_header(other_user)).status_code == 404

        # 8. Delete chat #1 cleanly (cascades its QALog rows, leaves chat #2 intact)
        del_resp = client.delete(f"/api/v1/ai/assistant/sessions/{sid1}", headers=_auth_header(tech))
        assert del_resp.status_code == 204
        assert client.get(f"/api/v1/ai/assistant/sessions/{sid1}", headers=_auth_header(tech)).status_code == 404

        remaining = client.get("/api/v1/ai/assistant/sessions", headers=_auth_header(tech)).json()
        assert len(remaining) == 1
        assert remaining[0]["id"] == sid2

        db = db_session["db"]
        assert db.query(ChatSession).filter(ChatSession.id == sid1).first() is None
        assert db.query(QALog).filter(QALog.session_id == sid1).count() == 0
    finally:
        app.dependency_overrides.clear()


def test_rag_observability_and_cache_clear_proxy_rbac(db_session):
    """Verify GET /observability (all assistant roles) and DELETE /cache (Admin/Engineer only)."""
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/rag/observability"):
            return httpx.Response(
                200,
                json={
                    "service": "GridGuard AI Service",
                    "cache_enabled": True,
                    "telemetry_backend": "redis",
                    "semantic_cache": {"backend": "redis", "hit_rate": 0.75, "cache_hits": 3, "cache_misses": 1},
                    "llm_providers": {"gemini": {"requests": 4, "successes": 4}},
                    "total_fallback_events": 0,
                    "recent_fallbacks": [],
                    "recent_invocations": [],
                },
            )
        if request.url.path.endswith("/rag/cache") and request.method == "DELETE":
            return httpx.Response(200, json={"status": "cleared", "entries_removed": 5})
        return httpx.Response(404)

    client = _make_client(db_session, httpx.MockTransport(handler))
    try:
        tech = db_session["technician"]
        eng = db_session["engineer"]
        viewer = db_session["viewer"]

        # Technician & Engineer can read observability; Viewer is forbidden
        assert client.get("/api/v1/ai/assistant/observability", headers=_auth_header(viewer)).status_code == 403
        obs_resp = client.get("/api/v1/ai/assistant/observability", headers=_auth_header(tech))
        assert obs_resp.status_code == 200
        assert obs_resp.json()["semantic_cache"]["hit_rate"] == 0.75

        # Technician cannot clear semantic cache; Engineer can
        assert client.delete("/api/v1/ai/assistant/cache", headers=_auth_header(tech)).status_code == 403
        clr_resp = client.delete("/api/v1/ai/assistant/cache", headers=_auth_header(eng))
        assert clr_resp.status_code == 200
        assert clr_resp.json()["entries_removed"] == 5
    finally:
        app.dependency_overrides.clear()


def test_delete_oem_manual_rbac_unlinks_assets_and_audits(db_session):
    """Verify DELETE /manuals/{manual_id} enforces Engineer/Admin RBAC, unlinks assets, and logs audit."""
    from backend.src.models import AuditLog

    deleted_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "DELETE" and request.url.path.startswith("/manual/"):
            deleted_paths.append(request.url.path)
            mid = request.url.path.split("/manual/", 1)[1]
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "manual_id": mid,
                    "deleted_files": [f"{mid}_manual.pdf"],
                    "message": f"All vectors and archived files for manual '{mid}' have been removed.",
                },
            )
        return httpx.Response(404)

    db = db_session["db"]
    asset = db_session["asset"]
    asset.linked_manual_id = "ABB-DIST-TRAFO-01"
    db.commit()

    client = _make_client(db_session, httpx.MockTransport(handler))
    try:
        tech = db_session["technician"]
        viewer = db_session["viewer"]
        eng = db_session["engineer"]

        # Technician and Viewer must be forbidden
        assert client.delete(
            "/api/v1/ai/assistant/manuals/ABB-DIST-TRAFO-01",
            headers=_auth_header(tech),
        ).status_code == status.HTTP_403_FORBIDDEN
        assert client.delete(
            "/api/v1/ai/assistant/manuals/ABB-DIST-TRAFO-01",
            headers=_auth_header(viewer),
        ).status_code == status.HTTP_403_FORBIDDEN

        # Path traversal must be rejected
        bad = client.delete(
            "/api/v1/ai/assistant/manuals/..%2Fsecret",
            headers=_auth_header(eng),
        )
        assert bad.status_code in (status.HTTP_400_BAD_REQUEST, status.HTTP_404_NOT_FOUND)

        # Engineer deletes manual -> proxies DELETE, unlinks asset, writes audit log
        ok = client.delete(
            "/api/v1/ai/assistant/manuals/ABB-DIST-TRAFO-01",
            headers=_auth_header(eng),
        )
        assert ok.status_code == status.HTTP_200_OK
        body = ok.json()
        assert body["status"] == "success"
        assert body["manual_id"] == "ABB-DIST-TRAFO-01"
        assert body["unlinked_assets"] == 1
        assert deleted_paths == ["/manual/ABB-DIST-TRAFO-01"]

        db.refresh(asset)
        assert asset.linked_manual_id is None

        audit = (
            db.query(AuditLog)
            .filter(AuditLog.action_type == "MANUAL_DELETE")
            .order_by(AuditLog.id.desc())
            .first()
        )
        assert audit is not None
        assert audit.user_id == eng.id
        assert "ABB-DIST-TRAFO-01" in (audit.details or "")
    finally:
        app.dependency_overrides.clear()
