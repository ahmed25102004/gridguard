"""
Sprint 7 (Student 3) — Automated Test Suite for Data & Concept Drift Monitoring.

Covers:
  1. Statistical engine (ai-service):
     - Benchmark 50,000-record baseline loading & hybrid synthetic SF6 reference tagging
     - No-drift on random samples drawn from the benchmark distribution
     - Injected Temperature / Load % / SF6 shifts detected via KS two-sample test (p < 0.01)
     - Per-Asset_Type stratified KS tests (detecting drift inside Transformers even when
       overall composition shifts)
     - PSI categorical shift detection on Asset_Type mix & Weather_Condition (PSI > 0.20)
     - INSUFFICIENT_DATA guard when a feature (e.g. optional weather) has < min_samples
     - Prediction drift (KS on failure_probability) & label-based Concept Drift (Brier delta
       vs INSUFFICIENT_LABELS)
     - Thresholds respected from DriftThresholds / environment variables
     - Executive Matplotlib report renderer (valid PNG & PDF byte streams)
  2. Backend integration & APIs:
     - Non-blocking ingestion buffer triggers background evaluation without blocking ingest
     - Persistence to `drift_runs` and `drift_feature_metrics`
     - `DriftWarning` alert creation (`DRIFT-<SUB_CODE>`, `DATA_DRIFT_<FEATURE>`), cooldown
       deduplication (1 open warning per feature), and auto-acknowledgement on return to STABLE
     - RBAC (Admin/Engineer allowed; Technician/Viewer -> 403) + per-substation tenant isolation
     - `POST /api/v1/drift/run-now` writes `DRIFT_EVALUATION_RUN` AuditLog
     - `GET /api/v1/drift/report.png` and `GET /api/v1/drift/report.pdf` return valid files
"""
from __future__ import annotations

import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict

import geoalchemy2.admin.dialects.sqlite as sqlite_admin
import httpx
import numpy as np
import pandas as pd
import pytest
from fastapi import status
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

sqlite_admin.after_create = lambda *args, **kwargs: None
sqlite_admin.before_drop = lambda *args, **kwargs: None

ROOT_DIR = Path(__file__).resolve().parent.parent
AI_SERVICE_DIR = ROOT_DIR / "ai-service"
if str(AI_SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(AI_SERVICE_DIR))

from src.monitoring.distribution_comparator import (  # noqa: E402
    DEFAULT_BASELINE_PATH,
    build_baseline_from_frame,
    ks_two_sample,
    load_baseline,
    psi_categorical,
)
from src.monitoring.drift_detector import DriftDetector  # noqa: E402
from src.monitoring.drift_report_generator import render_executive_report  # noqa: E402
from src.routes.drift import drift_router as ai_drift_router  # noqa: E402
from src.schemas.drift_report import (  # noqa: E402
    BaselineSource,
    ConceptDriftStatus,
    DriftHistoryPoint,
    DriftReading,
    DriftStatus,
    DriftTest,
    DriftThresholds,
    DriftWindowRequest,
    LabeledOutcome,
)

from backend.src.database import Base, get_db  # noqa: E402
from backend.src.helpers.auth import create_access_token, hash_password  # noqa: E402
from backend.src.main import app as backend_app  # noqa: E402
from backend.src.models import (  # noqa: E402
    Asset,
    AssetStatus,
    AssetType,
    AuditLog,
    DriftFeatureMetric,
    DriftRun,
    Role,
    Substation,
    TelemetryAlert,
    TelemetryReading,
    User,
    WorkOrder,
    WorkOrderPriority,
    WorkOrderStatus,
)
from backend.src.routes.drift import get_drift_monitor  # noqa: E402
from backend.src.services.drift_monitor_service import DriftMonitorService  # noqa: E402


# ==============================================================================
# Fixtures
# ==============================================================================

@pytest.fixture(scope="module")
def benchmark_baseline():
    return load_baseline(DEFAULT_BASELINE_PATH)


@pytest.fixture(scope="module")
def benchmark_df():
    return pd.read_csv(DEFAULT_BASELINE_PATH)


@pytest.fixture(scope="module")
def drift_detector(benchmark_baseline):
    return DriftDetector(baseline=benchmark_baseline)


def _make_backend_db():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _sqlite_spatial(dbapi_connection, _connection_record):
        dbapi_connection.create_function("GeomFromEWKT", 1, lambda x: x)
        dbapi_connection.create_function("AsEWKB", 1, lambda x: x)
        dbapi_connection.create_function("ST_AsBinary", 1, lambda x: x)

    Base.metadata.create_all(bind=engine)
    session_local = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    return engine, session_local


@pytest.fixture(autouse=True)
def _mock_blacklist(monkeypatch):
    monkeypatch.setattr("backend.src.helpers.auth.is_token_blacklisted", lambda token: False)


@pytest.fixture(scope="function")
def backend_env(drift_detector):
    from fastapi import FastAPI

    engine, session_local = _make_backend_db()
    db = session_local()

    r_admin = Role(name="Admin", description="Admin")
    r_eng = Role(name="Engineer", description="Engineer")
    r_tech = Role(name="Technician", description="Technician")
    r_viewer = Role(name="Viewer", description="Viewer")
    db.add_all([r_admin, r_eng, r_tech, r_viewer])
    db.commit()

    sub1 = Substation(
        id=1,
        name="Cairo North Primary",
        code="SUB-CAI-01",
        location="30.0444, 31.2357",
        voltage_level_kv=220.0,
        status="OPERATIONAL",
    )
    sub2 = Substation(
        id=2,
        name="Alexandria West Terminal",
        code="SUB-ALX-02",
        location="31.2001, 29.9187",
        voltage_level_kv=132.0,
        status="OPERATIONAL",
    )
    db.add_all([sub1, sub2])
    db.commit()

    admin = User(
        email="admin.drift@gridguard.io",
        hashed_password=hash_password("Pass123!"),
        full_name="Admin User",
        role_id=r_admin.id,
        is_active=True,
    )
    eng_sub1 = User(
        email="eng1.drift@gridguard.io",
        hashed_password=hash_password("Pass123!"),
        full_name="Sub1 Engineer",
        role_id=r_eng.id,
        substation_id=sub1.id,
        is_active=True,
    )
    tech = User(
        email="tech.drift@gridguard.io",
        hashed_password=hash_password("Pass123!"),
        full_name="Field Tech",
        role_id=r_tech.id,
        substation_id=sub1.id,
        is_active=True,
    )
    viewer = User(
        email="viewer.drift@gridguard.io",
        hashed_password=hash_password("Pass123!"),
        full_name="Guest Viewer",
        role_id=r_viewer.id,
        is_active=True,
    )
    db.add_all([admin, eng_sub1, tech, viewer])
    db.commit()

    asset1 = Asset(
        id=1,
        asset_id="TR-CAI-001",
        name="Cairo Transformer T1",
        asset_type=AssetType.TRANSFORMER.value,
        manufacturer="Raychem RPG",
        status=AssetStatus.ACTIVE.value,
        substation_id=sub1.id,
    )
    db.add(asset1)
    db.commit()

    # Wire real ai-service drift router via ASGI-in-process httpx transport (no network sockets!)
    ai_mini_app = FastAPI()
    ai_mini_app.include_router(ai_drift_router)
    ai_test_client = TestClient(ai_mini_app)

    def _ai_transport(request: httpx.Request) -> httpx.Response:
        path_with_query = request.url.path
        if request.url.query:
            path_with_query = f"{path_with_query}?{request.url.query.decode('utf-8')}"
        if request.method == "POST":
            r = ai_test_client.post(path_with_query, content=request.content, headers={"content-type": "application/json"})
        else:
            r = ai_test_client.get(path_with_query)
        return httpx.Response(status_code=r.status_code, content=r.content, headers=dict(r.headers))

    injected_http = httpx.Client(transport=httpx.MockTransport(_ai_transport))
    monitor = DriftMonitorService(session_factory=session_local, http_client=injected_http)

    def _override_db():
        yield db

    backend_app.dependency_overrides[get_db] = _override_db
    backend_app.dependency_overrides[get_drift_monitor] = lambda: monitor

    client = TestClient(backend_app)
    try:
        yield {
            "db": db,
            "session_local": session_local,
            "client": client,
            "monitor": monitor,
            "admin": admin,
            "eng_sub1": eng_sub1,
            "tech": tech,
            "viewer": viewer,
            "sub1": sub1,
            "sub2": sub2,
            "asset1": asset1,
        }
    finally:
        monitor.shutdown()
        backend_app.dependency_overrides.clear()
        db.close()
        Base.metadata.drop_all(bind=engine)


def _auth(user: User) -> Dict[str, str]:
    token = create_access_token({"sub": user.email, "role": user.role.name})
    return {"Authorization": f"Bearer {token}"}


# ==============================================================================
# 1. Statistical Engine Unit Tests (ai-service)
# ==============================================================================

def test_01_baseline_has_50k_records_and_hybrid_sf6_reference(benchmark_baseline):
    assert benchmark_baseline.n_records == 50_000
    assert "temperature_c" in benchmark_baseline.continuous
    assert "load_percent" in benchmark_baseline.continuous
    assert "sf6_pressure_bar" in benchmark_baseline.continuous
    assert "sf6_pressure_bar" in benchmark_baseline.synthetic_features
    assert set(benchmark_baseline.categories["asset_type"]) == {
        "Transformer", "Switch", "Cable", "Meter", "Pole"
    }
    assert set(benchmark_baseline.categories["weather_condition"]) == {
        "Sunny", "Cloudy", "Rainy", "Storm", "Heatwave"
    }


def test_02_no_drift_on_random_baseline_sample(drift_detector, benchmark_df):
    rng = np.random.default_rng(1234)
    sample = benchmark_df.sample(n=600, random_state=1234)
    readings = [
        DriftReading(
            asset_type=row["Asset_Type"],
            temperature_c=float(row["Temperature"]),
            load_percent=float(row["Load_Percentage"]),
            sf6_pressure_bar=float(np.clip(rng.normal(6.05, 0.22), 5.45, 6.75)),
            weather_condition=row["Weather_Condition"],
            failure_probability=float(row["Failure_Probability"]),
        )
        for _, row in sample.iterrows()
    ]
    report = drift_detector.evaluate(DriftWindowRequest(readings=readings))
    assert report.status == DriftStatus.STABLE
    assert report.drifted_features_count == 0
    assert report.drift_warnings == []
    sf6_metric = next(f for f in report.features if f.feature == "sf6_pressure_bar")
    assert sf6_metric.baseline_source == BaselineSource.SYNTHETIC_REFERENCE
    assert sf6_metric.status == DriftStatus.STABLE


def test_03_injected_temperature_load_and_sf6_shifts_raise_ks_drift_warnings(drift_detector):
    rng = np.random.default_rng(7)
    readings = [
        DriftReading(
            asset_type="Transformer",
            temperature_c=float(rng.normal(76.0, 4.0)),   # +28.5°C shift
            load_percent=float(rng.normal(92.0, 5.0)),    # +32% shift
            sf6_pressure_bar=float(rng.normal(4.9, 0.15)), # severe drop below 6.05 bar
            failure_probability=float(np.clip(rng.normal(0.78, 0.08), 0.0, 1.0)),
        )
        for _ in range(180)
    ]
    report = drift_detector.evaluate(DriftWindowRequest(readings=readings))
    assert report.status == DriftStatus.DRIFT
    warned = {(w.feature, w.asset_type) for w in report.drift_warnings}
    assert ("temperature_c", None) in warned
    assert ("temperature_c", "Transformer") in warned
    assert ("load_percent", None) in warned
    assert ("sf6_pressure_bar", None) in warned
    assert ("failure_probability", None) in warned

    temp_global = next(f for f in report.features if f.feature == "temperature_c" and f.asset_type is None)
    assert temp_global.test == DriftTest.KS
    assert temp_global.p_value is not None and temp_global.p_value < 0.01


def test_04_psi_detects_categorical_asset_mix_and_weather_shifts(drift_detector):
    # 90% Transformers + 90% Heatwave -> large PSI > 0.20 on both categoricals
    readings = [
        DriftReading(
            asset_type="Transformer" if i < 180 else "Cable",
            temperature_c=47.0,
            load_percent=60.0,
            weather_condition="Heatwave" if i < 180 else "Sunny",
        )
        for i in range(200)
    ]
    report = drift_detector.evaluate(DriftWindowRequest(readings=readings))
    asset_psi = next(f for f in report.features if f.feature == "asset_type")
    weather_psi = next(f for f in report.features if f.feature == "weather_condition")
    assert asset_psi.status == DriftStatus.DRIFT and (asset_psi.psi or 0.0) > 0.20
    assert weather_psi.status == DriftStatus.DRIFT and (weather_psi.psi or 0.0) > 0.20


def test_05_insufficient_data_for_small_windows_and_missing_weather(drift_detector, benchmark_df):
    # Only 25 readings -> entire run is INSUFFICIENT_DATA
    tiny = [
        DriftReading(asset_type="Transformer", temperature_c=95.0, load_percent=99.0)
        for _ in range(25)
    ]
    tiny_report = drift_detector.evaluate(DriftWindowRequest(readings=tiny))
    assert tiny_report.status == DriftStatus.INSUFFICIENT_DATA
    assert tiny_report.drift_warnings == []

    # 200 readings WITHOUT weather_condition -> weather specifically returns INSUFFICIENT_DATA
    sample = benchmark_df.sample(n=200, random_state=99)
    no_weather = [
        DriftReading(
            asset_type=row["Asset_Type"],
            temperature_c=float(row["Temperature"]),
            load_percent=float(row["Load_Percentage"]),
            weather_condition=None,
        )
        for _, row in sample.iterrows()
    ]
    report = drift_detector.evaluate(DriftWindowRequest(readings=no_weather))
    weather_res = next(f for f in report.features if f.feature == "weather_condition")
    assert weather_res.status == DriftStatus.INSUFFICIENT_DATA
    assert weather_res.psi is None


def test_06_stratified_ks_identifies_which_asset_type_drifted(drift_detector, benchmark_df):
    # Station has 140 drifted Transformers (+22°C) and 140 normal Cables
    cables = benchmark_df[benchmark_df["Asset_Type"] == "Cable"].sample(n=140, random_state=11)
    rng = np.random.default_rng(11)
    readings = [
        DriftReading(
            asset_type="Cable",
            temperature_c=float(r["Temperature"]),
            load_percent=float(r["Load_Percentage"]),
        )
        for _, r in cables.iterrows()
    ] + [
        DriftReading(
            asset_type="Transformer",
            temperature_c=float(rng.normal(72.0, 5.0)),
            load_percent=float(rng.normal(60.0, 10.0)),
        )
        for _ in range(140)
    ]
    report = drift_detector.evaluate(DriftWindowRequest(readings=readings))
    trafo_temp = next(f for f in report.features if f.feature == "temperature_c" and f.asset_type == "Transformer")
    cable_temp = next(f for f in report.features if f.feature == "temperature_c" and f.asset_type == "Cable")
    assert trafo_temp.status == DriftStatus.DRIFT
    assert cable_temp.status == DriftStatus.STABLE


def test_07_concept_drift_brier_delta_and_insufficient_labels(drift_detector, benchmark_df):
    sample = benchmark_df.sample(n=150, random_state=5)
    base_readings = [
        DriftReading(
            asset_type=row["Asset_Type"],
            temperature_c=float(row["Temperature"]),
            load_percent=float(row["Load_Percentage"]),
        )
        for _, row in sample.iterrows()
    ]

    # Too few labels (<30) -> INSUFFICIENT_LABELS
    few_labels = [LabeledOutcome(predicted_probability=0.1, actual_fault=True) for _ in range(5)]
    r_few = drift_detector.evaluate(
        DriftWindowRequest(readings=base_readings, labeled_outcomes=few_labels)
    )
    assert r_few.concept_drift.status == ConceptDriftStatus.INSUFFICIENT_LABELS

    # 40 badly miscalibrated outcomes -> live Brier ~0.64 >> ref ~0.09 -> DRIFT
    bad_labels = [LabeledOutcome(predicted_probability=0.15, actual_fault=True) for _ in range(25)] + [
        LabeledOutcome(predicted_probability=0.85, actual_fault=False) for _ in range(15)
    ]
    r_bad = drift_detector.evaluate(
        DriftWindowRequest(readings=base_readings, labeled_outcomes=bad_labels)
    )
    assert r_bad.concept_drift.status == ConceptDriftStatus.DRIFT
    assert r_bad.concept_drift.live_brier is not None and r_bad.concept_drift.live_brier > 0.5
    assert any(w.feature == "concept" for w in r_bad.drift_warnings)


def test_08_thresholds_from_env_override_and_executive_report_rendering(drift_detector):
    rng = np.random.default_rng(55)
    readings = [
        DriftReading(
            asset_type="Transformer",
            temperature_c=float(rng.normal(68.0, 5.0)),
            load_percent=float(rng.normal(75.0, 8.0)),
        )
        for _ in range(40)
    ]
    # Default min_samples=100 -> INSUFFICIENT_DATA; custom min_samples=30 -> DRIFT
    assert drift_detector.evaluate(DriftWindowRequest(readings=readings)).status == DriftStatus.INSUFFICIENT_DATA
    custom_rep = drift_detector.evaluate(
        DriftWindowRequest(
            readings=readings,
            thresholds=DriftThresholds(min_samples=30, ks_pvalue_threshold=0.05, psi_threshold=0.15),
        )
    )
    assert custom_rep.status == DriftStatus.DRIFT

    now = datetime.now(timezone.utc)
    hist = [
        DriftHistoryPoint(
            generated_at=now - timedelta(minutes=30),
            status=DriftStatus.STABLE,
            max_ks_statistic=0.04,
            max_psi=0.05,
            drifted_features_count=0,
        ),
        DriftHistoryPoint(
            generated_at=now,
            status=custom_rep.status,
            max_ks_statistic=custom_rep.max_ks_statistic,
            max_psi=custom_rep.max_psi,
            drifted_features_count=custom_rep.drifted_features_count,
        ),
    ]
    png_bytes = render_executive_report(custom_rep, history=hist, fmt="png")
    pdf_bytes = render_executive_report(custom_rep, history=hist, fmt="pdf")
    assert png_bytes.startswith(b"\x89PNG") and len(png_bytes) > 5000
    assert pdf_bytes.startswith(b"%PDF") and len(pdf_bytes) > 3000


# ==============================================================================
# 2. Backend Integration: Persistence, Cooldown Alerts, RBAC, Tenant Scope, Reports
# ==============================================================================

def test_09_backend_run_now_persists_history_cooldown_and_auto_recovery(backend_env, benchmark_df):
    db = backend_env["db"]
    client = backend_env["client"]
    admin = backend_env["admin"]
    sub1 = backend_env["sub1"]
    asset1 = backend_env["asset1"]

    # Insert 130 heavily shifted readings in substation 1
    rng = np.random.default_rng(303)
    now = datetime.now(timezone.utc)
    for i in range(130):
        db.add(
            TelemetryReading(
                asset_code=asset1.asset_id,
                asset_pk=asset1.id,
                substation_id=sub1.id,
                asset_type="Transformer",
                temperature_c=float(rng.normal(79.0, 3.0)),
                load_percent=float(rng.normal(91.0, 4.0)),
                sf6_pressure_bar=5.1,
                failure_probability=0.82,
                source="esp32_http",
                recorded_at=now - timedelta(seconds=130 - i),
            )
        )
    db.commit()

    # Run #1 -> DRIFT persisted + DriftWarning alerts created + AuditLog written
    resp1 = client.post(
        "/api/v1/drift/run-now",
        headers=_auth(admin),
        json={"scope_type": "substation", "substation_id": sub1.id},
    )
    assert resp1.status_code == status.HTTP_201_CREATED
    d1 = resp1.json()
    assert d1["status"] == "DRIFT"
    assert d1["drifted_features_count"] >= 2
    assert len(d1["feature_metrics"]) >= 5

    # Verify Postgres tables populated
    assert db.query(DriftRun).count() == 1
    assert db.query(DriftFeatureMetric).count() == len(d1["feature_metrics"])

    open_temp_alerts_1 = (
        db.query(TelemetryAlert)
        .filter(
            TelemetryAlert.asset_code == f"DRIFT-{sub1.code}",
            TelemetryAlert.rule_code == "DATA_DRIFT_TEMPERATURE_C",
            TelemetryAlert.acknowledged.is_(False),
        )
        .all()
    )
    assert len(open_temp_alerts_1) == 1

    # Verify AuditLog recorded manual run
    audit = db.query(AuditLog).filter(AuditLog.action_type == "DRIFT_EVALUATION_RUN").first()
    assert audit is not None and audit.user_id == admin.id

    # Run #2 on same drifted window -> Cooldown MUST keep strictly ONE open alert per feature
    resp2 = client.post(
        "/api/v1/drift/run-now",
        headers=_auth(admin),
        json={"scope_type": "substation", "substation_id": sub1.id},
    )
    assert resp2.status_code == status.HTTP_201_CREATED
    open_temp_alerts_2 = (
        db.query(TelemetryAlert)
        .filter(
            TelemetryAlert.asset_code == f"DRIFT-{sub1.code}",
            TelemetryAlert.rule_code == "DATA_DRIFT_TEMPERATURE_C",
            TelemetryAlert.acknowledged.is_(False),
        )
        .all()
    )
    assert len(open_temp_alerts_2) == 1
    assert open_temp_alerts_2[0].id == open_temp_alerts_1[0].id

    # Download executive PNG & PDF reports from persisted run
    png_res = client.get(
        f"/api/v1/drift/report.png?scope_type=substation&substation_id={sub1.id}",
        headers=_auth(admin),
    )
    assert png_res.status_code == 200
    assert png_res.headers["content-type"] == "image/png"
    assert png_res.content.startswith(b"\x89PNG")

    pdf_res = client.get(
        f"/api/v1/drift/report.pdf?scope_type=substation&substation_id={sub1.id}",
        headers=_auth(admin),
    )
    assert pdf_res.status_code == 200
    assert pdf_res.headers["content-type"] == "application/pdf"
    assert pdf_res.content.startswith(b"%PDF")

    # Replace window with normal in-distribution readings -> auto-closes previously open DriftWarning
    sample = benchmark_df.sample(n=250, random_state=77)
    future = now + timedelta(minutes=30)
    for idx, (_, row) in enumerate(sample.iterrows()):
        db.add(
            TelemetryReading(
                asset_code=asset1.asset_id,
                asset_pk=asset1.id,
                substation_id=sub1.id,
                asset_type=row["Asset_Type"],
                temperature_c=float(row["Temperature"]),
                load_percent=float(row["Load_Percentage"]),
                sf6_pressure_bar=float(np.clip(rng.normal(6.05, 0.22), 5.45, 6.75)),
                weather_condition=row["Weather_Condition"],
                failure_probability=float(row["Failure_Probability"]),
                source="esp32_http",
                recorded_at=future + timedelta(seconds=idx),
            )
        )
    db.commit()

    resp3 = client.post(
        "/api/v1/drift/run-now",
        headers=_auth(admin),
        json={"scope_type": "substation", "substation_id": sub1.id, "window_size": 250},
    )
    assert resp3.status_code == status.HTTP_201_CREATED
    assert resp3.json()["status"] == "STABLE"

    # Previously open Temperature DriftWarning is now auto-acknowledged
    remaining_open = (
        db.query(TelemetryAlert)
        .filter(
            TelemetryAlert.asset_code == f"DRIFT-{sub1.code}",
            TelemetryAlert.rule_code == "DATA_DRIFT_TEMPERATURE_C",
            TelemetryAlert.acknowledged.is_(False),
        )
        .count()
    )
    assert remaining_open == 0


def test_10_rbac_and_substation_tenant_isolation(backend_env):
    client = backend_env["client"]
    admin = backend_env["admin"]
    eng_sub1 = backend_env["eng_sub1"]
    tech = backend_env["tech"]
    viewer = backend_env["viewer"]
    sub1 = backend_env["sub1"]
    sub2 = backend_env["sub2"]

    # Technician and Viewer are forbidden from all drift APIs
    for user in (tech, viewer):
        assert client.get("/api/v1/drift/config", headers=_auth(user)).status_code == 403
        assert client.get("/api/v1/drift/runs", headers=_auth(user)).status_code == 403
        assert client.post(
            "/api/v1/drift/run-now",
            headers=_auth(user),
            json={"scope_type": "substation", "substation_id": sub1.id},
        ).status_code == 403

    # Substation-1 Engineer CANNOT access Fleet-wide or Substation-2 drift
    assert client.get("/api/v1/drift/runs?scope_type=fleet", headers=_auth(eng_sub1)).status_code == 403
    assert client.get(
        f"/api/v1/drift/runs?scope_type=substation&substation_id={sub2.id}",
        headers=_auth(eng_sub1),
    ).status_code == 403
    assert client.post(
        "/api/v1/drift/run-now",
        headers=_auth(eng_sub1),
        json={"scope_type": "fleet"},
    ).status_code == 403

    # Substation-1 Engineer CAN run and query Substation-1
    r_eng = client.post(
        "/api/v1/drift/run-now",
        headers=_auth(eng_sub1),
        json={"scope_type": "substation", "substation_id": sub1.id},
    )
    assert r_eng.status_code == 201
    assert r_eng.json()["substation_id"] == sub1.id

    # Admin can access Fleet-wide and any substation
    r_adm = client.post(
        "/api/v1/drift/run-now",
        headers=_auth(admin),
        json={"scope_type": "fleet"},
    )
    assert r_adm.status_code == 201
    assert len(client.get("/api/v1/drift/trend?scope_type=fleet", headers=_auth(admin)).json()) == 1


def test_11_non_blocking_background_buffer_trigger(backend_env, monkeypatch):
    monitor = backend_env["monitor"]
    monkeypatch.setenv("DRIFT_ENABLED", "true")
    monkeypatch.setenv("DRIFT_WINDOW_SIZE", "20")
    monkeypatch.setenv("DRIFT_WINDOW_MINUTES", "15")

    monitor.reset_buffer()
    # Below threshold -> buffers without triggering
    assert monitor.record_ingested_readings(10) is False
    assert monitor.buffered_readings == 10

    # Crossing window size -> returns immediately (non-blocking) and triggers background evaluation
    t0 = time.perf_counter()
    triggered = monitor.record_ingested_readings(10)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert triggered is True
    assert elapsed_ms < 100.0  # strictly non-blocking!

    # Wait briefly for single-worker background thread to persist the fleet DriftRun
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if backend_env["db"].query(DriftRun).count() >= 1:
            break
        time.sleep(0.05)
    assert backend_env["db"].query(DriftRun).count() >= 1


def test_12_weather_ingest_and_closed_work_order_concept_drift_e2e(backend_env):
    db = backend_env["db"]
    client = backend_env["client"]
    admin = backend_env["admin"]
    sub1 = backend_env["sub1"]
    asset1 = backend_env["asset1"]

    # 1. Ingest a reading carrying optional weather_condition via real /telemetry/ingest endpoint
    ing = client.post(
        "/telemetry/ingest",
        headers=_auth(admin),
        json={
            "asset_id": asset1.asset_id,
            "temperature_c": 51.0,
            "load_percent": 64.0,
            "weather_condition": "Heatwave",
            "failure_probability": 0.12,
        },
    )
    assert ing.status_code == 201
    assert ing.json()["readings"][0]["weather_condition"] == "Heatwave"

    # 2. Seed 35 closed fault WorkOrders paired with low predicted failure_probability -> Concept Drift!
    now = datetime.now(timezone.utc)
    for idx in range(35):
        wo = WorkOrder(
            title=f"Fault Repair #{idx}",
            substation_id=sub1.id,
            equipment_id=asset1.asset_id,
            asset_id=asset1.id,
            status=WorkOrderStatus.COMPLETED.value,
            priority=WorkOrderPriority.HIGH.value,
            outage_cause="Equipment Failure",
            affected_customers_count=250,
            created_by_id=admin.id,
            completed_at=now + timedelta(seconds=idx + 5),
        )
        db.add(wo)
    db.commit()

    run_resp = client.post(
        "/api/v1/drift/run-now",
        headers=_auth(admin),
        json={"scope_type": "substation", "substation_id": sub1.id},
    )
    assert run_resp.status_code == 201
    body = run_resp.json()
    assert body["concept_n_labels"] == 35
    assert body["concept_drift_status"] == "DRIFT"
    assert (body["concept_live_brier"] or 0.0) > 0.5
    assert (
        db.query(TelemetryAlert)
        .filter(
            TelemetryAlert.asset_code == f"DRIFT-{sub1.code}",
            TelemetryAlert.rule_code == "CONCEPT_DRIFT",
            TelemetryAlert.acknowledged.is_(False),
        )
        .count()
        == 1
    )
