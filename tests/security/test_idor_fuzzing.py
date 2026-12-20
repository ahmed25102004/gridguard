"""Sprint 6 tests: IDOR fuzzing (50+ attack vectors) and work order signatures.

Run from the project root:
    python -m pytest tests/security/test_idor_fuzzing.py -v
"""
import asyncio
import gzip
import importlib.util
import json
import re
import sys
import time
from pathlib import Path
from types import SimpleNamespace as NS

import geoalchemy2.admin.dialects.sqlite as sqlite_admin

sqlite_admin.after_create = lambda *args, **kwargs: None
sqlite_admin.before_drop = lambda *args, **kwargs: None

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.src.database import Base, get_db
from backend.src.helpers.auth import create_access_token
from backend.src.helpers.order_signature import (
    KeyRing,
    SignatureConfigError,
    assignment_block,
    canonical_message,
    sign_assignment,
    verify_assignment,
)
from backend.src.main import app as real_app
from backend.src.middleware.signature_validator import (
    SignatureValidatorMiddleware,
    decode_body,
    find_violations,
    BodyTooLarge,
)
from backend.src.models import Alert, Asset, FieldWorkLog, Permission, Role, Substation, User, WorkOrder
from backend.src.routes.sync import router as sync_router

FUZZER_PATH = Path(__file__).resolve().parents[2] / "security-tools" / "appsec" / "idor_fuzzer.py"
_spec = importlib.util.spec_from_file_location("idor_fuzzer", FUZZER_PATH)
idor_fuzzer = importlib.util.module_from_spec(_spec)
sys.modules["idor_fuzzer"] = idor_fuzzer
_spec.loader.exec_module(idor_fuzzer)

SECRET = "a" * 32
RING = KeyRing.from_pairs([("k1", SECRET)])
FIELDS = dict(work_order_id=42, assigned_to_id=7, substation_id=1, asset_id=9)


# ---------------------------------------------------------------------------
# 1. HMAC signatures
# ---------------------------------------------------------------------------
def test_valid_signature_verifies():
    signature = sign_assignment(RING, **FIELDS)
    assert signature.startswith("v1.k1.") and len(signature.split(".")[2]) == 64
    assert verify_assignment(RING, signature, FIELDS)


@pytest.mark.parametrize(
    "field, value",
    [("work_order_id", 43), ("assigned_to_id", 8), ("substation_id", 2), ("asset_id", 10),
     ("assigned_to_id", None), ("asset_id", None)],
)
def test_any_changed_field_invalidates_the_signature(field, value):
    signature = sign_assignment(RING, **FIELDS)
    assert not verify_assignment(RING, signature, {**FIELDS, field: value})


def test_missing_assignment_fields_are_signed_as_none():
    fields = dict(work_order_id=5, assigned_to_id=None, substation_id=1, asset_id=None)
    signature = sign_assignment(RING, **fields)
    assert verify_assignment(RING, signature, fields)
    assert not verify_assignment(RING, signature, {**fields, "asset_id": 3})


@pytest.mark.parametrize(
    "signature",
    ["", "v1.k1.", "v2.k1." + "0" * 64, "v1.k9." + "0" * 64, "v1.k1." + "0" * 63,
     "v1.k1.extra." + "0" * 64, "x" * 500, 12345, None, ["v1.k1." + "0" * 64]],
)
def test_malformed_signatures_never_verify_and_never_raise(signature):
    assert verify_assignment(RING, signature, FIELDS) is False


def test_uppercase_digest_is_rejected():
    signature = sign_assignment(RING, **FIELDS)
    head, key_id, digest = signature.split(".")
    assert not verify_assignment(RING, ".".join([head, key_id, digest.upper()]), FIELDS)


@pytest.mark.parametrize("bad", [True, "7", 7.5, -1, 0])
def test_non_integer_fields_are_refused(bad):
    assert verify_assignment(RING, sign_assignment(RING, **FIELDS), {**FIELDS, "assigned_to_id": bad}) is False
    with pytest.raises(ValueError):
        canonical_message({**FIELDS, "assigned_to_id": bad})


def test_a_different_key_cannot_verify():
    other = KeyRing.from_pairs([("k1", "b" * 32)])
    assert not verify_assignment(other, sign_assignment(RING, **FIELDS), FIELDS)


def test_key_rotation_keeps_old_signatures_valid_until_the_old_key_is_removed():
    old_signature = sign_assignment(RING, **FIELDS)
    rotated = KeyRing.from_pairs([("k2", "c" * 32), ("k1", SECRET)])
    assert verify_assignment(rotated, old_signature, FIELDS)
    assert sign_assignment(rotated, **FIELDS).split(".")[1] == "k2"
    retired = KeyRing.from_pairs([("k2", "c" * 32)])
    assert not verify_assignment(retired, old_signature, FIELDS)


def test_keys_come_from_the_environment_and_secrets_must_be_long():
    ring = KeyRing.from_env({"ORDER_HMAC_KEYS": "k2:%s,k1:%s" % ("c" * 32, SECRET)})
    assert [key_id for key_id, _ in ring.keys] == ["k2", "k1"]
    with pytest.raises(SignatureConfigError):
        KeyRing.from_env({"ORDER_HMAC_KEYS": "k1:short"})
    with pytest.raises(SignatureConfigError):
        KeyRing.from_env({"ORDER_HMAC_KEYS": "no-separator"})


def test_without_keys_everything_fails_closed():
    empty = KeyRing.from_env({})
    assert not empty
    with pytest.raises(SignatureConfigError):
        sign_assignment(empty, **FIELDS)
    assert verify_assignment(empty, sign_assignment(RING, **FIELDS), FIELDS) is False


def test_assignment_block_helper_matches_the_row():
    row = NS(id=42, assigned_to_id=7, substation_id=1, asset_id=9)
    block = assignment_block(RING, row)
    assert verify_assignment(RING, block["signature"], {"work_order_id": 42, **{k: block[k] for k in ("assigned_to_id", "substation_id", "asset_id")}})


# ---------------------------------------------------------------------------
# 2. Signature validator middleware (plain ASGI harness, no server)
# ---------------------------------------------------------------------------
def make_mutation(**override):
    block = {"assigned_to_id": 7, "substation_id": 1, "asset_id": 9,
             "signature": sign_assignment(RING, **FIELDS)}
    mutation = {"idempotency_key": "key-0001", "entity_type": "work_order",
                "operation": "status_transition", "entity_id": "42",
                "client_timestamp": "2026-01-01T00:00:00Z",
                "payload": {"status": "In Progress", "assignment": block}}
    mutation.update(override)
    return mutation


def push_body(*mutations):
    return json.dumps({"device_id": "dev-1", "mutations": list(mutations)}).encode()


def call_middleware(raw, headers=(), path="/sync/push", method="POST", **options):
    seen = {}
    events = []

    async def downstream(scope, receive, send):
        message = await receive()
        seen["body"] = message["body"]
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"{}"})

    options.setdefault("keyring", RING)
    middleware = SignatureValidatorMiddleware(downstream, on_event=events.append, **options)
    sent = []
    queue = [{"type": "http.request", "body": raw, "more_body": False}]

    async def receive():
        return queue.pop(0) if queue else {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "method": method, "path": path, "client": ("10.0.0.5", 5000),
             "headers": [(b"content-type", b"application/json")] + list(headers)}
    asyncio.run(middleware(scope, receive, send))
    return NS(status=sent[0]["status"], downstream_body=seen.get("body"), events=events,
              body=json.loads(sent[1]["body"]) if len(sent) > 1 else None)


def test_signed_mutation_passes_with_the_body_untouched():
    raw = push_body(make_mutation())
    result = call_middleware(raw)
    assert result.status == 200 and result.downstream_body == raw and result.events == []


def test_missing_assignment_block_is_rejected_and_audited():
    result = call_middleware(push_body(make_mutation(payload={"status": "x"})))
    assert result.status == 403
    assert result.body["rejected"][0]["reason"] == "signed assignment block is missing"
    event = result.events[0]
    assert event["action_type"] == "SIGNATURE_REJECTED" and event["status_code"] == 403
    assert event["ip_address"] == "10.0.0.5" and event["resource_id"] == "42"
    assert result.downstream_body is None


@pytest.mark.parametrize("field, value", [("assigned_to_id", 8), ("substation_id", 2), ("asset_id", 10)])
def test_modified_assignment_block_is_rejected(field, value):
    mutation = make_mutation()
    mutation["payload"]["assignment"][field] = value
    assert call_middleware(push_body(mutation)).status == 403


@pytest.mark.parametrize("field, value", [("assigned_to_id", 99), ("substation_id", 2), ("asset_id", 77)])
def test_payload_that_contradicts_the_signed_assignment_is_rejected(field, value):
    mutation = make_mutation()
    mutation["payload"][field] = value
    result = call_middleware(push_body(mutation))
    assert result.status == 403 and "differs" in result.body["rejected"][0]["reason"]


def test_signature_copied_to_another_work_order_is_rejected():
    assert call_middleware(push_body(make_mutation(entity_id="43"))).status == 403


@pytest.mark.parametrize("entity_id", [None, 42, "abc", "42.0", "-1", "٤٢", "9" * 30])
def test_invalid_entity_ids_are_rejected(entity_id):
    assert call_middleware(push_body(make_mutation(entity_id=entity_id))).status == 403


def test_one_bad_mutation_rejects_the_whole_batch():
    good = make_mutation(idempotency_key="key-good")
    bad = make_mutation(idempotency_key="key-bad", payload={"status": "x"})
    result = call_middleware(push_body(good, bad))
    assert result.status == 403 and [r["idempotency_key"] for r in result.body["rejected"]] == ["key-bad"]


def test_gzip_body_is_checked_and_the_original_bytes_are_handed_on():
    compressed = gzip.compress(push_body(make_mutation()))
    ok = call_middleware(compressed, headers=[(b"content-encoding", b"gzip")])
    assert ok.status == 200 and ok.downstream_body == compressed
    bad = gzip.compress(push_body(make_mutation(payload={})))
    assert call_middleware(bad, headers=[(b"content-encoding", b"gzip")]).status == 403


def test_gzip_bomb_is_refused_with_413():
    bomb = gzip.compress(b"0" * (11 * 1024 * 1024))
    assert call_middleware(bomb, headers=[(b"content-encoding", b"gzip")]).status == 413
    with pytest.raises(BodyTooLarge):
        decode_body(bomb, "gzip")


def test_operations_without_an_earlier_signature_are_not_covered():
    assert call_middleware(push_body(make_mutation(operation="create", payload={"title": "x"}))).status == 200
    assert call_middleware(push_body(make_mutation(entity_type="asset"))).status == 200


def test_other_paths_and_methods_are_untouched():
    raw = push_body(make_mutation(payload={}))
    assert call_middleware(raw, path="/assets").status == 200
    assert call_middleware(b"", method="GET").status == 200


@pytest.mark.parametrize("path", ["/sync/push", "/sync/push/", "/api/v1/sync/push", "/api/v1/sync/push/"])
def test_both_push_paths_are_protected(path):
    assert call_middleware(push_body(make_mutation(payload={})), path=path).status == 403


def test_report_mode_records_but_lets_the_request_through():
    raw = push_body(make_mutation(payload={}))
    result = call_middleware(raw, mode="report")
    assert result.status == 200 and result.downstream_body == raw
    assert result.events[0]["action_type"] == "SIGNATURE_REPORT"


def test_off_mode_checks_nothing():
    assert call_middleware(push_body(make_mutation(payload={})), mode="off").status == 200


def test_missing_keys_fail_closed_with_503():
    result = call_middleware(push_body(make_mutation()), keyring=KeyRing())
    assert result.status == 503 and "not configured" in result.body["detail"]


def test_unparseable_bodies_are_left_to_the_route():
    assert call_middleware(b"{not json").status == 200
    assert call_middleware(json.dumps([1, 2]).encode()).status == 200


def test_invalid_mode_is_refused_at_start_up():
    with pytest.raises(ValueError):
        SignatureValidatorMiddleware(None, mode="sometimes")


def test_canonical_message_is_the_documented_json():
    for fields in (FIELDS, dict(work_order_id=5, assigned_to_id=None, substation_id=1, asset_id=None)):
        expected = json.dumps(
            {"ctx": "gridguard.work_order.assignment", "ver": 1, **fields},
            sort_keys=True, separators=(",", ":"),
        ).encode()
        assert canonical_message(fields) == expected


def test_verification_adds_less_than_2ms_per_request():
    def measure(count):
        raw = push_body(*[make_mutation(idempotency_key="key-%04d" % i) for i in range(count)])
        runs = 100
        best = float("inf")
        for _ in range(5):  # best of 5 rounds: robust against a busy machine
            start = time.perf_counter()
            for _ in range(runs):
                assert find_violations(RING, raw) == []
            best = min(best, (time.perf_counter() - start) * 1000 / runs)
        return best

    typical = measure(10)
    large = measure(50)
    print("average verification: 10 mutations %.3f ms, 50 mutations %.3f ms" % (typical, large))
    assert typical < 2


# ---------------------------------------------------------------------------
# 3. The fuzzer tool itself, on a small fake API
# ---------------------------------------------------------------------------
class FakeResponse:
    def __init__(self, status, data=None):
        self.status_code = status
        self.text = json.dumps(data)

    def json(self):
        return json.loads(self.text)


FAKE_USERS = {"adm": ("Admin", None), "t1": ("Engineer", 1), "t2": ("Engineer", 2)}
FAKE_ASSETS = {1: dict(id=1, asset_id="AST-S1-001", substation_id=1),
               2: dict(id=2, asset_id="AST-S2-001", substation_id=2),
               3: dict(id=3, asset_id="AST-S1-002", substation_id=1)}
FAKE_ORDERS = {1: dict(id=1, substation_id=1, status="Assigned"),
               2: dict(id=2, substation_id=2, status="Assigned")}


class FakeApi:
    def __init__(self, vulnerable):
        self.vulnerable = vulnerable

    def request(self, method, url, headers=None, json=None):
        token = (headers or {}).get("Authorization", "").replace("Bearer ", "")
        if token not in FAKE_USERS:
            return FakeResponse(401, {"detail": "no token"})
        role, sub = FAKE_USERS[token]
        path, _, query = url.partition("?")
        params = dict(p.split("=") for p in query.split("&") if p)
        match = re.fullmatch(r"/(assets|work-orders)(?:/([^/]+))?(/status)?", path)
        if not match:
            return FakeResponse(404, {"detail": "not found"})
        collection, object_id, _tail = match.groups()
        data = FAKE_ASSETS if collection == "assets" else FAKE_ORDERS
        if object_id is None:
            wanted = sub
            if "substation_id" in params and role != "Admin":
                if not self.vulnerable and int(params["substation_id"]) != sub:
                    return FakeResponse(403, {"detail": "tenant violation"})
                wanted = int(params["substation_id"]) if self.vulnerable else sub
            items = [x for x in data.values() if wanted is None or x["substation_id"] == wanted]
            return FakeResponse(200, {"items": items} if collection == "assets" else items)
        if not (object_id.isascii() and object_id.isdigit()) or len(object_id) > 12:
            return FakeResponse(422, {"detail": "bad id"})
        if int(object_id) not in data:
            return FakeResponse(404, {"detail": "not found"})
        item = data[int(object_id)]
        if role != "Admin" and item["substation_id"] != sub and not self.vulnerable:
            return FakeResponse(403, {"detail": "tenant violation"})
        return FakeResponse(200, item)


def fake_headers(token):
    return {"Authorization": "Bearer " + token}


def test_fuzzer_passes_a_secure_api_with_more_than_50_vectors():
    attackers = {"a1": fake_headers("t1"), "a2": fake_headers("t2")}
    report = idor_fuzzer.IdorFuzzer(FakeApi(False), attackers, fake_headers("adm"), include_writes=True).run()
    assert len(report.vectors) >= 100 and report.ok


def test_fuzzer_detects_a_vulnerable_api():
    report = idor_fuzzer.IdorFuzzer(FakeApi(True), {"a1": fake_headers("t1")}, fake_headers("adm"),
                                    include_writes=True).run()
    kinds = {v.kind for v in report.failed}
    assert not report.ok
    assert {"asset_get_foreign", "wo_get_foreign", "asset_put_foreign", "wo_status_foreign",
            "asset_query_tamper"} <= kinds


def test_fuzzer_without_an_admin_token_still_runs():
    report = idor_fuzzer.IdorFuzzer(FakeApi(False), {"a1": fake_headers("t1")}, None).run()
    assert report.ok and len(report.vectors) >= 30


def test_fuzzer_stops_on_an_invalid_token():
    with pytest.raises(idor_fuzzer.FuzzError):
        idor_fuzzer.IdorFuzzer(FakeApi(False), {"bad": fake_headers("zzz")}, fake_headers("adm")).run()


def test_fuzzer_refuses_remote_hosts_and_missing_tokens():
    assert idor_fuzzer.main(["--base-url", "http://example.com", "--attacker-token", "x"]) == 2
    assert idor_fuzzer.main(["--base-url", "http://localhost:8000"]) == 2


# ---------------------------------------------------------------------------
# 4. Real application: fuzzing and sync probes
# ---------------------------------------------------------------------------
@pytest.fixture(autouse=True)
def fake_redis(monkeypatch):
    import fakeredis
    from backend.src.helpers import login_protection, token_blacklist

    fake = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(login_protection, "redis_client", fake)
    monkeypatch.setattr(token_blacklist, "redis_client", fake)


@pytest.fixture()
def world():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)

    @event.listens_for(engine, "connect")
    def _spatial(dbapi_connection, connection_record):
        dbapi_connection.create_function("GeomFromEWKT", 1, lambda x: x)
        dbapi_connection.create_function("AsEWKB", 1, lambda x: x)
        dbapi_connection.create_function("ST_AsBinary", 1, lambda x: x)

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
    }
    db.add_all(roles.values())
    db.flush()

    def add_user(key, role, substation_id=None):
        user = User(email="%s@gridguard.io" % key, full_name=key, hashed_password="not-a-real-hash",
                    role_id=roles[role].id, substation_id=substation_id, is_active=True)
        db.add(user)
        db.flush()
        return NS(id=user.id, email=user.email, role=role)

    users = {"admin": add_user("admin", "Admin")}
    for sid in (1, 2):
        db.add(Substation(id=sid, name="Substation %d" % sid, code="SUB-%d" % sid, location="30.0, 31.0",
                          voltage_level_kv=132.0, status="OPERATIONAL", created_by_id=users["admin"].id))
    db.flush()
    users["eng1"] = add_user("eng1", "Engineer", 1)
    users["eng2"] = add_user("eng2", "Engineer", 2)
    users["tech_a"] = add_user("tech_a", "Technician", 1)
    users["tech_b"] = add_user("tech_b", "Technician", 2) 

    assets, orders = {}, {}
    for sid in (1, 2):
        asset = Asset(asset_id="AST-S%d-001" % sid, name="Asset of substation %d" % sid,
                      asset_type="Transformer", manufacturer="ABB", substation_id=sid)
        db.add(asset)
        db.flush()
        assets[sid] = asset
    for sid, tech in ((1, "tech_a"), (2, "tech_b")):
        order = WorkOrder(title="Order of substation %d" % sid, substation_id=sid, asset_id=assets[sid].id,
                          equipment_id=assets[sid].asset_id, status="Assigned", priority="Medium",
                          assigned_to_id=users[tech].id, created_by_id=users["admin"].id)
        db.add(order)
        db.flush()
        orders[sid] = order
    ids = dict(a1=assets[1].id, a2=assets[2].id, wo1=orders[1].id, wo2=orders[2].id,
               wo1_asset=assets[1].id)
    db.commit()
    yield NS(db=db, users=users, **ids)
    db.close()
    Base.metadata.drop_all(engine)
    engine.dispose()


def hdr(user):
    token = create_access_token(data={"sub": user.email, "user_id": user.id, "role": user.role})
    return {"Authorization": "Bearer " + token}


@pytest.fixture()
def real(world):
    def override_db():
        yield world.db

    real_app.dependency_overrides[get_db] = override_db
    yield TestClient(real_app)
    real_app.dependency_overrides.clear()


def test_fuzzer_finds_no_idor_for_engineers_of_two_substations(real, world):
    attackers = {"eng1": hdr(world.users["eng1"]), "eng2": hdr(world.users["eng2"])}
    report = idor_fuzzer.IdorFuzzer(real, attackers, hdr(world.users["admin"]), include_writes=True).run()
    assert len(report.vectors) >= 50
    assert not report.idor_failed, idor_fuzzer._summary(report)


def test_fuzzer_finds_no_idor_for_a_technician(real, world):
    attackers = {"tech_a": hdr(world.users["tech_a"]), "tech_b": hdr(world.users["tech_b"])}
    report = idor_fuzzer.IdorFuzzer(real, attackers, hdr(world.users["admin"]), include_writes=True).run()
    assert len(report.vectors) >= 50
    assert not report.idor_failed, idor_fuzzer._summary(report)


@pytest.mark.xfail(
    strict=True,
    reason="Finding F-A: an id larger than the database integer range raises an unhandled "
    "error (HTTP 500). Fix: Path(..., ge=1, le=2147483647) on the id parameters.",
)
def test_malformed_ids_never_cause_server_errors(real, world):
    report = idor_fuzzer.IdorFuzzer(real, {"eng1": hdr(world.users["eng1"])}, hdr(world.users["admin"])).run()
    assert not report.robustness_failed, idor_fuzzer._summary(report)


def sync_push(real, user, *mutations):
    body = {"device_id": "dev-probe-1", "mutations": list(mutations)}
    return real.post("/sync/push", json=body, headers=hdr(user))


def sync_mutation(key, operation, entity_id, payload):
    return {"idempotency_key": key, "entity_type": "work_order", "operation": operation,
            "entity_id": entity_id, "client_timestamp": "2026-12-12T10:00:00Z", "payload": payload}


def test_sync_pull_cannot_name_another_substation(real, world):
    r = real.post("/sync/pull", json={"device_id": "dev-probe-1", "substation_id": 2},
                  headers=hdr(world.users["eng1"]))
    assert r.status_code == 403


def test_sync_pull_returns_only_the_own_substation(real, world):
    r = real.post("/sync/pull", json={"device_id": "dev-probe-1"}, headers=hdr(world.users["eng1"]))
    assert r.status_code == 200
    assert world.wo2 not in [w["id"] for w in r.json()["work_orders"]]
    assert "AST-S2-001" not in r.text


def test_sync_push_cannot_change_a_work_order_of_another_substation(real, world):
    mutation = sync_mutation("probe-status-0001", "status_transition", str(world.wo2),
                             {"status": "In Progress"})
    sync_push(real, world.users["eng1"], mutation)
    world.db.expire_all()
    assert world.db.get(WorkOrder, world.wo2).status == "Assigned"


def test_sync_push_cannot_create_a_work_order_in_another_substation(real, world):
    mutation = sync_mutation("probe-create-0001", "create", None,
                             {"title": "Cross tenant probe", "substation_id": 2,
                              "assigned_to_id": world.users["eng2"].id})
    response = sync_push(real, world.users["eng1"], mutation)
    world.db.expire_all()
    assert response.json()["results"][0]["status"] == "REJECTED", response.text
    planted = world.db.query(WorkOrder).filter(WorkOrder.title == "Cross tenant probe").count()
    assert planted == 0, "a work order was created through /sync/push for a foreign substation"


# ---------------------------------------------------------------------------
# 5. The real sync route behind the signature middleware
# ---------------------------------------------------------------------------
@pytest.fixture()
def signed_sync(world):
    app = FastAPI()
    app.include_router(sync_router)
    events = []
    app.add_middleware(SignatureValidatorMiddleware, keyring=RING, on_event=events.append)

    def override_db():
        yield world.db

    app.dependency_overrides[get_db] = override_db
    order = world.db.get(WorkOrder, world.wo1)
    block = assignment_block(RING, order)
    mutation = sync_mutation("signed-status-0001", "status_transition", str(world.wo1),
                             {"status": "In Progress", "assignment": block})
    return NS(client=TestClient(app), events=events, mutation=mutation, block=block)


def test_signed_push_reaches_the_sync_route(signed_sync, world):
    body = {"device_id": "dev-probe-2", "mutations": [signed_sync.mutation]}
    r = signed_sync.client.post("/sync/push", json=body, headers=hdr(world.users["tech_a"]))
    assert r.status_code == 200 and signed_sync.events == []


def test_signed_gzip_push_reaches_the_sync_route(signed_sync, world):
    raw = gzip.compress(json.dumps({"device_id": "dev-probe-2", "mutations": [signed_sync.mutation]}).encode())
    headers = {**hdr(world.users["tech_a"]), "Content-Encoding": "gzip", "Content-Type": "application/json"}
    r = signed_sync.client.post("/sync/push", content=raw, headers=headers)
    assert r.status_code == 200 and signed_sync.events == []


def test_unsigned_push_is_refused_before_the_service_runs(signed_sync, world):
    mutation = {**signed_sync.mutation, "payload": {"status": "Completed"}}
    body = {"device_id": "dev-probe-2", "mutations": [mutation]}
    r = signed_sync.client.post("/sync/push", json=body, headers=hdr(world.users["tech_a"]))
    assert r.status_code == 403
    world.db.expire_all()
    assert world.db.get(WorkOrder, world.wo1).status == "Assigned"
    assert signed_sync.events[0]["action_type"] == "SIGNATURE_REJECTED"


def test_reassignment_in_the_payload_is_refused(signed_sync, world):
    payload = {**signed_sync.mutation["payload"], "assigned_to_id": world.users["tech_b"].id}
    mutation = {**signed_sync.mutation, "payload": payload}
    body = {"device_id": "dev-probe-2", "mutations": [mutation]}
    r = signed_sync.client.post("/sync/push", json=body, headers=hdr(world.users["tech_a"]))
    assert r.status_code == 403
    world.db.expire_all()
    assert world.db.get(WorkOrder, world.wo1).assigned_to_id == world.users["tech_a"].id
def test_sync_push_still_allows_create_in_own_substation(real, world):
    mutation = sync_mutation("probe-create-own-0001", "create", None,
                             {"title": "Own substation order", "substation_id": 1,
                              "assigned_to_id": world.users["eng1"].id})
    sync_push(real, world.users["eng1"], mutation)
    world.db.expire_all()
    created = world.db.query(WorkOrder).filter(WorkOrder.title == "Own substation order",
                                               WorkOrder.substation_id == 1).count()
    assert created == 1, "a user must still be able to create a work order in their own substation"
def test_sync_push_cannot_update_a_work_order_in_another_substation(real, world):
    target = world.db.query(WorkOrder).filter(WorkOrder.substation_id == 2).first()
    assert target is not None
    original_title = target.title
    original_status = target.status
    mutation = sync_mutation("probe-update-0001", "update", str(target.id),
                             {"status": "Completed", "description": "tampered by substation 1 user"})
    from datetime import datetime, timezone
    mutation["client_timestamp"] = datetime.now(timezone.utc).isoformat()
    response = sync_push(real, world.users["eng1"], mutation)
    world.db.expire_all()
    after = world.db.get(WorkOrder, target.id)
    assert response.json()["results"][0]["status"] == "REJECTED", response.text
    assert after.status == original_status, "a user of substation 1 changed a work order of substation 2 through /sync/push"
    assert after.description != "tampered by substation 1 user"
    assert after.title == original_title

 

def test_sync_push_admin_can_create_in_any_substation(real, world):
    mutation = sync_mutation("probe-create-admin-0001", "create", None,
                             {"title": "Admin cross substation order", "substation_id": 2,
                              "assigned_to_id": world.users["eng2"].id})
    sync_push(real, world.users["admin"], mutation)
    world.db.expire_all()
    created = world.db.query(WorkOrder).filter(WorkOrder.title == "Admin cross substation order",
                                               WorkOrder.substation_id == 2).count()
    assert created == 1, "an admin must still be able to create a work order in any substation"


def _work_log_mutation(key, work_order_id):
    from datetime import datetime, timezone
    mutation = sync_mutation(key, "create", None,
                             {"client_log_id": key, "work_order_id": work_order_id,
                              "labor_hours": 1.5, "repair_actions": "probe"})
    mutation["entity_type"] = "work_log"
    mutation["client_timestamp"] = datetime.now(timezone.utc).isoformat()
    return mutation


def test_sync_push_cannot_add_a_work_log_to_another_substation(real, world):
    response = sync_push(real, world.users["eng1"], _work_log_mutation("probe-log-0001", world.wo2))
    assert response.json()["results"][0]["status"] == "REJECTED", response.text
    world.db.expire_all()
    assert world.db.query(FieldWorkLog).filter(FieldWorkLog.client_log_id == "probe-log-0001").count() == 0


def test_sync_push_still_allows_a_work_log_in_own_substation(real, world):
    response = sync_push(real, world.users["eng1"], _work_log_mutation("probe-log-0002", world.wo1))
    assert response.json()["results"][0]["status"] == "APPLIED", response.text


def _asset_mutation(key, asset_ref):
    from datetime import datetime, timezone
    mutation = sync_mutation(key, "update", asset_ref, {"status": "Offline", "health_score": 1.0})
    mutation["entity_type"] = "asset"
    mutation["client_timestamp"] = datetime.now(timezone.utc).isoformat()
    return mutation


def test_sync_push_cannot_update_an_asset_of_another_substation(real, world):
    original = world.db.get(Asset, world.a2).status
    response = sync_push(real, world.users["eng1"], _asset_mutation("probe-asset-0001", str(world.a2)))
    assert response.json()["results"][0]["status"] == "REJECTED", response.text
    world.db.expire_all()
    assert world.db.get(Asset, world.a2).status == original


def test_sync_push_still_allows_an_asset_update_in_own_substation(real, world):
    response = sync_push(real, world.users["eng1"], _asset_mutation("probe-asset-0002", str(world.a1)))
    assert response.json()["results"][0]["status"] in ("APPLIED", "CONFLICT_CLIENT_WON"), response.text


def _make_alert(world, uid, substation_id, asset_pk):
    alert = Alert(alert_uid=uid, asset_id="AST-S%d-001" % substation_id, asset_pk=asset_pk,
                  substation_id=substation_id, rule_code="PROBE", metric_name="temp",
                  metric_value=99.0, threshold=80.0, title="probe", message="probe",
                  dedup_key=uid)
    world.db.add(alert)
    world.db.commit()
    return alert


def _alert_mutation(key, alert_uid):
    from datetime import datetime, timezone
    mutation = sync_mutation(key, "acknowledge", alert_uid, {})
    mutation["entity_type"] = "alert"
    mutation["client_timestamp"] = datetime.now(timezone.utc).isoformat()
    return mutation


def test_sync_push_cannot_acknowledge_an_alert_of_another_substation(real, world):
    _make_alert(world, "probe-alert-s2", 2, world.a2)
    response = sync_push(real, world.users["eng1"], _alert_mutation("probe-ack-0001", "probe-alert-s2"))
    assert response.json()["results"][0]["status"] == "REJECTED", response.text
    world.db.expire_all()
    assert world.db.query(Alert).filter(Alert.alert_uid == "probe-alert-s2").one().acknowledged is False


def test_sync_push_still_allows_acknowledging_an_alert_in_own_substation(real, world):
    _make_alert(world, "probe-alert-s1", 1, world.a1)
    response = sync_push(real, world.users["eng1"], _alert_mutation("probe-ack-0002", "probe-alert-s1"))
    assert response.json()["results"][0]["status"] == "APPLIED", response.text


def test_sync_push_user_without_substation_is_denied(real, world):
    from datetime import datetime, timezone
    technician_role = world.db.query(Role).filter(Role.name == "Technician").one()
    user = User(email="orphan@gridguard.io", full_name="orphan", hashed_password="x",
                role_id=technician_role.id, substation_id=None, is_active=True)
    world.db.add(user)
    world.db.commit()
    orphan = NS(id=user.id, email=user.email, role="Technician")
    mutation = sync_mutation("probe-nosub-0001", "update", str(world.wo2), {"status": "Completed"})
    mutation["client_timestamp"] = datetime.now(timezone.utc).isoformat()
    response = sync_push(real, orphan, mutation)
    assert response.status_code == 403, response.text
    world.db.expire_all()
    assert world.db.get(WorkOrder, world.wo2).status == "Assigned"
