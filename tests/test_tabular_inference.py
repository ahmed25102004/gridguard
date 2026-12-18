"""
GridGuard AI - Sprint 6 Tabular ONNX Inference Test Suite
Student 3: AI Engineer 1 (Tabular ML & Grid Diagnostics)
Lane 2: AI Service (Tabular ML)

Automated verification of:
  1. 22-attribute Pydantic v2 input validation (accepts snake_case & PascalCase,
     rejects missing attributes with 422).
  2. Missing/null & NaN sensor imputation via pre-compiled defaults without 500 errors.
  3. Numerical parity between native LightGBM / GradientBoosting and ONNX Runtime (< 1e-5).
  4. Compiled NumPy preprocessor parity against scikit-learn ColumnTransformer (< 1e-5).
  5. Sub-10ms single-asset ONNX inference latency (p95 < 10ms).
  6. 1,000-asset batch inference benchmark (< 500ms total).
  7. ONNX Runtime session memory footprint (< 150MB RSS delta).
  8. REST endpoints: POST /predict/failure-risk, POST /predict/batch-risk, GET /predict/status.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

import numpy as np
import pandas as pd
import psutil
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

# Ensure ai-service/src is importable whether pytest runs from repo root or ai-service/
_REPO_ROOT = Path(__file__).resolve().parents[1]
_AI_SERVICE_DIR = _REPO_ROOT / "ai-service"
if str(_AI_SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(_AI_SERVICE_DIR))

from src.inference.onnx_exporter import (  # noqa: E402
    DEFAULT_PARITY_TOLERANCE,
    GBR_ONNX_FILENAME,
    LIGHTGBM_ONNX_FILENAME,
    PREPROCESSOR_SPEC_FILENAME,
    export_tabular_models_to_onnx,
    verify_onnx_parity,
)
from src.inference.tabular_predictor import (  # noqa: E402
    BatchInferenceWorker,
    OnnxTabularPredictor,
    reset_tabular_predictor,
)
from src.routes.inference import router as inference_router  # noqa: E402
from src.schemas.prediction_payload import (  # noqa: E402
    REQUIRED_22_ATTRIBUTES,
    AssetFeaturePayload,
    SinglePredictionRequest,
)


def _make_sample_asset_pascal(idx: int = 1) -> Dict[str, Any]:
    """Build a valid 22-attribute payload using CSV PascalCase keys."""
    return {
        "Asset_ID": f"TR-220-{idx:04d}",
        "Asset_Type": "Transformer",
        "Installation_Year": 2012 + (idx % 10),
        "Manufacturer": "ABB",
        "Capacity_kVA": 15000.0 + (idx % 5) * 1000.0,
        "Health_Score": 72.5 - (idx % 20),
        "Failure_Risk": "Medium",
        "Temperature": 64.0 + (idx % 30),
        "Load_Percentage": 78.0 + (idx % 25),
        "Weather_Condition": ["Sunny", "Cloudy", "Rainy", "Heatwave", "Storm"][idx % 5],
        "Region": "North",
        "City": "Cairo",
        "Maintenance_Cost": 4200.0 + (idx % 10) * 250.0,
        "Last_Maintenance": "2024-09-01",
        "Outage_ID": None,
        "Outage_Date": None,
        "Outage_Duration_Minutes": 0.0,
        "Outage_Cause": None,
        "Customers_Affected": 0,
        "Failure_Probability": None,
        "Maintenance_Required": 0,
        "Predicted_Outage": 0,
    }


def _make_sample_asset_snake(idx: int = 1) -> Dict[str, Any]:
    """Build a valid 22-attribute payload using canonical snake_case keys."""
    return {
        "asset_id": f"TR-SNAKE-{idx:04d}",
        "asset_type": "Transformer",
        "installation_year": 2015,
        "manufacturer": "Siemens",
        "capacity_kva": 25000.0,
        "health_score": 68.0,
        "failure_risk": "High",
        "temperature": 84.5,
        "load_percentage": 92.0,
        "weather_condition": "Heatwave",
        "region": "Central",
        "city": "Giza",
        "maintenance_cost": 7500.0,
        "last_maintenance": "2024-05-12",
        "outage_id": None,
        "outage_date": None,
        "outage_duration_minutes": None,
        "outage_cause": None,
        "customers_affected": None,
        "failure_probability": None,
        "maintenance_required": False,
        "predicted_outage": False,
    }


@pytest.fixture(scope="module")
def exported_bundle(tmp_path_factory: pytest.TempPathFactory):
    """
    Export fresh LightGBM & GradientBoosting ONNX models into an isolated temp dir
    for parity, latency, memory, and API tests.
    """
    out_dir = tmp_path_factory.mktemp("onnx_artifacts")
    result, native_models, X_parity = export_tabular_models_to_onnx(
        output_dir=out_dir,
        max_rows=5000,
        parity_sample_size=300,
        parity_tolerance=DEFAULT_PARITY_TOLERANCE,
        random_state=42,
    )
    return result, native_models, X_parity, out_dir


@pytest.fixture(scope="module")
def predictor(exported_bundle) -> OnnxTabularPredictor:
    _, _, _, out_dir = exported_bundle
    return OnnxTabularPredictor(artifact_dir=out_dir, auto_export_if_missing=False)


@pytest.fixture(scope="module")
def api_client(exported_bundle, monkeypatch_module=None):
    """FastAPI TestClient wired directly to the exported ONNX artifacts."""
    _, _, _, out_dir = exported_bundle
    reset_tabular_predictor()

    import src.inference.tabular_predictor as tp_mod

    pred = OnnxTabularPredictor(artifact_dir=out_dir, auto_export_if_missing=False)
    worker = BatchInferenceWorker(predictor=pred, chunk_size=1000)
    tp_mod._PREDICTOR_SINGLETON = pred
    tp_mod._BATCH_WORKER_SINGLETON = worker

    app = FastAPI()
    app.include_router(inference_router)
    app.include_router(inference_router, prefix="/api/v1")

    with TestClient(app) as client:
        yield client

    reset_tabular_predictor()


# ---------------------------------------------------------------------------
# 1. Schema Validation Tests (22 Required Attributes)
# ---------------------------------------------------------------------------

def test_schema_enforces_all_22_required_attributes():
    """Payload must contain all 22 attributes; omitting any single attribute fails validation."""
    assert len(REQUIRED_22_ATTRIBUTES) == 22

    # Valid PascalCase & snake_case both pass
    pascal_obj = AssetFeaturePayload.model_validate(_make_sample_asset_pascal(1))
    assert pascal_obj.asset_id == "TR-220-0001"

    snake_obj = AssetFeaturePayload.model_validate(_make_sample_asset_snake(1))
    assert snake_obj.asset_id == "TR-SNAKE-0001"

    # Removing any one of the 22 attributes must raise ValidationError
    for attr in REQUIRED_22_ATTRIBUTES:
        incomplete = _make_sample_asset_pascal(1)
        incomplete.pop(attr)
        with pytest.raises(Exception):
            AssetFeaturePayload.model_validate(incomplete)


def test_schema_normalizes_nan_and_inf_sensors_to_none():
    """Non-finite float readings (NaN/Inf) are sanitized to None for safe imputation."""
    payload = _make_sample_asset_pascal(2)
    payload["Temperature"] = float("nan")
    payload["Load_Percentage"] = float("inf")
    payload["Capacity_kVA"] = float("-inf")

    parsed = SinglePredictionRequest.model_validate(payload)
    assert parsed.temperature is None
    assert parsed.load_percentage is None
    assert parsed.capacity_kva is None


# ---------------------------------------------------------------------------
# 2. Numerical Parity Tests (Native LightGBM / GBR vs ONNX Runtime < 1e-5)
# ---------------------------------------------------------------------------

def test_onnx_numerical_parity_lightgbm_and_gbr(exported_bundle):
    """Verify strict numerical parity (< 1e-5 max abs diff) for BOTH ONNX models."""
    result, native_models, X_parity, out_dir = exported_bundle

    lgbm_report = verify_onnx_parity(
        native_model=native_models["lightgbm"],
        onnx_path=out_dir / LIGHTGBM_ONNX_FILENAME,
        X_sample=X_parity,
        model_name="lightgbm",
        tolerance=1e-5,
    )
    gbr_report = verify_onnx_parity(
        native_model=native_models["gradient_boosting"],
        onnx_path=out_dir / GBR_ONNX_FILENAME,
        X_sample=X_parity,
        model_name="gradient_boosting",
        tolerance=1e-5,
    )

    assert lgbm_report.passed, f"LightGBM ONNX diff {lgbm_report.max_abs_diff:.2e} >= 1e-5"
    assert gbr_report.passed, f"GBR ONNX diff {gbr_report.max_abs_diff:.2e} >= 1e-5"
    assert lgbm_report.max_abs_diff < 1e-5
    assert gbr_report.max_abs_diff < 1e-5
    assert result.num_features == X_parity.shape[1]


def test_compiled_preprocessor_matches_sklearn_pipeline(exported_bundle, predictor):
    """Compiled NumPy float32 preprocessor must match fitted scikit-learn pipeline (< 1e-5)."""
    _, native_models, _, _ = exported_bundle
    sk_pipeline = native_models["pipeline"]

    sample_records = [_make_sample_asset_pascal(i) for i in range(1, 26)]
    df = pd.DataFrame(sample_records)
    expected = np.asarray(sk_pipeline.transform(df), dtype=np.float32)

    actual, imputed_lists = predictor.preprocessor.transform_batch(sample_records)
    assert all(len(imp) == 0 for imp in imputed_lists)

    max_diff = float(np.max(np.abs(expected.astype(np.float64) - actual.astype(np.float64))))
    assert max_diff < 1e-5, f"Compiled preprocessor diverged from sklearn by {max_diff:.2e}"


# ---------------------------------------------------------------------------
# 3. Missing Sensor Imputation Tests (No 500 Errors)
# ---------------------------------------------------------------------------

def test_missing_sensor_values_imputed_cleanly_without_500(api_client: TestClient):
    """Null sensor readings (numeric + categorical) must be imputed cleanly with 200 OK."""
    degraded_payload = _make_sample_asset_pascal(7)
    degraded_payload["Temperature"] = None
    degraded_payload["Load_Percentage"] = None
    degraded_payload["Capacity_kVA"] = None
    degraded_payload["Health_Score"] = None
    degraded_payload["Weather_Condition"] = None
    degraded_payload["Manufacturer"] = "   "

    resp = api_client.post("/predict/failure-risk", json=degraded_payload)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["asset_id"] == "TR-220-0007"
    assert 0.0 <= body["failure_probability"] <= 1.0
    assert body["risk_level"] in ("Low", "Medium", "High", "Critical")
    # Every missing sensor must be reported in imputed_fields
    for expected_field in (
        "Temperature",
        "Load_Percentage",
        "Capacity_kVA",
        "Health_Score",
        "Weather_Condition",
        "Manufacturer",
    ):
        assert expected_field in body["imputed_fields"]


# ---------------------------------------------------------------------------
# 4. Latency & Throughput Benchmarks (<10ms Single, <500ms per 1,000 Batch)
# ---------------------------------------------------------------------------

def test_single_asset_onnx_latency_under_10ms(predictor: OnnxTabularPredictor):
    """Single-asset ONNX inference must achieve sub-10ms latency (p95 < 10ms)."""
    sample = AssetFeaturePayload.model_validate(_make_sample_asset_pascal(42))

    # Warm-up iterations
    for _ in range(10):
        predictor.predict_one(sample, model_name="lightgbm")

    latencies_ms: List[float] = []
    for _ in range(100):
        t0 = time.perf_counter()
        res = predictor.predict_one(sample, model_name="lightgbm")
        latencies_ms.append((time.perf_counter() - t0) * 1000.0)
        assert 0.0 <= res.failure_probability <= 1.0

    p95_ms = float(np.percentile(latencies_ms, 95))
    mean_ms = float(np.mean(latencies_ms))
    assert p95_ms < 10.0, f"Single-asset p95 latency {p95_ms:.3f}ms exceeded 10ms SLA (mean={mean_ms:.3f}ms)"


def test_batch_1000_assets_under_500ms(predictor: OnnxTabularPredictor):
    """BatchInferenceWorker must process 1,000 grid assets in under 500ms."""
    worker = BatchInferenceWorker(predictor=predictor, chunk_size=1000)
    assets = [
        AssetFeaturePayload.model_validate(_make_sample_asset_pascal(i))
        for i in range(1, 1001)
    ]

    # Warm-up pass
    worker.predict_batch(assets[:10], model_name="lightgbm")

    t0 = time.perf_counter()
    batch_res = worker.predict_batch(assets, model_name="lightgbm")
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert batch_res.total_assets == 1000
    assert len(batch_res.predictions) == 1000
    assert elapsed_ms < 500.0, f"1,000-asset batch took {elapsed_ms:.2f}ms (SLA < 500ms)"


# ---------------------------------------------------------------------------
# 5. Memory Footprint Constraint (<150MB ONNX Session Overhead)
# ---------------------------------------------------------------------------

def test_onnx_session_memory_footprint_under_150mb(exported_bundle):
    """Loading both ONNX Runtime sessions must consume well under 150MB RSS."""
    _, _, _, out_dir = exported_bundle
    process = psutil.Process(os.getpid())
    rss_before = process.memory_info().rss

    fresh_predictor = OnnxTabularPredictor(artifact_dir=out_dir, auto_export_if_missing=False)
    rss_after = process.memory_info().rss

    delta_mb = max(0.0, (rss_after - rss_before) / (1024.0 * 1024.0))
    assert delta_mb < 150.0, f"ONNX session RSS delta {delta_mb:.2f}MB exceeded 150MB limit"
    assert fresh_predictor.session_memory_mb < 150.0


# ---------------------------------------------------------------------------
# 6. REST Endpoint Integration Tests
# ---------------------------------------------------------------------------

def test_rest_endpoints_single_batch_status_and_validation(api_client: TestClient):
    """Verify POST /predict/failure-risk, POST /predict/batch-risk, GET /predict/status, and 422 validation."""
    # Status endpoint
    status_resp = api_client.get("/predict/status")
    assert status_resp.status_code == 200
    st = status_resp.json()
    assert st["status"] == "ready"
    assert st["required_attribute_count"] == 22
    assert st["parity_verified"] is True
    assert "lightgbm" in st["loaded_models"]
    assert "gradient_boosting" in st["loaded_models"]
    assert st["session_memory_mb"] < 150.0

    # Single prediction with LightGBM, GBR, and Ensemble
    for model_name in ("lightgbm", "gradient_boosting", "ensemble"):
        payload = _make_sample_asset_snake(10)
        payload["model_name"] = model_name
        r = api_client.post("/predict/failure-risk", json=payload)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["model_used"] == model_name
        assert body["asset_id"] == "TR-SNAKE-0010"
        assert 0.0 <= body["failure_probability"] <= 1.0

    # Versioned alias /api/v1/predict/batch-risk
    batch_payload = {
        "model_name": "lightgbm",
        "assets": [_make_sample_asset_pascal(i) for i in range(1, 21)],
    }
    br = api_client.post("/api/v1/predict/batch-risk", json=batch_payload)
    assert br.status_code == 200, br.text
    bbody = br.json()
    assert bbody["total_assets"] == 20
    assert len(bbody["predictions"]) == 20
    assert bbody["batch_latency_ms"] < 500.0

    # Missing attribute returns 422 (not 500)
    invalid = _make_sample_asset_pascal(99)
    invalid.pop("Temperature")
    bad_resp = api_client.post("/predict/failure-risk", json=invalid)
    assert bad_resp.status_code == 422
