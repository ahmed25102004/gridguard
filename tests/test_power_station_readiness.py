from __future__ import annotations

import importlib.util
import io
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict

import httpx
import pytest
from fastapi import status
from fastapi.testclient import TestClient
from openpyxl import Workbook
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

# Disable SpatiaLite DDL triggers in SQLite for in-memory testing
import geoalchemy2.admin.dialects.sqlite as sqlite_admin

sqlite_admin.after_create = lambda *args, **kwargs: None
sqlite_admin.before_drop = lambda *args, **kwargs: None

from backend.scripts.prepare_station_production import audit_production_env
from backend.src.database import Base, get_db
from backend.src.helpers.auth import create_access_token, hash_password
from backend.src.main import app
from backend.src.middleware.rate_limiter import SlidingWindowRateLimiter, get_rate_limiter
from backend.src.models import (
    Asset,
    AuditLog,
    DeviceCredential,
    ImportBatch,
    Permission,
    Role,
    Substation,
    TelemetryReading,
    User,
)

# Import AI-service evaluation & Vision OCR modules cleanly
ROOT_DIR = Path(__file__).resolve().parent.parent
AI_SERVICE_DIR = ROOT_DIR / "ai-service"
if str(AI_SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(AI_SERVICE_DIR))

from src.evaluation.rag_gold_set import GoldSetCase, evaluate_rag_gold_set  # noqa: E402
from src.evaluation.station_backtest import run_chronological_backtest  # noqa: E402
from src.rag.vision_ocr import extract_image_table_fallback, page_needs_vision_ocr  # noqa: E402

# Dynamically load Edge Gateway module from iot-simulator/edge_gateway.py
_gw_spec = importlib.util.spec_from_file_location(
    "edge_gateway", ROOT_DIR / "iot-simulator" / "edge_gateway.py"
)
_gw_mod = importlib.util.module_from_spec(_gw_spec)
assert _gw_spec and _gw_spec.loader
_gw_spec.loader.exec_module(_gw_mod)
StoreAndForwardQueue = _gw_mod.StoreAndForwardQueue
EdgeGatewayForwarder = _gw_mod.EdgeGatewayForwarder

test_engine = create_engine(
    "sqlite:///:memory:",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)


@event.listens_for(test_engine, "connect")
def _sqlite_spatial_stubs(dbapi_connection, connection_record):
    dbapi_connection.create_function("GeomFromEWKT", 1, lambda x: x)
    dbapi_connection.create_function("AsEWKB", 1, lambda x: x)
    dbapi_connection.create_function("ST_AsBinary", 1, lambda x: x)


TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)


@pytest.fixture(autouse=True)
def mock_redis_blacklist(monkeypatch):
    monkeypatch.setattr("backend.src.helpers.auth.is_token_blacklisted", lambda token: False)


@pytest.fixture(scope="function")
def db_session():
    Base.metadata.create_all(bind=test_engine)
    db = TestingSessionLocal()

    perm = Permission(name="all", description="Full access")
    r_admin = Role(name="Admin", description="Admin", permissions=[perm])
    r_eng = Role(name="Engineer", description="Engineer", permissions=[perm])
    r_tech = Role(name="Technician", description="Technician", permissions=[perm])
    db.add_all([perm, r_admin, r_eng, r_tech])
    db.commit()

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
    db.commit()

    admin = User(
        email="station-admin@gridpulse.tech",
        hashed_password=hash_password("StationAdmin2026!"),
        full_name="Station Admin",
        role_id=r_admin.id,
        is_active=True,
    )
    tech = User(
        email="station-tech@gridpulse.tech",
        hashed_password=hash_password("StationTech2026!"),
        full_name="Field Technician",
        role_id=r_tech.id,
        substation_id=sub1.id,
        is_active=True,
    )
    db.add_all([admin, tech])
    db.commit()

    try:
        yield {"db": db, "admin": admin, "tech": tech, "sub1": sub1, "sub2": sub2}
    finally:
        db.close()
        Base.metadata.drop_all(bind=test_engine)


@pytest.fixture(scope="function")
def client(db_session):
    db = db_session["db"]

    def _override_db():
        try:
            yield db
        finally:
            pass

    app.dependency_overrides[get_db] = _override_db
    with TestClient(app) as tc:
        yield tc
    app.dependency_overrides.clear()


def _headers(user: User) -> Dict[str, str]:
    token = create_access_token({"sub": user.email, "role": user.role.name})
    return {"Authorization": f"Bearer {token}"}


# =============================================================================
# Wave 1 — Hardening: Rate Limiter & Secret Audit
# =============================================================================


def test_sliding_window_rate_limiter_and_middleware(client: TestClient, monkeypatch):
    limiter = SlidingWindowRateLimiter(redis_url=None)
    ok1, rem1, _ = limiter.check("auth:1.2.3.4", limit=2, window_seconds=60)
    ok2, rem2, _ = limiter.check("auth:1.2.3.4", limit=2, window_seconds=60)
    ok3, rem3, retry3 = limiter.check("auth:1.2.3.4", limit=2, window_seconds=60)
    assert (ok1, rem1) == (True, 1)
    assert (ok2, rem2) == (True, 0)
    assert ok3 is False and rem3 == 0 and retry3 >= 1

    # Verify HTTP 429 via FastAPI middleware when explicitly enabled
    get_rate_limiter().reset()
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("RATE_LIMIT_AUTH_PER_MIN", "2")
    r1 = client.post("/auth/login", json={"email": "nobody@x.com", "password": "wrong"})
    r2 = client.post("/auth/login", json={"email": "nobody@x.com", "password": "wrong"})
    r3 = client.post("/auth/login", json={"email": "nobody@x.com", "password": "wrong"})
    assert r1.status_code != 429
    assert r2.status_code != 429
    assert r3.status_code == 429
    assert "Retry-After" in r3.headers
    get_rate_limiter().reset()


def test_production_secret_audit(monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", "CHANGE_ME_BAD")
    monkeypatch.setenv("POSTGRES_PASSWORD", "short")
    monkeypatch.setenv("REDIS_PASSWORD", "strong_redis_secret_99887766")
    monkeypatch.setenv("MINIO_ROOT_PASSWORD", "strong_minio_secret_99887766")
    monkeypatch.setenv("GRIDGUARD_DEVICE_KEY", "gridguard-esp32-dev-key-2026")
    issues = audit_production_env()
    assert len(issues) >= 3

    monkeypatch.setenv("JWT_SECRET_KEY", "a1b2c3d4e5f6g7h8i9j0k1l2m3n4o5p6")
    monkeypatch.setenv("POSTGRES_PASSWORD", "StrongPgPass!2026#99")
    monkeypatch.setenv("GRIDGUARD_DEVICE_KEY", "gg_master_rotated_prod_key_2026_xyz")
    assert audit_production_env() == []


# =============================================================================
# Wave 2 — Station Data Import Wizard (CSV + Excel), Rollback & Data Quality
# =============================================================================


def test_asset_csv_dry_run_commit_idempotency_and_rollback(client: TestClient, db_session):
    admin = db_session["admin"]
    db = db_session["db"]

    csv_content = (
        "asset_code,asset_name,type,oem,kva,kv,station_code\n"
        "TR-STATION-01,Main Power Transformer T1,Transformer,Raychem RPG,25000,220,SUB-CAI-01\n"
        "SW-STATION-02,SF6 Breaker B2,Switch,Siemens,12000,132,SUB-ALX-02\n"
        ",Missing Code Row,Transformer,ABB,1000,11,SUB-CAI-01\n"
    ).encode("utf-8")

    # 1. Preview headers & auto mapping
    prev = client.post(
        "/api/v1/imports/preview-headers",
        headers=_headers(admin),
        data={"entity_type": "assets"},
        files={"file": ("station_assets.csv", csv_content, "text/csv")},
    )
    assert prev.status_code == 200
    mapping = prev.json()["suggested_mapping"]
    assert mapping["asset_id"] == "asset_code"
    assert mapping["manufacturer"] == "oem"

    # 2. Dry-Run validates all 3 rows, catches row 4 error, writes 0 DB rows
    dry = client.post(
        "/api/v1/imports/execute",
        headers=_headers(admin),
        data={
            "entity_type": "assets",
            "dry_run": "true",
            "column_mapping_json": json.dumps(mapping),
        },
        files={"file": ("station_assets.csv", csv_content, "text/csv")},
    )
    assert dry.status_code == 200
    dry_body = dry.json()
    assert dry_body["valid_rows"] == 2
    assert dry_body["rejected_rows"] == 1
    assert dry_body["inserted_count"] == 0
    assert db.query(Asset).count() == 0

    # 3. Commit inserts 2 valid assets
    commit = client.post(
        "/api/v1/imports/execute",
        headers=_headers(admin),
        data={
            "entity_type": "assets",
            "dry_run": "false",
            "column_mapping_json": json.dumps(mapping),
        },
        files={"file": ("station_assets.csv", csv_content, "text/csv")},
    )
    assert commit.status_code == 200
    batch_id = commit.json()["batch_id"]
    assert commit.json()["inserted_count"] == 2
    assert db.query(Asset).count() == 2

    # 4. Idempotent re-run skips duplicates instead of duplicating
    rerun = client.post(
        "/api/v1/imports/execute",
        headers=_headers(admin),
        data={
            "entity_type": "assets",
            "dry_run": "false",
            "column_mapping_json": json.dumps(mapping),
        },
        files={"file": ("station_assets.csv", csv_content, "text/csv")},
    )
    assert rerun.status_code == 200
    assert rerun.json()["inserted_count"] == 0
    assert rerun.json()["skipped_duplicates"] == 2

    # 5. Atomic Rollback deletes ONLY the 2 assets from batch_id
    rb = client.post(
        f"/api/v1/imports/batches/{batch_id}/rollback",
        headers=_headers(admin),
    )
    assert rb.status_code == 200
    assert rb.json()["deleted_count"] == 2
    assert db.query(Asset).count() == 0
    assert (
        db.query(AuditLog)
        .filter(AuditLog.action_type == "STATION_DATA_IMPORT_ROLLBACK")
        .first()
        is not None
    )


def test_excel_telemetry_import_and_data_quality_dashboard(client: TestClient, db_session):
    admin = db_session["admin"]

    # Build an in-memory .xlsx Historian export with a time gap (4 hours)
    wb = Workbook()
    ws = wb.active
    ws.append(["asset_code", "timestamp", "voltage_rms", "current_a", "power_w", "temperature_c", "load_percent", "frequency_hz"])
    ws.append(["TR-CAI-01", "2026-12-20 10:00:00", 230.5, 11.2, 2400.0, 58.2, 65.0, 50.01])
    ws.append(["TR-CAI-01", "2026-12-20 10:15:00", 231.0, 11.4, 2450.0, 59.0, 66.5, 50.00])
    ws.append(["TR-CAI-01", "2026-12-20 14:30:00", 229.8, 12.0, 2600.0, 61.5, 70.0, 49.98])
    buf = io.BytesIO()
    wb.save(buf)
    xlsx_bytes = buf.getvalue()

    res = client.post(
        "/api/v1/imports/execute",
        headers=_headers(admin),
        data={"entity_type": "telemetry", "dry_run": "false", "substation_id": "1"},
        files={
            "file": (
                "historian.xlsx",
                xlsx_bytes,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
    )
    assert res.status_code == 200
    assert res.json()["inserted_count"] == 3

    dq = client.get("/api/v1/imports/data-quality?gap_threshold_minutes=120", headers=_headers(admin))
    assert dq.status_code == 200
    report = dq.json()
    assert report["total_readings"] == 3
    assert report["total_time_gaps"] == 1
    assert report["avg_completeness_pct"] == 100.0


# =============================================================================
# Wave 3 — Per-Device Auth, Live ML Scoring, Edge Gateway & Backtest
# =============================================================================


def test_per_device_key_lifecycle_and_live_ml_scoring(client: TestClient, db_session):
    admin = db_session["admin"]
    db = db_session["db"]

    # Provision a revocable per-device key scoped to Substation 1
    prov = client.post(
        "/api/v1/devices",
        headers=_headers(admin),
        json={
            "device_id": "ESP32-CAI-T1",
            "name": "Cairo T1 Oil/Load Sensor",
            "device_type": "esp32",
            "substation_id": 1,
            "asset_code": "TR-CAI-001",
        },
    )
    assert prov.status_code == 201
    api_key = prov.json()["api_key"]
    assert api_key.startswith("gg_dev_")

    # Ingest telemetry WITHOUT health_score -> LiveMLScoringService populates it!
    ingest = client.post(
        "/telemetry/ingest",
        headers={"X-Device-Key": api_key},
        json={
            "asset_id": "TR-CAI-001",
            "voltage_rms": 230.1,
            "current_a": 12.5,
            "power_w": 2700.0,
            "temperature_c": 88.5,
            "load_percent": 92.0,
            "frequency_hz": 50.0,
        },
    )
    assert ingest.status_code == 201
    reading = ingest.json()["readings"][0]
    assert reading["source"] == "device:ESP32-CAI-T1"
    assert reading["health_score"] is not None
    assert reading["failure_probability"] is not None
    assert reading["failure_probability"] > 0.3

    # Verify last_seen_at was recorded
    dev_row = db.query(DeviceCredential).filter(DeviceCredential.device_id == "ESP32-CAI-T1").first()
    assert dev_row is not None and dev_row.last_seen_at is not None

    # Revoke key -> subsequent ingest immediately rejected with 401
    rev = client.post("/api/v1/devices/ESP32-CAI-T1/revoke", headers=_headers(admin))
    assert rev.status_code == 200
    assert rev.json()["is_active"] is False

    rejected = client.post(
        "/telemetry/ingest",
        headers={"X-Device-Key": api_key},
        json={"asset_id": "TR-CAI-001", "temperature_c": 55.0},
    )
    assert rejected.status_code == 401

    # Rotate key -> new key works immediately
    rot = client.post("/api/v1/devices/ESP32-CAI-T1/rotate", headers=_headers(admin))
    assert rot.status_code == 200
    new_key = rot.json()["api_key"]
    assert new_key != api_key
    ok_again = client.post(
        "/telemetry/ingest",
        headers={"X-Device-Key": new_key},
        json={"asset_id": "TR-CAI-001", "temperature_c": 55.0},
    )
    assert ok_again.status_code == 201


def test_edge_gateway_store_and_forward_zero_loss_across_outage(tmp_path: Path):
    db_file = str(tmp_path / "gw_buffer.db")
    queue = StoreAndForwardQueue(db_file)

    online = {"state": False}
    received = []

    def handler(request: httpx.Request) -> httpx.Response:
        if not online["state"]:
            raise httpx.ConnectError("WAN link down")
        body = json.loads(request.content.decode("utf-8"))
        received.extend(body["readings"])
        return httpx.Response(201, json={"ingested_count": len(body["readings"])})

    mock_http = httpx.Client(transport=httpx.MockTransport(handler))
    gw = EdgeGatewayForwarder(
        api_url="https://api.gridpulseintelligence.tech/telemetry/ingest",
        device_key="gg_dev_test",
        queue=queue,
        batch_size=2,
        http_client=mock_http,
    )

    # Enqueue 5 readings while WAN is down
    gw.ingest_local_readings([{"asset_id": f"TR-{i}", "temperature_c": 50.0 + i} for i in range(5)])
    assert queue.pending_count() == 5

    # Flush while offline -> 0 sent, all 5 safely preserved on SQLite disk
    offline_stats = gw.flush_once()
    assert offline_stats["sent"] == 0
    assert offline_stats["remaining_buffered"] == 5

    # WAN recovers -> drains all 5 in chronological order with 0 loss
    online["state"] = True
    recovery_stats = gw.flush_once()
    assert recovery_stats["sent"] == 5
    assert recovery_stats["remaining_buffered"] == 0
    assert [r["asset_id"] for r in received] == [f"TR-{i}" for i in range(5)]
    queue.close()
    mock_http.close()


def test_chronological_backtest_strips_leakage_and_scores_metrics():
    base_ts = datetime(2026, 10, 1, 0, 0, tzinfo=timezone.utc)
    records = []
    # 70 normal historical hours + 30 test hours containing an obvious thermal spike fault
    for h in range(100):
        is_fault = h in {85, 92}
        temp = 135.0 if h in {84, 85, 91, 92} else 55.0 + (h % 5) * 0.4
        load = 145.0 if h in {84, 85, 91, 92} else 65.0 + (h % 4) * 0.5
        records.append(
            {
                "asset_code": "TR-CAI-01",
                "recorded_at": (base_ts + timedelta(hours=h)).isoformat(),
                "temperature_c": temp,
                "load_percent": load,
                "voltage_rms": 230.0,
                "Health_Score": 10.0 if is_fault else 95.0,  # Leaky! Must be stripped
                "Failure_Risk": 0.99 if is_fault else 0.02,  # Leaky! Must be stripped
                "is_fault": is_fault,
            }
        )

    report = run_chronological_backtest(records, train_ratio=0.7, lead_window_hours=12.0)
    assert "Health_Score" in report.stripped_leaky_columns
    assert "Failure_Risk" in report.stripped_leaky_columns
    assert "health_score" not in report.features_used
    assert report.recall >= 0.5
    assert report.mean_lead_time_hours is not None


# =============================================================================
# Wave 3b — Vision OCR Fallback & RAG Gold Set Evaluation Harness
# =============================================================================


def test_vision_ocr_heuristic_and_offline_notice():
    assert page_needs_vision_ocr("Section 3.17 Tightening Torque Table", tables_count=0, raster_images_count=1) is True
    assert page_needs_vision_ocr("Normal text", tables_count=1, raster_images_count=1) is False

    text, method = extract_image_table_fallback(
        b"fake-png-bytes",
        page_num=14,
        printed_page=13,
        section_title="3.17 TORQUE",
        enable_vision=False,
    )
    assert method in {"tesseract_ocr", "unextracted_notice"}
    if method == "unextracted_notice":
        assert "[IMAGE_TABLE_UNEXTRACTED" in text
        assert "PDF Page: 14 (Printed Page: 13)" in text


def test_rag_gold_set_evaluation_harness():
    cases = [
        GoldSetCase(
            case_id="Q1",
            question="Hourly maintenance checks?",
            expected_keywords=["ambient temp", "oil level"],
            expected_pdf_page=30,
        ),
        GoldSetCase(
            case_id="Q2",
            question="What is the nuclear reactor coolant pressure?",
            expect_unanswerable=True,
        ),
    ]

    def fake_rag(q: str):
        if "Hourly" in q:
            return {
                "answer": "Check Ambient Temp and Oil Level hourly.",
                "citations": [{"page": 30}],
                "is_grounded": True,
            }
        return {
            "answer": "The provided manuals do not contain sufficient verified details.",
            "citations": [],
            "is_grounded": False,
        }

    summary = evaluate_rag_gold_set(cases, fake_rag)
    assert summary.answer_accuracy_pct == 100.0
    assert summary.citation_accuracy_pct == 100.0
    assert summary.abstention_accuracy_pct == 100.0
    assert summary.passes_handover_criteria is True
