from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import gzip
import json
from pathlib import Path

import fakeredis
import geoalchemy2.admin.dialects.sqlite as sqlite_admin
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker

# Disable SpatiaLite DDL triggers in SQLite testing
sqlite_admin.after_create = lambda *args, **kwargs: None
sqlite_admin.before_drop = lambda *args, **kwargs: None

from backend.src.database import Base, get_db
from backend.src.helpers.auth import DUMMY_PASSWORD_HASH, create_access_token
from backend.src.main import app
from backend.src.models import (
    Alert,
    Asset,
    FieldWorkLog,
    Location,
    Role,
    Substation,
    SyncLog,
    User,
    WorkOrder,
)
from backend.src.services import alert_engine as alert_engine_mod


@pytest.fixture(autouse=True)
def isolated_redis(monkeypatch):
    fake_redis = fakeredis.FakeRedis(decode_responses=True)
    from backend.src.helpers import login_protection, token_blacklist

    monkeypatch.setattr(login_protection, "redis_client", fake_redis)
    monkeypatch.setattr(token_blacklist, "redis_client", fake_redis)
    monkeypatch.setattr(alert_engine_mod, "redis_client", fake_redis)
    monkeypatch.setenv("DISABLE_WS_REDIS_PUBSUB", "true")
    yield fake_redis


@pytest.fixture()
def sync_test_env(tmp_path: Path):
    """
    File-backed WAL SQLite environment supporting true multi-threaded concurrent
    offline sync burst simulations across independent SQLAlchemy sessions.
    """
    db_file = tmp_path / "sync_engine_test.db"
    engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )

    @event.listens_for(engine, "connect")
    def _configure_sqlite(dbapi_conn, _record):
        dbapi_conn.create_function("GeomFromEWKT", 1, lambda x: x)
        dbapi_conn.create_function("AsEWKB", 1, lambda x: x)
        dbapi_conn.create_function("ST_AsBinary", 1, lambda x: x)
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL;")
        cur.execute("PRAGMA busy_timeout=15000;")
        cur.close()

    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    def _override_get_db():
        s = SessionLocal()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _override_get_db

    base_time = datetime(2026, 12, 17, 12, 0, 0, tzinfo=timezone.utc)
    with SessionLocal() as db:
        r_admin = Role(name="Admin", description="Admin")
        r_eng = Role(name="Engineer", description="Engineer")
        r_tech = Role(name="Technician", description="Technician")
        db.add_all([r_admin, r_eng, r_tech])
        db.flush()

        sub1 = Substation(
            id=1,
            name="Cairo North Primary",
            code="SUB-CAI-01",
            location="30.0444, 31.2357",
            voltage_level_kv=220.0,
            status="OPERATIONAL",
        )
        db.add(sub1)
        db.flush()

        eng = User(
            email="eng.sync@gridguard.io",
            full_name="Karim Engineer",
            hashed_password=DUMMY_PASSWORD_HASH,
            role_id=r_eng.id,
            substation_id=1,
            is_active=True,
        )
        tech = User(
            email="tech.sync@gridguard.io",
            full_name="Omar Technician",
            hashed_password=DUMMY_PASSWORD_HASH,
            role_id=r_tech.id,
            substation_id=1,
            is_active=True,
        )
        db.add_all([eng, tech])
        db.flush()

        loc = Location(name="T1 Bay", latitude=30.0478, longitude=31.2385)
        db.add(loc)
        db.flush()

        asset = Asset(
            asset_id="AST-TRF-001",
            name="ABB 220kV Power Transformer",
            asset_type="Transformer",
            manufacturer="ABB",
            status="Active",
            health_score=92.0,
            substation_id=1,
            location_id=loc.id,
            created_at=base_time,
            updated_at=base_time,
        )
        db.add(asset)
        db.flush()

        wo = WorkOrder(
            work_order_number="WO-SYNC-100",
            title="Inspect Transformer Oil Breather",
            description="Routine breather silica inspection",
            substation_id=1,
            equipment_id="AST-TRF-001",
            asset_id=asset.id,
            status="Assigned",
            priority="High",
            assigned_to_id=tech.id,
            created_by_id=eng.id,
            created_at=base_time,
            updated_at=base_time,
        )
        alert = Alert(
            alert_uid="al-sync-001",
            asset_id="AST-TRF-001",
            asset_pk=asset.id,
            substation_id=1,
            rule_code="TRANSFORMER_OIL_TEMP_HIGH",
            severity="CRITICAL",
            status="ACTIVE",
            metric_name="temperature_c",
            metric_value=89.5,
            threshold=85.0,
            unit="C",
            title="Transformer Oil Overheating",
            message="Oil temperature exceeded 85C",
            dedup_key="AST-TRF-001:TRANSFORMER_OIL_TEMP_HIGH",
            cooldown_seconds=300,
            triggered_at=base_time,
            updated_at=base_time,
        )
        db.add_all([wo, alert])
        db.commit()

        eng_token = create_access_token(
            {"sub": eng.email, "user_id": eng.id, "role": "Engineer"}
        )
        tech_token = create_access_token(
            {"sub": tech.email, "user_id": tech.id, "role": "Technician"}
        )
        wo_id = wo.id

    with TestClient(app) as client:
        yield {
            "client": client,
            "SessionLocal": SessionLocal,
            "eng_headers": {"Authorization": f"Bearer {eng_token}"},
            "tech_headers": {"Authorization": f"Bearer {tech_token}"},
            "wo_id": wo_id,
            "base_time": base_time,
        }

    app.dependency_overrides.clear()
    engine.dispose()


def test_delta_pull_bootstrap_incremental_watermark_and_pagination(sync_test_env):
    client: TestClient = sync_test_env["client"]
    headers = sync_test_env["tech_headers"]

    # 1. Initial bootstrap pull (last_sync_timestamp = null)
    r1 = client.post(
        "/api/v1/sync/pull",
        headers=headers,
        json={"device_id": "ANDROID-TAB-01", "limit": 2, "cursor": 0},
    )
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["records_pulled"] == 2
    assert d1["has_more"] is True
    assert d1["next_cursor"] == 2

    # 2. Pull remaining page via cursor
    r2 = client.post(
        "/api/v1/sync/pull",
        headers=headers,
        json={"device_id": "ANDROID-TAB-01", "limit": 10, "cursor": d1["next_cursor"]},
    )
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["has_more"] is False
    watermark = d2["server_timestamp"]

    # 3. Incremental delta pull right after watermark returns 0 changes
    r3 = client.post(
        "/api/v1/sync/pull",
        headers=headers,
        json={"device_id": "ANDROID-TAB-01", "last_sync_timestamp": watermark},
    )
    assert r3.status_code == 200
    assert r3.json()["records_pulled"] == 0


def test_strict_idempotency_prevents_duplicate_work_orders_and_logs(sync_test_env):
    client: TestClient = sync_test_env["client"]
    headers = sync_test_env["tech_headers"]
    SessionLocal = sync_test_env["SessionLocal"]
    wo_id = sync_test_env["wo_id"]
    now_iso = datetime.now(timezone.utc).isoformat()

    push_payload = {
        "device_id": "ANDROID-TAB-02",
        "mutations": [
            {
                "idempotency_key": "idem-wo-create-001",
                "entity_type": "work_order",
                "operation": "create",
                "client_timestamp": now_iso,
                "payload": {
                    "work_order_number": "WO-OFFLINE-777",
                    "title": "Emergency Bushing Oil Leak Check",
                    "equipment_id": "AST-TRF-001",
                    "priority": "Emergency",
                    "status": "In Progress",
                },
            },
            {
                "idempotency_key": "idem-wl-create-001",
                "entity_type": "work_log",
                "operation": "create",
                "entity_id": str(wo_id),
                "client_timestamp": now_iso,
                "payload": {
                    "client_log_id": "WL-OFFLINE-900",
                    "work_order_id": wo_id,
                    "labor_hours": 2.5,
                    "repair_actions": "Replaced silica gel cartridge and sealed gasket.",
                    "replaced_components": "Silica Gel 1.5kg",
                },
            },
            {
                "idempotency_key": "idem-alert-ack-001",
                "entity_type": "alert",
                "operation": "acknowledge",
                "entity_id": "al-sync-001",
                "client_timestamp": now_iso,
                "payload": {"alert_uid": "al-sync-001"},
            },
        ],
    }

    # First push applies all 3 mutations
    first = client.post("/api/v1/sync/push", headers=headers, json=push_payload)
    assert first.status_code == 200
    f_data = first.json()
    assert f_data["records_pushed"] == 3
    assert f_data["duplicates_ignored"] == 0

    # Second & third identical retries (simulating flaky mobile timeout retry) MUST be idempotent
    for _ in range(2):
        retry = client.post("/api/v1/sync/push", headers=headers, json=push_payload)
        assert retry.status_code == 200
        r_data = retry.json()
        assert r_data["records_pushed"] == 0
        assert r_data["duplicates_ignored"] == 3
        assert all(item["duplicate"] is True for item in r_data["results"])

    with SessionLocal() as db:
        wo_count = db.execute(
            select(func.count(WorkOrder.id)).where(
                WorkOrder.work_order_number == "WO-OFFLINE-777"
            )
        ).scalar_one()
        wl_count = db.execute(
            select(func.count(FieldWorkLog.id)).where(
                FieldWorkLog.client_log_id == "WL-OFFLINE-900"
            )
        ).scalar_one()
        al = db.execute(
            select(Alert).where(Alert.alert_uid == "al-sync-001")
        ).scalar_one()
        assert wo_count == 1
        assert wl_count == 1
        assert al.acknowledged is True


def test_lww_and_server_timestamp_wins_conflict_resolution_and_synclog(sync_test_env):
    client: TestClient = sync_test_env["client"]
    headers = sync_test_env["eng_headers"]
    SessionLocal = sync_test_env["SessionLocal"]
    wo_id = sync_test_env["wo_id"]

    # Simulate server modification at T_server = now - 60s, while mobile last synced at T_base = now - 300s
    t_now = datetime.now(timezone.utc)
    t_base = t_now - timedelta(seconds=300)
    t_server = t_now - timedelta(seconds=60)

    with SessionLocal() as db:
        wo = db.get(WorkOrder, wo_id)
        wo.status = "In Progress"
        wo.resolution_notes = "Server engineer note"
        wo.updated_at = t_server
        db.commit()

    # Case 1: LWW where client edit is OLDER than server (now - 120s < T_server) -> SERVER WINS
    r_older = client.post(
        "/api/v1/sync/push",
        headers=headers,
        json={
            "device_id": "ANDROID-LWW-01",
            "conflict_strategy": "LWW",
            "mutations": [
                {
                    "idempotency_key": "lww-older-1",
                    "entity_type": "work_order",
                    "operation": "update",
                    "entity_id": str(wo_id),
                    "base_updated_at": t_base.isoformat(),
                    "client_timestamp": (t_now - timedelta(seconds=120)).isoformat(),
                    "payload": {"resolution_notes": "Stale mobile offline note"},
                }
            ],
        },
    )
    assert r_older.status_code == 200
    d_older = r_older.json()
    assert d_older["conflicts"] == 1
    assert d_older["results"][0]["status"] == "CONFLICT_SERVER_WON"
    assert d_older["conflict_records"][0]["winner"] == "SERVER"

    # Case 2: LWW where client edit is NEWER than server (now - 10s > T_server) -> CLIENT WINS
    r_newer = client.post(
        "/api/v1/sync/push",
        headers=headers,
        json={
            "device_id": "ANDROID-LWW-01",
            "conflict_strategy": "LWW",
            "mutations": [
                {
                    "idempotency_key": "lww-newer-2",
                    "entity_type": "work_order",
                    "operation": "update",
                    "entity_id": str(wo_id),
                    "base_updated_at": t_base.isoformat(),
                    "client_timestamp": (t_now - timedelta(seconds=10)).isoformat(),
                    "payload": {
                        "status": "Completed",
                        "resolution_notes": "Fresh field completion note",
                    },
                }
            ],
        },
    )
    assert r_newer.status_code == 200
    d_newer = r_newer.json()
    assert d_newer["conflicts"] == 1
    assert d_newer["results"][0]["status"] == "CONFLICT_CLIENT_WON"
    assert d_newer["conflict_records"][0]["winner"] == "CLIENT"

    # Case 3: SERVER_TIMESTAMP_WINS overrides even a newer client timestamp, and HYBRID protects Verified state
    with SessionLocal() as db:
        wo = db.get(WorkOrder, wo_id)
        assert wo.status == "Completed"
        assert wo.resolution_notes == "Fresh field completion note"
        wo.status = "Verified"
        wo.updated_at = t_now - timedelta(seconds=5)
        db.commit()

    r_protected = client.post(
        "/api/v1/sync/push",
        headers=headers,
        json={
            "device_id": "ANDROID-HYBRID-01",
            "conflict_strategy": "HYBRID",
            "mutations": [
                {
                    "idempotency_key": "hybrid-protected-3",
                    "entity_type": "work_order",
                    "operation": "status_transition",
                    "entity_id": str(wo_id),
                    "base_updated_at": t_base.isoformat(),
                    "client_timestamp": t_now.isoformat(),
                    "payload": {"status": "In Progress"},
                }
            ],
        },
    )
    assert r_protected.status_code == 200
    d_prot = r_protected.json()
    assert d_prot["conflicts"] == 1
    assert d_prot["results"][0]["status"] == "CONFLICT_SERVER_WON"
    assert d_prot["conflict_records"][0]["strategy_applied"] == "SERVER_TIMESTAMP_WINS"

    # Verify SyncLog audit entries via GET /api/v1/sync/logs
    logs_resp = client.get("/api/v1/sync/logs", headers=headers)
    assert logs_resp.status_code == 200
    logs = logs_resp.json()
    assert len(logs) >= 3
    assert any(l["conflicts"] == 1 and len(l["conflict_details"]) == 1 for l in logs)


def test_bidirectional_gzip_request_and_response_compression(sync_test_env):
    client: TestClient = sync_test_env["client"]
    headers = dict(sync_test_env["eng_headers"])
    now_iso = datetime.now(timezone.utc).isoformat()

    # 1. Send Gzip-compressed mobile push burst (`Content-Encoding: gzip`)
    raw_body = json.dumps(
        {
            "device_id": "ANDROID-GZIP-99",
            "mutations": [
                {
                    "idempotency_key": f"gzip-wo-{i}",
                    "entity_type": "work_order",
                    "operation": "create",
                    "client_timestamp": now_iso,
                    "payload": {
                        "work_order_number": f"WO-GZIP-{i:03d}",
                        "title": f"Compressed Field Inspection #{i} - Transformer Cooling Bay",
                        "equipment_id": "AST-TRF-001",
                    },
                }
                for i in range(12)
            ],
        }
    ).encode("utf-8")
    compressed_body = gzip.compress(raw_body)
    assert len(compressed_body) < len(raw_body)

    push_res = client.post(
        "/api/v1/sync/push",
        content=compressed_body,
        headers={
            **headers,
            "Content-Type": "application/json",
            "Content-Encoding": "gzip",
            "Accept-Encoding": "gzip",
        },
    )
    assert push_res.status_code == 200
    assert push_res.headers.get("content-encoding") == "gzip"
    assert push_res.json()["records_pushed"] == 12

    # 2. Pull delta with `Accept-Encoding: gzip` returns Gzip-compressed payload
    pull_res = client.post(
        "/api/v1/sync/pull",
        headers={**headers, "Accept-Encoding": "gzip"},
        json={"device_id": "ANDROID-GZIP-99"},
    )
    assert pull_res.status_code == 200
    assert pull_res.headers.get("content-encoding") == "gzip"
    assert len(pull_res.json()["work_orders"]) >= 13


def test_high_concurrency_offline_sync_burst_idempotency_and_safety(sync_test_env):
    """
    Simulate 8 concurrent mobile devices/threads simultaneously flushing offline
    queues containing both distinct work orders and overlapping duplicate retries.
    """
    SessionLocal = sync_test_env["SessionLocal"]
    headers = sync_test_env["eng_headers"]
    wo_id = sync_test_env["wo_id"]
    now_iso = datetime.now(timezone.utc).isoformat()

    def _worker_push(worker_idx: int):
        # Use a lightweight non-lifespan TestClient per thread so app startup/shutdown isn't re-entered 8x
        local_client = TestClient(app)
        return local_client.post(
            "/api/v1/sync/push",
            headers=headers,
            json={
                "device_id": f"FIELD-DEVICE-{worker_idx % 4}",
                "conflict_strategy": "LWW",
                "mutations": [
                    # Shared duplicate key sent concurrently across even/odd pairs
                    {
                        "idempotency_key": f"shared-burst-wo-{worker_idx // 2}",
                        "entity_type": "work_order",
                        "operation": "create",
                        "client_timestamp": now_iso,
                        "payload": {
                            "work_order_number": f"WO-BURST-SHARED-{worker_idx // 2}",
                            "title": f"Shared Concurrent Burst Order {worker_idx // 2}",
                            "equipment_id": "AST-TRF-001",
                        },
                    },
                    # Unique work log per worker
                    {
                        "idempotency_key": f"unique-burst-wl-{worker_idx}",
                        "entity_type": "work_log",
                        "operation": "create",
                        "entity_id": str(wo_id),
                        "client_timestamp": now_iso,
                        "payload": {
                            "client_log_id": f"WL-BURST-{worker_idx}",
                            "work_order_id": wo_id,
                            "labor_hours": 1.25,
                            "repair_actions": f"Concurrent technician burst log #{worker_idx}",
                        },
                    },
                ],
            },
        )

    with ThreadPoolExecutor(max_workers=8) as pool:
        responses = list(pool.map(_worker_push, range(8)))

    for resp in responses:
        assert resp.status_code == 200, resp.text

    with SessionLocal() as db:
        shared_wos = db.execute(
            select(func.count(WorkOrder.id)).where(
                WorkOrder.work_order_number.like("WO-BURST-SHARED-%")
            )
        ).scalar_one()
        burst_logs = db.execute(
            select(func.count(FieldWorkLog.id)).where(
                FieldWorkLog.client_log_id.like("WL-BURST-%")
            )
        ).scalar_one()
        sync_log_rows = db.execute(select(func.count(SyncLog.id))).scalar_one()

        # 8 workers sharing keys in pairs (0..3) -> strictly 4 unique work orders & 8 unique work logs
        assert shared_wos == 4
        assert burst_logs == 8
        assert sync_log_rows == 8
