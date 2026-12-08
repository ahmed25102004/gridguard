"""Immutability tests for the audit log.

Run from the project root:
    python -m pytest tests/security/test_audit_immutability.py -v
"""
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import Body, FastAPI, HTTPException
from fastapi.testclient import TestClient
from jose import jwt
from sqlalchemy import String, create_engine, delete, func, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    Session,
    mapped_column,
    sessionmaker,
)
from sqlalchemy.pool import StaticPool

from backend.src.database import Base, get_db
from backend.src.helpers.auth import (
    ALGORITHM,
    get_current_user,
    create_access_token,
)
from backend.src.middleware.audit_logger import AuditMiddleware, AuditWriter
from backend.src.models import AuditLog as ExportedAuditLog
from backend.src.models.audit_log import (
    GENESIS_HASH,
    AuditLog,
    _PG_FUNCTION,
    _PG_ROW_TRIGGER,
    _PG_TRUNCATE_TRIGGER,
)
from backend.src.routes.audit import router as audit_router
from backend.src.services.audit_service import (
    HASHED_FIELDS,
    append_entry,
    compute_entry_hash,
    verify_chain,
)

ACTIONS = ("CREATE", "UPDATE", "DELETE")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def make_engine():
    return create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )


@pytest.fixture()
def engine():
    eng = make_engine()
    AuditLog.__table__.create(eng)
    yield eng
    eng.dispose()


def add_entries(engine, count=5):
    """Users alternate 1, 2, 1, 2...; actions cycle CREATE, UPDATE, DELETE."""
    with Session(engine) as s:
        for i in range(count):
            append_entry(
                s,
                user_id=1 + i % 2,
                user_email="user@gridguard.io",
                ip_address="10.0.0.1",
                method="POST",
                path="/assets/%d" % i,
                action_type=ACTIONS[i % 3],
                resource_type="assets",
                resource_id=str(i),
                status_code=201,
                after_data={"n": i},
            )


def run_sql(engine, sql, **params):
    with engine.begin() as conn:
        conn.execute(text(sql), params)


def count_rows(engine):
    with Session(engine) as s:
        return s.scalar(select(func.count(AuditLog.id)))


def read_all(engine):
    with Session(engine) as s:
        return list(s.scalars(select(AuditLog).order_by(AuditLog.id)))


def chain_report(engine):
    with Session(engine) as s:
        return verify_chain(s)


def as_utc(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def sample_entry(i):
    return dict(
        created_at=datetime.now(timezone.utc),
        user_id=1,
        user_email="u@gridguard.io",
        ip_address="10.0.0.1",
        method="POST",
        path="/assets/%d" % i,
        action_type="CREATE",
        resource_type="assets",
        resource_id=str(i),
        status_code=201,
        before_data=None,
        after_data={"n": i},
    )


# ---------------------------------------------------------------------------
# 1. Write-once-read-many at database level
# ---------------------------------------------------------------------------
def test_audit_model_is_registered_with_the_project():
    assert ExportedAuditLog is AuditLog
    assert "audit_logs" in Base.metadata.tables


def test_insert_is_allowed(engine):
    add_entries(engine, 1)
    assert count_rows(engine) == 1


def test_orm_update_is_blocked(engine):
    add_entries(engine, 2)
    with Session(engine) as s:
        row = s.get(AuditLog, 1)
        row.path = "/changed"
        with pytest.raises(DBAPIError, match="append-only"):
            s.commit()
    assert read_all(engine)[0].path == "/assets/0"


def test_orm_delete_is_blocked(engine):
    add_entries(engine, 2)
    with Session(engine) as s:
        s.delete(s.get(AuditLog, 1))
        with pytest.raises(DBAPIError, match="append-only"):
            s.commit()
    assert count_rows(engine) == 2


def test_raw_sql_update_is_blocked(engine):
    add_entries(engine, 2)
    with pytest.raises(DBAPIError, match="append-only"):
        run_sql(engine, "UPDATE audit_logs SET path = :p", p="/x")


def test_raw_sql_delete_is_blocked(engine):
    add_entries(engine, 2)
    with pytest.raises(DBAPIError, match="append-only"):
        run_sql(engine, "DELETE FROM audit_logs")


def test_bulk_orm_update_and_delete_are_blocked(engine):
    add_entries(engine, 2)
    with Session(engine) as s:
        with pytest.raises(DBAPIError, match="append-only"):
            s.execute(update(AuditLog).values(path="/x"))
    with Session(engine) as s:
        with pytest.raises(DBAPIError, match="append-only"):
            s.execute(delete(AuditLog))


def test_rows_and_chain_survive_every_attempt(engine):
    add_entries(engine, 4)
    attempts = [
        lambda: run_sql(engine, "UPDATE audit_logs SET status_code = 500"),
        lambda: run_sql(engine, "DELETE FROM audit_logs WHERE id = 1"),
        lambda: run_sql(engine, "DELETE FROM audit_logs"),
    ]
    for attempt in attempts:
        with pytest.raises(DBAPIError, match="append-only"):
            attempt()
    assert count_rows(engine) == 4
    assert chain_report(engine).valid


def test_postgresql_ddl_blocks_update_delete_and_truncate():
    # The PostgreSQL triggers cannot run on SQLite, so check their definition.
    assert "RAISE EXCEPTION" in _PG_FUNCTION.statement
    assert "BEFORE UPDATE OR DELETE" in _PG_ROW_TRIGGER.statement
    assert "BEFORE TRUNCATE" in _PG_TRUNCATE_TRIGGER.statement


# ---------------------------------------------------------------------------
# 2. Cryptographic hash chain
# ---------------------------------------------------------------------------
def test_empty_log_is_valid(engine):
    report = chain_report(engine)
    assert report.valid and report.checked == 0


def test_each_entry_stores_the_hash_of_the_previous_one(engine):
    add_entries(engine, 5)
    rows = read_all(engine)
    assert rows[0].prev_hash == GENESIS_HASH
    for previous, current in zip(rows, rows[1:]):
        assert current.prev_hash == previous.entry_hash
    report = chain_report(engine)
    assert report.valid and report.checked == 5


def test_detects_modified_entry(engine):
    add_entries(engine, 5)
    run_sql(engine, "DROP TRIGGER audit_logs_no_update")  # what a DBA could do
    run_sql(engine, "UPDATE audit_logs SET path = :p WHERE id = 3", p="/hacked")
    report = chain_report(engine)
    assert report.valid is False
    assert report.first_broken_id == 3
    assert report.checked == 2
    assert "modified" in report.reason


def test_detects_deleted_entry(engine):
    add_entries(engine, 5)
    run_sql(engine, "DROP TRIGGER audit_logs_no_delete")
    run_sql(engine, "DELETE FROM audit_logs WHERE id = 3")
    report = chain_report(engine)
    assert report.valid is False
    assert report.first_broken_id == 4
    assert report.checked == 2
    assert "prev_hash" in report.reason


def test_detects_forged_entry_appended_to_the_log(engine):
    add_entries(engine, 3)
    with Session(engine) as s:
        s.add(
            AuditLog(
                user_id=1,
                ip_address="1.1.1.1",
                method="POST",
                path="/forged",
                action_type="CREATE",
                status_code=200,
                prev_hash="f" * 64,
                entry_hash="e" * 64,
            )
        )
        s.commit()  # INSERT is allowed, so the chain itself must catch it
    report = chain_report(engine)
    assert report.valid is False
    assert report.first_broken_id == 4


def test_detects_entry_rewritten_with_a_recomputed_hash(engine):
    add_entries(engine, 4)
    with Session(engine) as s:
        row = s.get(AuditLog, 2)
        fields = {name: getattr(row, name) for name in HASHED_FIELDS}
        prev_hash = row.prev_hash
    fields["path"] = "/forged"
    forged_hash = compute_entry_hash(fields, prev_hash)
    run_sql(engine, "DROP TRIGGER audit_logs_no_update")
    run_sql(
        engine,
        "UPDATE audit_logs SET path = :p, entry_hash = :h WHERE id = 2",
        p="/forged",
        h=forged_hash,
    )
    report = chain_report(engine)
    # Entry 2 now looks valid by itself, but entry 3 still points at the old hash.
    assert report.valid is False
    assert report.first_broken_id == 3


def test_hash_changes_with_content_and_with_previous_hash():
    fields = sample_entry(1)
    base = compute_entry_hash(fields, GENESIS_HASH)
    assert compute_entry_hash(dict(fields), GENESIS_HASH) == base
    assert compute_entry_hash({**fields, "path": "/other"}, GENESIS_HASH) != base
    assert compute_entry_hash(fields, "a" * 64) != base


def test_hash_is_the_same_for_naive_and_aware_timestamps():
    aware = sample_entry(1)
    naive = {**aware, "created_at": aware["created_at"].replace(tzinfo=None)}
    assert compute_entry_hash(aware, GENESIS_HASH) == compute_entry_hash(
        naive, GENESIS_HASH
    )


def test_append_entry_keeps_the_given_request_time(engine):
    moment = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    with Session(engine) as s:
        append_entry(
            s,
            ip_address="1.1.1.1",
            method="POST",
            path="/x",
            action_type="CREATE",
            status_code=201,
            created_at=moment,
        )
    assert as_utc(read_all(engine)[0].created_at) == moment


# ---------------------------------------------------------------------------
# 3. Audit middleware (user, IP, timestamp, before/after diff)
# ---------------------------------------------------------------------------
class DemoBase(DeclarativeBase):
    pass


class DemoItem(DemoBase):
    __tablename__ = "demo_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(50))
    status: Mapped[str] = mapped_column(String(20))
    api_token: Mapped[str] = mapped_column(String(50), nullable=True)


@pytest.fixture()
def env():
    app_engine = make_engine()
    audit_engine = make_engine()
    DemoBase.metadata.create_all(app_engine)
    AuditLog.__table__.create(audit_engine)
    writer = AuditWriter(sessionmaker(bind=audit_engine))

    app = FastAPI()
    app.add_middleware(AuditMiddleware, sink=writer.submit)

    @app.post("/items", status_code=201)
    def create(body: dict = Body(...)):
        with Session(app_engine) as db:
            item = DemoItem(
                name=body["name"],
                status=body.get("status", "Active"),
                api_token=body.get("api_token"),
            )
            db.add(item)
            db.commit()
            return {"id": item.id}

    @app.put("/items/{item_id}")
    def update_item(item_id: int, body: dict = Body(...)):
        with Session(app_engine) as db:
            item = db.get(DemoItem, item_id)
            if item is None:
                raise HTTPException(404, "not found")
            for key, value in body.items():
                setattr(item, key, value)
            db.commit()
            return {"ok": True}

    @app.delete("/items/{item_id}")
    def delete_item(item_id: int):
        with Session(app_engine) as db:
            item = db.get(DemoItem, item_id)
            if item is None:
                raise HTTPException(404, "not found")
            db.delete(item)
            db.commit()
            return {"ok": True}

    @app.get("/items")
    def list_items():
        with Session(app_engine) as db:
            return [i.name for i in db.scalars(select(DemoItem)).all()]

    token = create_access_token(
        {"sub": "tech@gridguard.io", "user_id": 7, "role": "Technician"}
    )
    ns = SimpleNamespace(
        client=TestClient(app),
        headers={"Authorization": "Bearer " + token},
        writer=writer,
        engine=audit_engine,
    )
    yield ns
    writer.stop()


def logged(env):
    assert env.writer.flush(timeout=10)
    return read_all(env.engine)


def test_post_is_logged_with_user_ip_time_and_diff(env):
    r = env.client.post(
        "/items", json={"name": "T1", "status": "Active"}, headers=env.headers
    )
    assert r.status_code == 201
    rows = logged(env)
    assert len(rows) == 1
    row = rows[0]
    assert row.user_id == 7
    assert row.user_email == "tech@gridguard.io"
    assert row.ip_address and row.ip_address != "unknown"
    assert row.method == "POST"
    assert row.path == "/items"
    assert row.action_type == "CREATE"
    assert row.status_code == 201
    assert row.before_data is None
    assert row.after_data["demo_items#1"]["name"] == "T1"
    age = datetime.now(timezone.utc) - as_utc(row.created_at)
    assert abs(age.total_seconds()) < 60


def test_put_records_only_the_changed_fields_before_and_after(env):
    env.client.post("/items", json={"name": "T1"}, headers=env.headers)
    r = env.client.put(
        "/items/1", json={"status": "Maintenance"}, headers=env.headers
    )
    assert r.status_code == 200
    row = logged(env)[-1]
    assert row.action_type == "UPDATE"
    assert row.before_data == {"demo_items#1": {"status": "Active"}}
    assert row.after_data == {"demo_items#1": {"status": "Maintenance"}}


def test_delete_records_the_state_before_deletion(env):
    env.client.post("/items", json={"name": "T1"}, headers=env.headers)
    r = env.client.delete("/items/1", headers=env.headers)
    assert r.status_code == 200
    row = logged(env)[-1]
    assert row.action_type == "DELETE"
    assert row.before_data["demo_items#1"]["name"] == "T1"
    assert row.after_data is None


def test_get_requests_are_not_audited(env):
    env.client.get("/items", headers=env.headers)
    assert logged(env) == []


def test_anonymous_request_is_logged_without_a_user(env):
    env.client.post("/items", json={"name": "anon"})
    row = logged(env)[0]
    assert row.user_id is None and row.user_email is None


def test_failed_request_is_logged_too(env):
    r = env.client.delete("/items/999", headers=env.headers)
    assert r.status_code == 404
    row = logged(env)[0]
    assert row.status_code == 404
    assert row.action_type == "DELETE"
    assert row.resource_type == "items" and row.resource_id == "999"
    assert row.before_data is None and row.after_data is None


def test_sensitive_values_are_redacted(env):
    env.client.post(
        "/items", json={"name": "T1", "api_token": "abc"}, headers=env.headers
    )
    row = logged(env)[0]
    assert row.after_data["demo_items#1"]["api_token"] == "[REDACTED]"
    assert "abc" not in str(row.after_data)


def test_token_signed_with_another_secret_is_not_trusted(env):
    forged = jwt.encode(
        {"sub": "evil@x.io", "user_id": 99}, "another-secret-" * 3, algorithm=ALGORITHM
    )
    env.client.post(
        "/items", json={"name": "T1"}, headers={"Authorization": "Bearer " + forged}
    )
    row = logged(env)[0]
    assert row.user_id is None and row.user_email is None


def test_expired_but_genuine_token_still_identifies_the_user(env):
    expired = create_access_token(
        {"sub": "tech@gridguard.io", "user_id": 7, "role": "Technician"},
        expires_delta=timedelta(seconds=-60),
    )
    env.client.post(
        "/items", json={"name": "T1"}, headers={"Authorization": "Bearer " + expired}
    )
    assert logged(env)[0].user_id == 7


# ---------------------------------------------------------------------------
# 4. Asynchronous writes (latency budget: 5 ms per request)
# ---------------------------------------------------------------------------
def test_middleware_overhead_is_under_5ms():
    token = create_access_token(
        {"sub": "tech@gridguard.io", "user_id": 7, "role": "Technician"}
    )
    middleware = AuditMiddleware(app=None, sink=lambda entry: None)
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/assets/1",
        "headers": [(b"authorization", ("Bearer " + token).encode())],
        "client": ("10.0.0.5", 5000),
    }
    runs = 200
    start = time.perf_counter()
    for _ in range(runs):
        middleware._emit(scope, "CREATE", 201, [])
    avg_ms = (time.perf_counter() - start) * 1000 / runs
    print("average audit overhead: %.3f ms" % avg_ms)
    assert avg_ms < 5


def test_submit_does_not_wait_for_the_database(engine):
    def slow_factory():
        time.sleep(0.05)  # every write takes 50 ms
        return Session(engine)

    writer = AuditWriter(slow_factory)
    n = 20
    start = time.perf_counter()
    for i in range(n):
        writer.submit(sample_entry(i))
    per_call_ms = (time.perf_counter() - start) * 1000 / n
    assert per_call_ms < 5

    assert writer.flush(timeout=20)
    writer.stop()
    rows = read_all(engine)
    assert [r.path for r in rows] == ["/assets/%d" % i for i in range(n)]
    assert chain_report(engine).valid


def test_full_queue_drops_entries_without_blocking(engine):
    def slow_factory():
        time.sleep(0.3)
        return Session(engine)

    writer = AuditWriter(slow_factory, maxsize=1)
    start = time.perf_counter()
    for i in range(6):
        writer.submit(sample_entry(i))
    assert time.perf_counter() - start < 0.2
    assert writer.dropped >= 1
    writer.stop(timeout=10)


def test_writer_survives_a_failed_write(engine):
    calls = {"n": 0}

    def flaky_factory():
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("database unavailable")
        return Session(engine)

    writer = AuditWriter(flaky_factory)
    writer.submit(sample_entry(0))
    writer.submit(sample_entry(1))
    assert writer.flush(timeout=10)
    writer.stop()
    assert writer.failed == 1
    assert count_rows(engine) == 1


# ---------------------------------------------------------------------------
# 5. Admin-only audit API: read-only, with filters
# ---------------------------------------------------------------------------
@pytest.fixture()
def api(engine):
    add_entries(engine, 6)
    role = {"name": "Admin"}

    def get_test_db():
        with Session(engine) as db:
            yield db

    app = FastAPI()
    app.include_router(audit_router)
    app.dependency_overrides[get_db] = get_test_db
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        role=SimpleNamespace(name=role["name"])
    )
    return SimpleNamespace(client=TestClient(app), role=role, engine=engine)


ALL_URLS = ("/audit/logs", "/audit/logs/1", "/audit/verify")


def test_list_is_newest_first_and_paginated(api):
    r = api.client.get("/audit/logs")
    assert r.status_code == 200
    assert r.json()["total"] == 6
    assert [i["id"] for i in r.json()["items"]] == [6, 5, 4, 3, 2, 1]
    page = api.client.get("/audit/logs", params={"limit": 2, "page": 2}).json()
    assert [i["id"] for i in page["items"]] == [4, 3]


def test_filters_by_user_action_resource_and_dates(api):
    def total(**params):
        return api.client.get("/audit/logs", params=params).json()["total"]

    assert total(user_id=1) == 3
    assert total(action_type="DELETE") == 2
    assert total(user_id=1, action_type="DELETE") == 1
    assert total(resource_type="assets") == 6
    assert total(resource_type="nothing") == 0
    assert total(date_from="2999-01-01T00:00:00") == 0
    assert total(date_to="2000-01-01T00:00:00") == 0
    assert total(date_from="2000-01-01", date_to="2999-01-01") == 6


def test_invalid_filters_are_rejected(api):
    get = api.client.get
    assert get("/audit/logs", params={"action_type": "HACK"}).status_code == 422
    assert get("/audit/logs", params={"limit": 500}).status_code == 422
    assert get("/audit/logs", params={"page": 0}).status_code == 422
    reversed_dates = {"date_from": "2030-01-01", "date_to": "2020-01-01"}
    assert get("/audit/logs", params=reversed_dates).status_code == 400


def test_get_single_entry(api):
    assert api.client.get("/audit/logs/2").json()["action_type"] == "UPDATE"
    assert api.client.get("/audit/logs/999").status_code == 404


def test_verify_endpoint_reports_a_clean_chain_then_tampering(api):
    clean = api.client.get("/audit/verify").json()
    assert clean["valid"] is True and clean["checked"] == 6

    run_sql(api.engine, "DROP TRIGGER audit_logs_no_update")
    run_sql(api.engine, "UPDATE audit_logs SET path = :p WHERE id = 2", p="/hacked")
    broken = api.client.get("/audit/verify").json()
    assert broken["valid"] is False
    assert broken["first_broken_id"] == 2


@pytest.mark.parametrize("role_name", ["Technician", "Engineer", "Operator"])
def test_non_admin_roles_are_forbidden(api, role_name):
    api.role["name"] = role_name
    for url in ALL_URLS:
        assert api.client.get(url).status_code == 403

def test_router_has_no_route_that_can_write():
    for route in audit_router.routes:
        assert set(route.methods) <= {"GET", "HEAD"}, route.path


@pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
def test_write_methods_are_rejected_on_every_audit_url(api, method):
    for url in ALL_URLS:
        response = getattr(api.client, method)(url)
        assert response.status_code == 405, (method, url)


def test_entries_are_unchanged_after_all_api_attempts(api):
    before = [(r.id, r.entry_hash) for r in read_all(api.engine)]
    for method in ("post", "put", "patch", "delete"):
        for url in ALL_URLS:
            getattr(api.client, method)(url)
    assert [(r.id, r.entry_hash) for r in read_all(api.engine)] == before
    assert chain_report(api.engine).valid