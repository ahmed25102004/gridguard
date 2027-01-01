"""Sprint 8 — Multi-Tenancy SQL Scoping, Middleware RBAC, Role Management & Security API Tests.

Verifies:
1. Zero cross-substation read/write leakage across all SQL queries (ORM `do_orm_execute` + `before_flush`).
2. Pre-handler middleware authorization (`TenantScopingMiddleware`) executing before route handlers.
3. Granular Role & Permission Management REST APIs (`GET /roles`, `POST /roles`, `PUT /users/{id}/role`).
4. Strict server-side authorization on Work Order mutations and Asset status changes.
5. Centralized Cybersecurity Posture & Vulnerability Findings REST endpoints (`/security/*`).
"""
from __future__ import annotations

import os
import sys
from types import SimpleNamespace

import fakeredis
import geoalchemy2.admin.dialects.sqlite as sqlite_admin
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

sqlite_admin.after_create = lambda *args, **kwargs: None
sqlite_admin.before_drop = lambda *args, **kwargs: None

from backend.src.database import Base, get_db  # noqa: E402
from backend.src.helpers import login_protection, token_blacklist  # noqa: E402
from backend.src.helpers.auth import create_access_token, hash_password  # noqa: E402
from backend.src.main import app  # noqa: E402
from backend.src.middleware.tenant_scoping import (  # noqa: E402
    TenantContext,
    install_tenant_sql_scoping,
    tenant_scope_context,
)
from backend.src.models import (  # noqa: E402
    Alert,
    Asset,
    AuditLog,
    Role,
    Substation,
    TelemetryAlert,
    TelemetryReading,
    User,
    WorkOrder,
)
from backend.src.schemas.tenant_scope import TenantAccessDenied  # noqa: E402
from backend.src.services.audit_service import verify_chain  # noqa: E402
from backend.src.services.permission_service import PermissionService  # noqa: E402


@pytest.fixture(autouse=True)
def _mock_redis(monkeypatch):
    fake = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(login_protection, "redis_client", fake)
    monkeypatch.setattr(token_blacklist, "redis_client", fake)


@pytest.fixture()
def env():
    """Isolated SQLite DB with two substations, seeded granular permissions, users, assets & WOs."""
    install_tenant_sql_scoping()
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _spatial(dbapi_connection, connection_record):
        dbapi_connection.create_function("GeomFromEWKT", 1, lambda x: x)
        dbapi_connection.create_function("AsEWKB", 1, lambda x: x)
        dbapi_connection.create_function("ST_AsBinary", 1, lambda x: x)

    Base.metadata.create_all(engine)
    SessionTesting = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db = SessionTesting()

    # Seed Sprint 8 granular permissions and Admin/Engineer/Technician roles
    PermissionService.ensure_default_permissions(db)
    roles = {r.name: r for r in db.query(Role).all()}

    sub1 = Substation(
        id=1,
        name="Cairo North 220kV",
        code="SUB-CAI-01",
        location="30.0444, 31.2357",
        voltage_level_kv=220.0,
        status="OPERATIONAL",
    )
    sub2 = Substation(
        id=2,
        name="Alexandria West 132kV",
        code="SUB-ALX-02",
        location="31.2001, 29.9187",
        voltage_level_kv=132.0,
        status="OPERATIONAL",
    )
    db.add_all([sub1, sub2])
    db.flush()

    pw = hash_password("GridGuard@2027!")
    admin = User(
        email="admin@gridguard.ai",
        hashed_password=pw,
        full_name="Platform Admin",
        role_id=roles["Admin"].id,
        substation_id=None,
        is_active=True,
    )
    eng1 = User(
        email="eng.cairo@gridguard.ai",
        hashed_password=pw,
        full_name="Cairo Engineer",
        role_id=roles["Engineer"].id,
        substation_id=sub1.id,
        is_active=True,
    )
    eng2 = User(
        email="eng.alex@gridguard.ai",
        hashed_password=pw,
        full_name="Alex Engineer",
        role_id=roles["Engineer"].id,
        substation_id=sub2.id,
        is_active=True,
    )
    tech1 = User(
        email="tech.cairo@gridguard.ai",
        hashed_password=pw,
        full_name="Cairo Technician",
        role_id=roles["Technician"].id,
        substation_id=sub1.id,
        is_active=True,
    )
    tech2 = User(
        email="tech.alex@gridguard.ai",
        hashed_password=pw,
        full_name="Alex Technician",
        role_id=roles["Technician"].id,
        substation_id=sub2.id,
        is_active=True,
    )
    db.add_all([admin, eng1, eng2, tech1, tech2])
    db.flush()

    asset1 = Asset(
        asset_id="TR-CAI-001",
        name="Cairo Transformer T1",
        asset_type="Transformer",
        manufacturer="Raychem RPG",
        status="Active",
        health_score=95.0,
        substation_id=sub1.id,
    )
    asset2 = Asset(
        asset_id="TR-ALX-002",
        name="Alexandria Transformer T2",
        asset_type="Transformer",
        manufacturer="Siemens",
        status="Active",
        health_score=92.0,
        substation_id=sub2.id,
    )
    db.add_all([asset1, asset2])
    db.flush()

    wo1 = WorkOrder(
        title="Inspect Cairo Transformer Oil",
        status="Assigned",
        priority="High",
        substation_id=sub1.id,
        asset_id=asset1.id,
        equipment_id=asset1.asset_id,
        assigned_to_id=tech1.id,
        created_by_id=eng1.id,
        version_id=1,
    )
    wo2 = WorkOrder(
        title="Calibrate Alex Relay",
        status="Assigned",
        priority="Medium",
        substation_id=sub2.id,
        asset_id=asset2.id,
        equipment_id=asset2.asset_id,
        assigned_to_id=tech2.id,
        created_by_id=eng2.id,
        version_id=1,
    )
    db.add_all([wo1, wo2])

    tr1 = TelemetryReading(
        asset_code=asset1.asset_id,
        asset_pk=asset1.id,
        substation_id=sub1.id,
        temperature_c=64.0,
        load_percent=71.0,
        source="esp32_http",
    )
    tr2 = TelemetryReading(
        asset_code=asset2.asset_id,
        asset_pk=asset2.id,
        substation_id=sub2.id,
        temperature_c=78.0,
        load_percent=83.0,
        source="esp32_http",
    )
    ta1 = TelemetryAlert(
        asset_code=asset1.asset_id,
        asset_pk=asset1.id,
        substation_id=sub1.id,
        rule_code="HIGH_TEMP",
        severity="WARNING",
        title="Cairo Temp Warning",
        message="High oil temp on T1",
    )
    ta2 = TelemetryAlert(
        asset_code=asset2.asset_id,
        asset_pk=asset2.id,
        substation_id=sub2.id,
        rule_code="HIGH_LOAD",
        severity="CRITICAL",
        title="Alex Load Critical",
        message="Overload on T2",
    )
    al1 = Alert(
        asset_id=asset1.asset_id,
        asset_pk=asset1.id,
        substation_id=sub1.id,
        rule_code="OIL_TEMP",
        severity="WARNING",
        metric_name="temperature_c",
        metric_value=82.0,
        threshold=80.0,
        title="Cairo Alert",
        message="Oil temp warning",
        dedup_key="sub1:oil",
    )
    al2 = Alert(
        asset_id=asset2.asset_id,
        asset_pk=asset2.id,
        substation_id=sub2.id,
        rule_code="SF6_LOW",
        severity="CRITICAL",
        metric_name="sf6_pressure_bar",
        metric_value=4.1,
        threshold=5.0,
        title="Alex Alert",
        message="SF6 drop",
        dedup_key="sub2:sf6",
    )
    db.add_all([tr1, tr2, ta1, ta2, al1, al2])
    db.commit()

    def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)

    def auth_headers(user: User) -> dict[str, str]:
        token = create_access_token(
            {
                "sub": user.email,
                "user_id": user.id,
                "role": user.role.name,
                "substation_id": user.substation_id,
            }
        )
        return {"Authorization": f"Bearer {token}"}

    yield SimpleNamespace(
        db=db,
        client=client,
        hdr=auth_headers,
        sub1=sub1,
        sub2=sub2,
        admin=admin,
        eng1=eng1,
        eng2=eng2,
        tech1=tech1,
        tech2=tech2,
        asset1=asset1,
        asset2=asset2,
        wo1=wo1,
        wo2=wo2,
    )

    app.dependency_overrides.clear()
    db.close()
    engine.dispose()


# ---------------------------------------------------------------------------
# 1. SQL-Level Multi-Tenancy Scoping (do_orm_execute + before_flush)
# ---------------------------------------------------------------------------


def test_sql_select_queries_automatically_isolated_by_substation(env):
    """Unfiltered ORM SELECT queries inside a tenant context must never leak foreign rows."""
    ctx_sub1 = TenantContext(
        user_id=env.eng1.id,
        email=env.eng1.email,
        role="Engineer",
        substation_id=1,
        is_global_admin=False,
    )
    with tenant_scope_context(ctx_sub1):
        assets = env.db.scalars(select(Asset)).all()
        work_orders = env.db.scalars(select(WorkOrder)).all()
        substations = env.db.scalars(select(Substation)).all()
        readings = env.db.scalars(select(TelemetryReading)).all()
        t_alerts = env.db.scalars(select(TelemetryAlert)).all()
        alerts = env.db.scalars(select(Alert)).all()

    assert [a.asset_id for a in assets] == ["TR-CAI-001"]
    assert [w.substation_id for w in work_orders] == [1]
    assert [s.id for s in substations] == [1]
    assert [r.substation_id for r in readings] == [1]
    assert [a.substation_id for a in t_alerts] == [1]
    assert [a.substation_id for a in alerts] == [1]


def test_sql_before_flush_blocks_cross_substation_insert_and_update(env):
    """Direct ORM writes targeting a foreign substation must be rejected before SQL flush."""
    ctx_sub1 = TenantContext(
        user_id=env.eng1.id,
        email=env.eng1.email,
        role="Engineer",
        substation_id=1,
        is_global_admin=False,
    )
    with tenant_scope_context(ctx_sub1):
        rogue = Asset(
            asset_id="TR-ROGUE-999",
            name="Cross Tenant Write",
            asset_type="Transformer",
            manufacturer="ABB",
            status="Active",
            health_score=100.0,
            substation_id=2,
        )
        env.db.add(rogue)
        with pytest.raises(TenantAccessDenied):
            env.db.flush()
        env.db.rollback()

    # Verify Admin global context sees both substations and rogue row was never written
    ctx_admin = TenantContext(
        user_id=env.admin.id,
        email=env.admin.email,
        role="Admin",
        substation_id=None,
        is_global_admin=True,
    )
    with tenant_scope_context(ctx_admin):
        codes = [a.asset_id for a in env.db.scalars(select(Asset)).all()]
    assert sorted(codes) == ["TR-ALX-002", "TR-CAI-001"]


# ---------------------------------------------------------------------------
# 2. HTTP Multi-Tenancy Boundary Enforcement via Middleware
# ---------------------------------------------------------------------------


def test_http_multi_tenant_isolation_zero_leakage(env):
    # Engineer 1 sees only Substation 1 assets, work orders, substations, telemetry
    res_assets = env.client.get("/assets", headers=env.hdr(env.eng1))
    assert res_assets.status_code == 200
    assert [a["asset_id"] for a in res_assets.json()["items"]] == ["TR-CAI-001"]

    res_wo = env.client.get("/work-orders", headers=env.hdr(env.eng1))
    assert res_wo.status_code == 200
    assert [w["substation_id"] for w in res_wo.json()] == [1]

    res_subs = env.client.get("/substations", headers=env.hdr(env.eng1))
    assert res_subs.status_code == 200
    assert [s["id"] for s in res_subs.json()] == [1]

    res_tel = env.client.get("/telemetry/latest", headers=env.hdr(env.eng1))
    assert res_tel.status_code == 200
    assert [r["substation_id"] for r in res_tel.json()] == [1]

    # Tampered query param (?substation_id=2 and duplicate ?substation_id=1&substation_id=2) blocked in middleware
    assert (
        env.client.get("/assets?substation_id=2", headers=env.hdr(env.eng1)).status_code
        == 403
    )
    assert (
        env.client.get(
            "/assets?substation_id=1&substation_id=2", headers=env.hdr(env.eng1)
        ).status_code
        == 403
    )
    # Cross-substation direct ID access blocked without leaking foreign code
    res_foreign = env.client.get(
        f"/assets/{env.asset2.id}", headers=env.hdr(env.eng1)
    )
    assert res_foreign.status_code == 403
    assert "TR-ALX-002" not in res_foreign.text

    # Admin retains cross-substation visibility
    res_admin = env.client.get("/assets", headers=env.hdr(env.admin))
    assert res_admin.status_code == 200
    assert sorted(a["asset_id"] for a in res_admin.json()["items"]) == [
        "TR-ALX-002",
        "TR-CAI-001",
    ]


# ---------------------------------------------------------------------------
# 3. Strict Server-Side Authorization on Work Orders & Asset Status Changes
# ---------------------------------------------------------------------------


def test_work_order_mutations_and_asset_status_authorization_in_middleware(env):
    # Technician CANNOT create work orders, assign work orders, or change asset status
    r_wo_create = env.client.post(
        "/work-orders",
        json={"title": "Unauthorized WO", "priority": "High", "substation_id": 1},
        headers=env.hdr(env.tech1),
    )
    assert r_wo_create.status_code == 403

    r_wo_assign = env.client.post(
        f"/work-orders/{env.wo1.id}/assign",
        json={"technician_id": env.tech1.id},
        headers=env.hdr(env.tech1),
    )
    assert r_wo_assign.status_code == 403

    r_asset_status = env.client.patch(
        f"/assets/{env.asset1.id}/status",
        json={"status": "Fault", "reason": "Unauthorized attempt"},
        headers=env.hdr(env.tech1),
    )
    assert r_asset_status.status_code == 403

    # Verify ACCESS_DENIED audit entries were recorded by middleware
    denials = (
        env.db.query(AuditLog)
        .filter(
            AuditLog.action_type == "ACCESS_DENIED",
            AuditLog.user_id == env.tech1.id,
        )
        .all()
    )
    assert len(denials) >= 3

    # Technician CAN execute assigned work order transition inside their substation
    r_exec = env.client.put(
        f"/work-orders/{env.wo1.id}/status",
        json={"status": "In Progress"},
        headers=env.hdr(env.tech1),
    )
    assert r_exec.status_code == 200
    assert r_exec.json()["status"] == "In Progress"

    # Engineer CAN update asset status in their own substation, but NOT in substation 2
    r_eng_ok = env.client.patch(
        f"/assets/{env.asset1.id}/status",
        json={"status": "Maintenance", "reason": "Planned DGA oil sampling"},
        headers=env.hdr(env.eng1),
    )
    assert r_eng_ok.status_code == 200
    assert r_eng_ok.json()["status"] == "Maintenance"

    r_eng_cross = env.client.patch(
        f"/assets/{env.asset2.id}/status",
        json={"status": "Fault"},
        headers=env.hdr(env.eng1),
    )
    assert r_eng_cross.status_code == 403


# ---------------------------------------------------------------------------
# 4. Role & Permission Management Endpoints (GET/POST /roles, PUT /users/{id}/role)
# ---------------------------------------------------------------------------


def test_role_management_endpoints_and_immediate_db_enforcement(env):
    # Non-Admin (Engineer & Technician) blocked from Role management in middleware
    assert env.client.get("/roles", headers=env.hdr(env.eng1)).status_code == 403
    assert env.client.get("/roles", headers=env.hdr(env.tech1)).status_code == 403
    assert (
        env.client.post(
            "/roles",
            json={"name": "RogueRole", "permissions": ["assets:read"]},
            headers=env.hdr(env.eng1),
        ).status_code
        == 403
    )

    # Admin lists roles and permissions catalog
    r_list = env.client.get("/roles", headers=env.hdr(env.admin))
    assert r_list.status_code == 200
    role_names = {r["name"] for r in r_list.json()}
    assert {"Admin", "Engineer", "Technician"}.issubset(role_names)

    r_perms = env.client.get("/roles/permissions", headers=env.hdr(env.admin))
    assert r_perms.status_code == 200
    assert any(p["name"] == "assets:status" for p in r_perms.json())

    # Unknown permission rejected with 422
    r_bad_perm = env.client.post(
        "/roles",
        json={"name": "InvalidRole", "permissions": ["nonexistent:perm"]},
        headers=env.hdr(env.admin),
    )
    assert r_bad_perm.status_code == 422

    # Create custom role with assets:write ONLY (without assets:status)
    r_create = env.client.post(
        "/roles",
        json={
            "name": "AssetCatalogEditor",
            "description": "Can edit asset metadata but cannot change operational status",
            "permissions": ["substations:read", "assets:read", "assets:write"],
        },
        headers=env.hdr(env.admin),
    )
    assert r_create.status_code == 201
    custom_role = r_create.json()
    assert custom_role["name"] == "AssetCatalogEditor"
    assert sorted(custom_role["permissions"]) == [
        "assets:read",
        "assets:write",
        "substations:read",
    ]

    # Duplicate role name rejected with 409
    r_dup = env.client.post(
        "/roles",
        json={"name": "assetcatalogeditor", "permissions": ["assets:read"]},
        headers=env.hdr(env.admin),
    )
    assert r_dup.status_code == 409

    # Keep tech1's EXISTING JWT token BEFORE role reassignment
    existing_tech_headers = env.hdr(env.tech1)

    # Reassign tech1 -> AssetCatalogEditor AND move tenant scope to Substation 2
    r_assign = env.client.put(
        f"/users/{env.tech1.id}/role",
        json={
            "role_id": custom_role["id"],
            "substation_id": 2,
            "update_substation": True,
        },
        headers=env.hdr(env.admin),
    )
    assert r_assign.status_code == 200
    assert r_assign.json()["role"] == "AssetCatalogEditor"
    assert r_assign.json()["substation_id"] == 2

    # Immediate reflection WITHOUT re-issuing JWT:
    # 1) tech1 now sees ONLY Substation 2 assets (not Substation 1!)
    r_assets_after = env.client.get("/assets", headers=existing_tech_headers)
    assert r_assets_after.status_code == 200
    assert [a["asset_id"] for a in r_assets_after.json()["items"]] == ["TR-ALX-002"]

    # 2) tech1 CAN now update asset metadata on Substation 2 (has assets:write)
    r_edit_ok = env.client.put(
        f"/assets/{env.asset2.id}",
        json={"name": "Alexandria Transformer T2 Updated"},
        headers=existing_tech_headers,
    )
    assert r_edit_ok.status_code == 200

    # 3) tech1 is STILL blocked from changing asset status (lacks assets:status)
    r_status_denied = env.client.patch(
        f"/assets/{env.asset2.id}/status",
        json={"status": "Fault"},
        headers=existing_tech_headers,
    )
    assert r_status_denied.status_code == 403

    # Last-active-Admin self-demotion guard blocks demoting the sole Admin
    r_demote = env.client.put(
        f"/users/{env.admin.id}/role",
        json={"role_name": "Technician"},
        headers=env.hdr(env.admin),
    )
    assert r_demote.status_code == 400
    assert "last active Administrator" in r_demote.json()["detail"]


# ---------------------------------------------------------------------------
# 5. Centralized Cybersecurity Posture & Vulnerability Findings APIs
# ---------------------------------------------------------------------------


def test_security_posture_findings_filtering_and_retest_flow(env):
    # Technician blocked from /security/posture and /security/findings
    assert env.client.get("/security/posture", headers=env.hdr(env.tech1)).status_code == 403
    assert env.client.get("/security/findings", headers=env.hdr(env.tech1)).status_code == 403

    # Engineer blocked from mutating endpoints (seed & retest)
    assert (
        env.client.post(
            "/security/findings/seed-baseline", headers=env.hdr(env.eng1)
        ).status_code
        == 403
    )

    # Admin seeds baseline findings idempotently
    r_seed = env.client.post(
        "/security/findings/seed-baseline", headers=env.hdr(env.admin)
    )
    assert r_seed.status_code == 200
    assert r_seed.json()["seeded"] >= 6

    # Second seed call is idempotent (0 newly seeded)
    r_seed2 = env.client.post(
        "/security/findings/seed-baseline", headers=env.hdr(env.admin)
    )
    assert r_seed2.status_code == 200
    assert r_seed2.json()["seeded"] == 0

    # Engineer CAN read posture and filter findings by Severity & Status
    r_posture = env.client.get("/security/posture", headers=env.hdr(env.eng1))
    assert r_posture.status_code == 200
    posture = r_posture.json()
    assert 0.0 <= posture["security_score"] <= 100.0
    assert posture["audit_chain"]["valid"] is True

    r_crit = env.client.get(
        "/security/findings?severity=Critical", headers=env.hdr(env.eng1)
    )
    assert r_crit.status_code == 200
    assert r_crit.json()["total"] >= 1
    assert all(f["severity"] == "Critical" for f in r_crit.json()["items"])

    r_confirmed = env.client.get(
        "/security/findings?status=Confirmed", headers=env.hdr(env.eng1)
    )
    assert r_confirmed.status_code == 200
    assert r_confirmed.json()["total"] >= 1
    assert all(f["status"] == "Confirmed" for f in r_confirmed.json()["items"])

    # Admin records a passing retest on a Confirmed finding -> transitions to Resolved
    target_finding = r_confirmed.json()["items"][0]
    before_score = posture["security_score"]

    r_retest = env.client.post(
        f"/security/findings/{target_finding['finding_id']}/retest",
        json={
            "outcome": "passed",
            "notes": "Verified fix via automated Sprint 8 security regression suite.",
        },
        headers=env.hdr(env.admin),
    )
    assert r_retest.status_code == 200
    updated = r_retest.json()
    assert updated["status"] == "Resolved"
    assert len(updated["retest_history"]) == len(target_finding["retest_history"]) + 1
    assert updated["retest_history"][-1]["outcome"] == "passed"
    assert updated["retest_history"][-1]["retested_by"] == env.admin.email

    # Live security posture score improves and audit hash chain remains cryptographically valid
    after_posture = env.client.get(
        "/security/posture", headers=env.hdr(env.admin)
    ).json()
    assert after_posture["security_score"] >= before_score
    assert after_posture["audit_chain"]["valid"] is True
    assert verify_chain(env.db).valid is True
