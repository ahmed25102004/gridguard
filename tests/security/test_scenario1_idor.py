"""Scenario 1: cross-substation resource tampering (IDOR) and RBAC.

Part A tests the new helpers (rbac.py, object_authorization.py) on a small probe app.
Part B sends the same attacks to the real API routes.

Run from the project root:
    python -m pytest tests/security/test_scenario1_idor.py -v
"""
from types import SimpleNamespace as NS

import geoalchemy2.admin.dialects.sqlite as sqlite_admin

sqlite_admin.after_create = lambda *args, **kwargs: None
sqlite_admin.before_drop = lambda *args, **kwargs: None

import pytest
from fastapi import Body, Depends, FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.src.database import Base, get_db
from backend.src.helpers.auth import create_access_token, get_current_user
from backend.src.helpers.object_authorization import (
    authorize_asset,
    authorize_references,
    authorize_work_order,
    substation_denial,
)
from backend.src.main import app as real_app
from backend.src.middleware.rbac import require_permission
from backend.src.models import (
    Asset,
    AuditLog,
    Permission,
    Role,
    Substation,
    User,
    WorkOrder,
)
from backend.src.services.audit_service import verify_chain


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
@pytest.fixture(autouse=True)
def fake_redis(monkeypatch):
    import fakeredis
    from backend.src.helpers import login_protection, token_blacklist

    fake = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(login_protection, "redis_client", fake)
    monkeypatch.setattr(token_blacklist, "redis_client", fake)


def make_engine():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )

    @event.listens_for(engine, "connect")
    def _spatial(dbapi_connection, connection_record):
        dbapi_connection.create_function("GeomFromEWKT", 1, lambda x: x)
        dbapi_connection.create_function("AsEWKB", 1, lambda x: x)
        dbapi_connection.create_function("ST_AsBinary", 1, lambda x: x)

    return engine


@pytest.fixture()
def world():
    """Two substations, users of every kind, two assets and two work orders."""
    engine = make_engine()
    Base.metadata.create_all(engine)
    db = sessionmaker(autocommit=False, autoflush=False, bind=engine)()

    read = Permission(name="assets:read", description="read")
    write = Permission(name="assets:write", description="write")
    db.add_all([read, write])
    db.flush()
    roles = {
        "Admin": Role(name="Admin", description="a", permissions=[read, write]),
        "Engineer": Role(name="Engineer", description="e", permissions=[read, write]),
        "Technician": Role(name="Technician", description="t", permissions=[read]),
        "Guest": Role(name="Guest", description="g", permissions=[]),
    }
    db.add_all(roles.values())
    db.flush()

    def add_user(key, role, substation_id=None):
        user = User(
            email="%s@gridguard.io" % key,
            full_name=key,
            hashed_password="not-a-real-hash",
            role_id=roles[role].id,
            substation_id=substation_id,
            is_active=True,
        )
        db.add(user)
        db.flush()
        return NS(id=user.id, email=user.email, role=role)

    users = {"admin": add_user("admin", "Admin")}
    for sid in (1, 2):
        db.add(
            Substation(
                id=sid,
                name="Substation %d" % sid,
                code="SUB-%d" % sid,
                location="30.0, 31.0",
                voltage_level_kv=132.0,
                status="OPERATIONAL",
                created_by_id=users["admin"].id,
            )
        )
    db.flush()
    users["eng1"] = add_user("eng1", "Engineer", 1)
    users["eng2"] = add_user("eng2", "Engineer", 2)
    users["eng_nosub"] = add_user("eng_nosub", "Engineer")
    users["tech_a"] = add_user("tech_a", "Technician")
    users["tech_b"] = add_user("tech_b", "Technician")
    users["tech_s1"] = add_user("tech_s1", "Technician", 1)
    users["guest"] = add_user("guest", "Guest", 1)

    assets = {}
    for sid in (1, 2):
        asset = Asset(
            asset_id="AST-S%d-001" % sid,
            name="Asset of substation %d" % sid,
            asset_type="Transformer",
            manufacturer="ABB",
            substation_id=sid,
        )
        db.add(asset)
        db.flush()
        assets[sid] = asset
    orders = {}
    for sid, tech in ((1, "tech_a"), (2, "tech_b")):
        order = WorkOrder(
            title="Order of substation %d" % sid,
            substation_id=sid,
            asset_id=assets[sid].id,
            equipment_id=assets[sid].asset_id,
            status="Assigned",
            priority="Medium",
            assigned_to_id=users[tech].id,
            created_by_id=users["admin"].id,
        )
        db.add(order)
        db.flush()
        orders[sid] = order
    ids = NS(
        a1=assets[1].id, a2=assets[2].id, wo1=orders[1].id, wo2=orders[2].id
    )
    db.commit()

    yield NS(db=db, users=users, **ids.__dict__)
    db.close()
    Base.metadata.drop_all(engine)
    engine.dispose()


def hdr(user):
    token = create_access_token(
        data={"sub": user.email, "user_id": user.id, "role": user.role}
    )
    return {"Authorization": "Bearer " + token}


def denied_entries(world):
    stmt = select(AuditLog).where(AuditLog.action_type == "ACCESS_DENIED")
    return list(world.db.scalars(stmt.order_by(AuditLog.id)))


# ---------------------------------------------------------------------------
# Part A: probe app that uses the new helpers
# ---------------------------------------------------------------------------
@pytest.fixture()
def probe(world):
    app = FastAPI()

    def override_db():
        yield world.db

    app.dependency_overrides[get_db] = override_db

    @app.get("/probe/assets/{asset_id}")
    def probe_asset(
        asset_id: int,
        request: Request,
        db=Depends(get_db),
        user=Depends(get_current_user),
    ):
        return {"id": authorize_asset(db, user, asset_id, request).id}

    @app.get("/probe/work-orders/{work_order_id}")
    def probe_work_order(
        work_order_id: int,
        request: Request,
        db=Depends(get_db),
        user=Depends(get_current_user),
    ):
        return {"id": authorize_work_order(db, user, work_order_id, request).id}

    @app.post("/probe/references")
    def probe_references(
        request: Request,
        body: dict = Body(...),
        db=Depends(get_db),
        user=Depends(get_current_user),
    ):
        authorize_references(
            db,
            user,
            request,
            asset_id=body.get("asset_id"),
            work_order_id=body.get("work_order_id"),
            substation_id=body.get("substation_id"),
        )
        return {"ok": True}

    @app.post("/probe/write")
    @require_permission("assets:write")
    def probe_write():
        return {"ok": True}

    return TestClient(app)


def test_engineer_reads_asset_of_own_substation(probe, world):
    r = probe.get("/probe/assets/%d" % world.a1, headers=hdr(world.users["eng1"]))
    assert r.status_code == 200 and r.json()["id"] == world.a1


def test_changing_asset_id_to_another_substation_returns_403(probe, world):
    r = probe.get("/probe/assets/%d" % world.a2, headers=hdr(world.users["eng1"]))
    assert r.status_code == 403


def test_changing_work_order_id_to_another_substation_returns_403(probe, world):
    r = probe.get(
        "/probe/work-orders/%d" % world.wo2, headers=hdr(world.users["eng1"])
    )
    assert r.status_code == 403


def test_admin_may_read_every_substation(probe, world):
    admin = hdr(world.users["admin"])
    assert probe.get("/probe/assets/%d" % world.a2, headers=admin).status_code == 200
    assert (
        probe.get("/probe/work-orders/%d" % world.wo2, headers=admin).status_code
        == 200
    )


def test_unknown_id_looks_like_a_foreign_id_for_regular_users(probe, world):
    eng = hdr(world.users["eng1"])
    assert probe.get("/probe/assets/999999", headers=eng).status_code == 403
    assert probe.get("/probe/work-orders/999999", headers=eng).status_code == 403


def test_unknown_id_is_404_for_admin(probe, world):
    admin = hdr(world.users["admin"])
    assert probe.get("/probe/assets/999999", headers=admin).status_code == 404
    assert probe.get("/probe/work-orders/999999", headers=admin).status_code == 404


def test_user_without_substation_is_refused(probe, world):
    r = probe.get("/probe/assets/%d" % world.a1, headers=hdr(world.users["eng_nosub"]))
    assert r.status_code == 403


def test_technician_without_substation_reaches_only_assigned_work(probe, world):
    tech = hdr(world.users["tech_a"])
    assert probe.get("/probe/work-orders/%d" % world.wo1, headers=tech).status_code == 200
    assert probe.get("/probe/work-orders/%d" % world.wo2, headers=tech).status_code == 403
    assert probe.get("/probe/assets/%d" % world.a1, headers=tech).status_code == 200
    assert probe.get("/probe/assets/%d" % world.a2, headers=tech).status_code == 403


def test_technician_of_a_substation_cannot_open_unassigned_work_orders(probe, world):
    tech = hdr(world.users["tech_s1"])
    assert probe.get("/probe/assets/%d" % world.a1, headers=tech).status_code == 200
    assert probe.get("/probe/work-orders/%d" % world.wo1, headers=tech).status_code == 403


def test_payload_ids_are_checked(probe, world):
    eng = hdr(world.users["eng1"])

    def post(body):
        return probe.post("/probe/references", json=body, headers=eng).status_code

    assert post({"substation_id": 1, "asset_id": world.a1, "work_order_id": world.wo1}) == 200
    assert post({"substation_id": 2}) == 403
    assert post({"asset_id": world.a2}) == 403
    assert post({"work_order_id": world.wo2}) == 403
    assert post({"asset_id": 999999}) == 403


def test_refusal_is_written_to_the_audit_trail(probe, world):
    eng = world.users["eng1"]
    probe.get("/probe/assets/%d" % world.a2, headers=hdr(eng))
    entries = denied_entries(world)
    assert len(entries) == 1
    entry = entries[0]
    assert entry.user_id == eng.id
    assert entry.asset_id == world.a2 and entry.substation_id == 2
    assert entry.ip_address
    assert "ABAC" in entry.details


def test_unknown_id_refusal_is_logged_without_an_asset_reference(probe, world):
    probe.get("/probe/assets/999999", headers=hdr(world.users["eng1"]))
    entry = denied_entries(world)[0]
    assert entry.asset_id is None
    assert "999999" in entry.details


def test_allowed_requests_write_no_refusal(probe, world):
    probe.get("/probe/assets/%d" % world.a1, headers=hdr(world.users["eng1"]))
    assert denied_entries(world) == []


def test_audit_chain_stays_valid_after_refusals(probe, world):
    eng = hdr(world.users["eng1"])
    for _ in range(3):
        probe.get("/probe/assets/%d" % world.a2, headers=eng)
    report = verify_chain(world.db)
    assert report.valid and report.checked == 3


def test_rbac_allows_a_role_that_has_the_permission(probe, world):
    r = probe.post("/probe/write", headers=hdr(world.users["eng1"]))
    assert r.status_code == 200


def test_rbac_refuses_a_role_without_the_permission_and_logs_it(probe, world):
    tech = world.users["tech_a"]
    r = probe.post("/probe/write", headers=hdr(tech))
    assert r.status_code == 403
    entry = denied_entries(world)[0]
    assert entry.user_id == tech.id
    assert "RBAC" in entry.details and "assets:write" in entry.details


def test_rbac_refuses_a_role_with_no_permissions(probe, world):
    assert probe.post("/probe/write", headers=hdr(world.users["guest"])).status_code == 403


def test_rbac_requires_authentication(probe):
    assert probe.post("/probe/write").status_code == 401


def test_decorator_exposes_the_required_permission():
    @require_permission("assets:write")
    def endpoint():
        return None

    assert endpoint.required_permission == "assets:write"


def test_inactive_account_is_refused():
    user = NS(id=1, is_active=False, role=NS(name="Engineer"), substation_id=1)
    assert substation_denial(user, 1) == "the account is inactive"


# ---------------------------------------------------------------------------
# Part B: the same attacks against the real API routes
# ---------------------------------------------------------------------------
@pytest.fixture()
def real(world):
    def override_db():
        yield world.db

    real_app.dependency_overrides[get_db] = override_db
    yield TestClient(real_app)
    real_app.dependency_overrides.clear()


def test_real_asset_of_own_substation_is_readable(real, world):
    r = real.get("/assets/%d" % world.a1, headers=hdr(world.users["eng1"]))
    assert r.status_code == 200


def test_real_asset_id_tampering_returns_403_and_leaks_nothing(real, world):
    r = real.get("/assets/%d" % world.a2, headers=hdr(world.users["eng1"]))
    assert r.status_code == 403
    assert "AST-S2-001" not in r.text


def test_real_update_of_foreign_asset_returns_403(real, world):
    r = real.put(
        "/assets/%d" % world.a2,
        json={"name": "Hacked asset"},
        headers=hdr(world.users["eng1"]),
    )
    assert r.status_code == 403


def test_real_moving_own_asset_to_another_substation_returns_403(real, world):
    r = real.put(
        "/assets/%d" % world.a1,
        json={"substation_id": 2},
        headers=hdr(world.users["eng1"]),
    )
    assert r.status_code == 403


def test_real_creating_asset_in_another_substation_returns_403(real, world):
    payload = {
        "asset_id": "AST-NEW-001",
        "name": "New asset",
        "manufacturer": "ABB",
        "substation_id": 2,
    }
    r = real.post("/assets", json=payload, headers=hdr(world.users["eng1"]))
    assert r.status_code == 403


def test_real_work_order_id_tampering_returns_403(real, world):
    r = real.get("/work-orders/%d" % world.wo2, headers=hdr(world.users["eng1"]))
    assert r.status_code == 403


def test_real_status_change_of_foreign_work_order_returns_403(real, world):
    r = real.put(
        "/work-orders/%d/status" % world.wo2,
        json={"status": "In Progress"},
        headers=hdr(world.users["eng1"]),
    )
    assert r.status_code == 403


def test_real_assigning_foreign_work_order_returns_403(real, world):
    r = real.post(
        "/work-orders/%d/assign" % world.wo2,
        json={"technician_id": world.users["tech_a"].id},
        headers=hdr(world.users["eng1"]),
    )
    assert r.status_code == 403


def test_real_creating_work_order_in_another_substation_returns_403(real, world):
    r = real.post(
        "/work-orders",
        json={"title": "Tamper", "priority": "Low", "substation_id": 2},
        headers=hdr(world.users["eng1"]),
    )
    assert r.status_code == 403


def test_real_technician_sees_only_assigned_work_orders(real, world):
    tech = hdr(world.users["tech_a"])
    listed = real.get("/work-orders", headers=tech)
    assert listed.status_code == 200
    assert [w["id"] for w in listed.json()] == [world.wo1]
    assert real.get("/work-orders/%d" % world.wo1, headers=tech).status_code == 200
    assert real.get("/work-orders/%d" % world.wo2, headers=tech).status_code == 403


def test_real_technician_cannot_open_an_unrelated_asset(real, world):
    r = real.get("/assets/%d" % world.a2, headers=hdr(world.users["tech_a"]))
    assert r.status_code in (403, 404)  # never 200


def test_real_routes_require_a_token(real, world):
    assert real.get("/assets/%d" % world.a1).status_code == 401
    assert real.get("/work-orders/%d" % world.wo1).status_code == 401