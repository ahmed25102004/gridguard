"""
Sprint 8 — Student 3 Automated ML Retraining Pipeline, Drift Trigger,
Model Registry Versioning & Automated Rollback Guard Tests.

Covers:
  1. End-to-end retraining pipeline (data re-fetch, SHA-256 hash, feature extraction,
     LightGBM + GBR fitting, Joblib + ONNX export, registry persistence, hot reload).
  2. Drift-triggered execution: >= 3 KS-drifted features for 48 consecutive hours,
     reset on dip below 3, and Sprint 7 DriftReport adapter compatibility.
  3. Automated Rollback Guard: reject candidate when validation Macro F1 drops > 0.02
     below current production; accept within tolerance (<= 0.02).
  4. Last-3 production version retention on disk + instant rollback.
  5. Immutable SHA-256 hash-chained transition audit log (SQL triggers + tamper check).
  6. Isolated background worker execution without degrading live ONNX inference latency.
  7. FastAPI endpoints (`GET /retraining/status`, `POST /retraining/trigger-manual`,
     `POST /retraining/evaluate-drift`, `POST /retraining/rollback`, `/versions`, `/audit`).
  8. Operational Bash trigger script `scripts/trigger_retraining.sh`.
"""
from __future__ import annotations

import os
import sqlite3
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import joblib
import numpy as np
import pytest
from fastapi.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parents[1]
AI_SERVICE_DIR = ROOT_DIR / "ai-service"
if str(AI_SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(AI_SERVICE_DIR))

from src.config import settings  # noqa: E402
from src.inference.onnx_exporter import (  # noqa: E402
    GBR_ONNX_FILENAME,
    LIGHTGBM_ONNX_FILENAME,
    PREPROCESSOR_SPEC_FILENAME,
    _generate_synthetic_grid_dataset,
    export_tabular_models_to_onnx,
)
from src.inference.tabular_predictor import (  # noqa: E402
    OnnxTabularPredictor,
    reset_tabular_predictor,
)
from src.main import app  # noqa: E402
from src.pipeline.model_registry import (  # noqa: E402
    ModelRegistry,
    compute_dataset_hash,
)
from src.pipeline.retraining_trigger import (  # noqa: E402
    RetrainingPipelineManager,
    reset_retraining_manager,
)
from src.pipeline.version_manager import (  # noqa: E402
    JOBLIB_BUNDLE_FILENAME,
    VersionManager,
)
from src.routes import retraining as retraining_route_mod  # noqa: E402


def _make_sample_asset_payload(idx: int = 1) -> dict:
    return {
        "Asset_ID": f"AST-TRF-{idx:03d}",
        "Asset_Type": "Transformer",
        "Installation_Year": 2014,
        "Manufacturer": "Siemens",
        "Capacity_kVA": 25000.0,
        "Health_Score": 74.0,
        "Failure_Risk": "Medium",
        "Temperature": 68.5,
        "Load_Percentage": 78.0,
        "Weather_Condition": "Clear",
        "Region": "North",
        "City": "Cairo",
        "Maintenance_Cost": 4200.0,
        "Last_Maintenance": "2026-06-01",
    }


def _register_dummy_version(
    vm: VersionManager,
    *,
    tag: str,
    macro_f1: float,
    dataset_hash: str,
) -> str:
    """Fast helper to persist a Joblib candidate in VersionManager without ONNX overhead."""
    version_id = f"v20270102T120000Z_{tag}"
    vm.save_candidate_artifacts(
        version_id=version_id,
        model_name="lightgbm_failure_risk",
        lgbm_model={"stub": tag},
        gbr_model={"stub": tag},
        feature_pipeline=None,
        dataset_hash=dataset_hash,
        training_rows=800,
        validation_rows=200,
        validation_metrics={
            "macro_f1": macro_f1,
            "rmse": 0.045,
            "mae": 0.032,
            "r2": 0.91,
        },
        trigger_source="test",
        export_onnx=False,
        actor="pytest",
        notes=f"Synthetic candidate {tag}",
    )
    return version_id


# ---------------------------------------------------------------------------
# 1. End-to-End Retraining Pipeline (Data -> Features -> Fit -> Joblib + ONNX)
# ---------------------------------------------------------------------------


def test_end_to_end_retraining_pipeline_saves_artifacts_and_promotes(tmp_path):
    reloaded_dirs: list[Path] = []
    synth_df = _generate_synthetic_grid_dataset(n_rows=700, random_state=101)

    manager = RetrainingPipelineManager(
        registry_dir=tmp_path / "registry",
        hot_reload_callback=lambda p: reloaded_dirs.append(Path(p)),
        lgbm_threads=1,
    )
    try:
        decision = manager.run_retraining_pipeline(
            trigger_source="manual",
            actor="ml_engineer",
            reason="Initial production baseline training",
            dataframe=synth_df,
            n_estimators=40,
            export_onnx=True,
        )

        assert decision.promoted is True
        assert decision.rejected_by_guard is False
        assert decision.hot_reloaded is True
        assert len(reloaded_dirs) == 1

        prod = manager.registry.get_production_version()
        assert prod is not None
        assert prod.version_id == decision.candidate_version_id
        assert len(prod.dataset_hash) == 64
        assert prod.dataset_hash == compute_dataset_hash(dataset=synth_df)
        assert 0.0 <= prod.validation_macro_f1 <= 1.0
        assert prod.training_rows > 0
        assert prod.validation_rows > 0

        # Verify Joblib & ONNX artifacts exist on disk and Joblib bundle reloads cleanly
        art_dir = Path(prod.artifact_dir)
        assert (art_dir / JOBLIB_BUNDLE_FILENAME).is_file()
        assert (art_dir / LIGHTGBM_ONNX_FILENAME).is_file()
        assert (art_dir / GBR_ONNX_FILENAME).is_file()
        assert (art_dir / PREPROCESSOR_SPEC_FILENAME).is_file()

        bundle = joblib.load(art_dir / JOBLIB_BUNDLE_FILENAME)
        assert bundle["version_id"] == prod.version_id
        assert bundle["dataset_hash"] == prod.dataset_hash
        assert "lightgbm" in bundle and "pipeline" in bundle

        # Verify atomic active_production.json pointer
        pointer = manager.version_manager.read_active_pointer()
        assert pointer is not None
        assert pointer["version_id"] == prod.version_id

        # Verify immutable audit chain
        chain = manager.registry.verify_audit_chain()
        assert chain.valid is True
        assert chain.checked_entries >= 2  # register + promote
    finally:
        manager.shutdown(wait=True)


# ---------------------------------------------------------------------------
# 2. Automated Rollback Guard (Reject Macro F1 Drop > 0.02)
# ---------------------------------------------------------------------------


def test_automated_rollback_guard_rejects_macro_f1_drop_gt_002(tmp_path):
    registry = ModelRegistry(tmp_path / "registry")
    vm = VersionManager(registry, max_macro_f1_drop=0.02, max_production_versions=3)
    ds_hash = "a" * 64

    # Promote v1 (Macro F1 = 0.90)
    v1 = _register_dummy_version(vm, tag="v1", macro_f1=0.90, dataset_hash=ds_hash)
    d1 = vm.evaluate_and_promote(v1, actor="mlops", reason="Initial model")
    assert d1.promoted is True
    assert registry.get_production_version().version_id == v1

    # Candidate v2 drops by 0.015 (<= 0.02 tolerance) -> PROMOTED
    v2 = _register_dummy_version(vm, tag="v2", macro_f1=0.885, dataset_hash="b" * 64)
    d2 = vm.evaluate_and_promote(v2, actor="mlops", reason="Within 0.02 Macro F1 guard")
    assert d2.promoted is True
    assert d2.rejected_by_guard is False
    assert d2.previous_production_version_id == v1
    assert registry.get_production_version().version_id == v2
    assert registry.get_version(v1).status == "archived"

    # Candidate v3 drops by 0.035 (> 0.02 threshold: 0.885 -> 0.850) -> REJECTED BY GUARD
    v3 = _register_dummy_version(vm, tag="v3", macro_f1=0.850, dataset_hash="c" * 64)
    d3 = vm.evaluate_and_promote(v3, actor="mlops", reason="Degraded candidate")
    assert d3.promoted is False
    assert d3.rejected_by_guard is True
    assert d3.active_production_version_id == v2
    assert registry.get_production_version().version_id == v2
    assert registry.get_version(v3).status == "rejected"
    assert vm.read_active_pointer()["version_id"] == v2

    # Confirm audit log contains promote, demote, and reject entries with valid SHA-256 chain
    events = registry.list_audit_events(limit=50)
    transition_types = [e.transition_type for e in events]
    assert "promote" in transition_types
    assert "demote" in transition_types
    assert "reject" in transition_types
    assert registry.verify_audit_chain().valid is True


# ---------------------------------------------------------------------------
# 3. Last-3 Production Versions Retention & Instant Rollback
# ---------------------------------------------------------------------------


def test_last_three_production_versions_retained_and_instant_rollback(tmp_path):
    registry = ModelRegistry(tmp_path / "registry")
    vm = VersionManager(registry, max_macro_f1_drop=0.02, max_production_versions=3)

    version_ids = []
    for idx in range(1, 6):
        vid = _register_dummy_version(
            vm,
            tag=f"p{idx}",
            macro_f1=0.85 + idx * 0.01,
            dataset_hash=f"{idx:064d}",
        )
        time.sleep(0.01)  # guarantee strictly monotonic promotion timestamps
        dec = vm.evaluate_and_promote(vid, actor="mlops", reason=f"Promote release {idx}")
        assert dec.promoted is True
        version_ids.append(vid)

    # Exactly the last 3 production versions (p5, p4, p3) must remain on disk
    retained = vm.get_retained_production_versions()
    retained_ids = [r.version_id for r in retained]
    assert len(retained_ids) == 3
    assert set(retained_ids) == set(version_ids[-3:])

    # Older versions (p1, p2) were pruned from disk but remain tracked in SQLite metadata
    for old_id in version_ids[:2]:
        rec = registry.get_version(old_id)
        assert rec is not None
        assert rec.artifacts_on_disk is False
        assert not Path(rec.artifact_dir).exists()

    # Instant rollback defaults to immediately previous retained version (p4)
    rb1 = vm.rollback(actor="sre_admin", reason="High error rate observed on p5")
    assert rb1.rolled_back is True
    assert rb1.from_version_id == version_ids[4]
    assert rb1.to_version_id == version_ids[3]
    assert registry.get_production_version().version_id == version_ids[3]
    assert vm.read_active_pointer()["version_id"] == version_ids[3]

    # Explicit rollback to p3 succeeds; pruned p1 is rejected cleanly
    rb2 = vm.rollback(target_version_id=version_ids[2], actor="sre_admin", reason="Revert to p3")
    assert rb2.to_version_id == version_ids[2]
    assert registry.get_production_version().version_id == version_ids[2]

    with pytest.raises(ValueError, match="not available among retained"):
        vm.rollback(target_version_id=version_ids[0], actor="sre_admin")

    # Audit trail records all rollbacks and remains cryptographically intact
    events = registry.list_audit_events(limit=100)
    assert sum(1 for e in events if e.transition_type == "rollback") == 2
    assert registry.verify_audit_chain().valid is True


# ---------------------------------------------------------------------------
# 4. Immutable Audit Log Protection & Tamper Detection
# ---------------------------------------------------------------------------


def test_immutable_audit_log_blocks_updates_and_detects_tampering(tmp_path):
    registry = ModelRegistry(tmp_path / "registry")
    vm = VersionManager(registry)
    v1 = _register_dummy_version(vm, tag="audit1", macro_f1=0.91, dataset_hash="1" * 64)
    vm.evaluate_and_promote(v1, actor="admin", reason="Initial release")

    assert registry.verify_audit_chain().valid is True

    # SQLite BEFORE UPDATE & BEFORE DELETE triggers must reject direct tampering
    conn = sqlite3.connect(str(registry.db_path))
    try:
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            conn.execute(
                "UPDATE model_transition_audit SET reason = 'Forged reason' WHERE id = 1"
            )
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            conn.execute("DELETE FROM model_transition_audit WHERE id = 1")

        # Simulate offline disk corruption (dropping trigger and modifying row)
        conn.execute("DROP TRIGGER trg_model_audit_no_update")
        conn.execute(
            "UPDATE model_transition_audit SET reason = 'Corrupted offline' WHERE id = 1"
        )
        conn.commit()
    finally:
        conn.close()

    report = registry.verify_audit_chain()
    assert report.valid is False
    assert report.first_broken_id == 1
    assert "modified" in (report.reason or "")


# ---------------------------------------------------------------------------
# 5. 48-Hour Consecutive KS Drift Trigger & Reset Logic
# ---------------------------------------------------------------------------


def test_drift_trigger_requires_3_features_for_48_consecutive_hours(tmp_path):
    manager = RetrainingPipelineManager(
        registry_dir=tmp_path / "registry",
        drift_min_features=3,
        drift_consecutive_hours=48.0,
        default_max_rows=500,
    )
    t0 = datetime(2027, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
    try:
        # Only 2 drifted features for 60 hours -> never triggers
        o1 = manager.evaluate_drift_and_maybe_trigger(
            drifted_features=["temperature_c", "load_percent"],
            evaluated_at=t0,
            export_onnx=False,
        )
        o2 = manager.evaluate_drift_and_maybe_trigger(
            drifted_features=["temperature_c", "load_percent"],
            evaluated_at=t0 + timedelta(hours=60),
            export_onnx=False,
        )
        assert o1.breach_active is False
        assert o2.triggered_retraining is False
        assert o2.consecutive_hours == 0.0

        # 3 drifted features start breach at t=0h, stay active at 47.5h (not yet 48h)
        b_start = manager.evaluate_drift_and_maybe_trigger(
            drifted_features=["temperature_c", "load_percent", "health_score"],
            evaluated_at=t0,
            export_onnx=False,
        )
        assert b_start.breach_active is True
        assert b_start.consecutive_hours == 0.0
        assert b_start.triggered_retraining is False

        b_47 = manager.evaluate_drift_and_maybe_trigger(
            drifted_features=["temperature_c", "load_percent", "health_score"],
            evaluated_at=t0 + timedelta(hours=47, minutes=30),
            export_onnx=False,
        )
        assert b_47.breach_active is True
        assert b_47.consecutive_hours == pytest.approx(47.5, abs=0.01)
        assert b_47.triggered_retraining is False

        # Dip below 3 features at 47.75h resets the 48h window cleanly
        b_reset = manager.evaluate_drift_and_maybe_trigger(
            drifted_features=["temperature_c"],
            evaluated_at=t0 + timedelta(hours=47, minutes=45),
            export_onnx=False,
        )
        assert b_reset.breach_active is False
        assert b_reset.consecutive_hours == 0.0

        # New sustained 3-feature breach from t=50h to t=98h (48.0h) triggers retraining!
        t_new = t0 + timedelta(hours=50)
        manager.evaluate_drift_and_maybe_trigger(
            drifted_features=["temperature_c", "load_percent", "health_score"],
            evaluated_at=t_new,
            export_onnx=False,
        )
        fired = manager.evaluate_drift_and_maybe_trigger(
            drifted_features=["temperature_c", "load_percent", "health_score"],
            evaluated_at=t_new + timedelta(hours=48),
            max_rows=500,
            export_onnx=False,
        )
        assert fired.breach_active is True
        assert fired.consecutive_hours == pytest.approx(48.0, abs=0.01)
        assert fired.triggered_retraining is True
        assert fired.job_id is not None

        decision = manager.wait_for_active_job(timeout=60.0)
        assert decision is not None
        assert decision.promoted is True

        # Subsequent evaluation in the same window must not duplicate-trigger
        dup = manager.evaluate_drift_and_maybe_trigger(
            drifted_features=["temperature_c", "load_percent", "health_score"],
            evaluated_at=t_new + timedelta(hours=49),
            export_onnx=False,
        )
        assert dup.triggered_retraining is False
    finally:
        manager.shutdown(wait=True)


def test_ks_two_sample_raw_telemetry_samples_trigger_after_48h(tmp_path):
    rng = np.random.default_rng(7)
    ref_samples = {
        "temperature_c": rng.normal(55.0, 5.0, size=250).tolist(),
        "load_percent": rng.normal(60.0, 8.0, size=250).tolist(),
        "health_score": rng.normal(85.0, 4.0, size=250).tolist(),
    }
    shifted_samples = {
        "temperature_c": rng.normal(92.0, 5.0, size=250).tolist(),
        "load_percent": rng.normal(102.0, 6.0, size=250).tolist(),
        "health_score": rng.normal(42.0, 5.0, size=250).tolist(),
    }

    manager = RetrainingPipelineManager(
        registry_dir=tmp_path / "registry_ks",
        default_max_rows=500,
    )
    t0 = datetime(2027, 1, 5, 0, 0, 0, tzinfo=timezone.utc)
    try:
        o0 = manager.evaluate_drift_and_maybe_trigger(
            current_samples=shifted_samples,
            reference_samples=ref_samples,
            evaluated_at=t0,
            export_onnx=False,
        )
        assert o0.drifted_feature_count == 3
        assert o0.triggered_retraining is False
        assert all(o0.ks_details[k]["drifted"] is True for k in shifted_samples)

        o48 = manager.evaluate_drift_and_maybe_trigger(
            current_samples=shifted_samples,
            reference_samples=ref_samples,
            evaluated_at=t0 + timedelta(hours=48, minutes=5),
            max_rows=500,
            export_onnx=False,
        )
        assert o48.triggered_retraining is True
        dec = manager.wait_for_active_job(timeout=60.0)
        assert dec is not None and dec.promoted is True
    finally:
        manager.shutdown(wait=True)


# ---------------------------------------------------------------------------
# 6. Isolated Worker Execution & Live ONNX Inference Latency Protection
# ---------------------------------------------------------------------------


def test_isolated_worker_preserves_live_onnx_inference_latency_and_hot_reloads(tmp_path):
    onnx_dir = tmp_path / "initial_onnx"
    export_tabular_models_to_onnx(output_dir=onnx_dir, max_rows=500, random_state=7)
    predictor = OnnxTabularPredictor(artifact_dir=onnx_dir, auto_export_if_missing=False)

    synth_df = _generate_synthetic_grid_dataset(n_rows=700, random_state=202)
    manager = RetrainingPipelineManager(
        registry_dir=tmp_path / "registry_live",
        hot_reload_callback=predictor.hot_reload,
        lgbm_threads=1,
    )
    try:
        # Dispatch retraining asynchronously in isolated worker thread
        job = manager.trigger_retraining_async(
            trigger_source="manual",
            actor="mlops",
            reason="Concurrency latency test",
            dataframe=synth_df,
            n_estimators=50,
            export_onnx=True,
        )
        assert job.job_id is not None

        # Concurrently execute live single-asset ONNX predictions while retraining runs
        latencies_ms = []
        for idx in range(50):
            res = predictor.predict_one(_make_sample_asset_payload(idx))
            assert 0.0 <= res.failure_probability <= 1.0
            latencies_ms.append(res.inference_latency_ms)

        p95_latency = float(np.percentile(latencies_ms, 95))
        assert p95_latency < 50.0, f"Live inference p95 degraded during retraining: {p95_latency:.2f}ms"

        decision = manager.wait_for_active_job(timeout=90.0)
        assert decision is not None
        assert decision.promoted is True
        assert decision.hot_reloaded is True

        # Predictor now serves directly from the promoted version directory
        prod = manager.registry.get_production_version()
        assert prod is not None
        assert Path(predictor.artifact_dir) == Path(prod.artifact_dir)

        post_res = predictor.predict_one(_make_sample_asset_payload(999))
        assert 0.0 <= post_res.failure_probability <= 1.0
    finally:
        manager.shutdown(wait=True)
        reset_tabular_predictor()


# ---------------------------------------------------------------------------
# 7. FastAPI Endpoints & Shell Trigger Script Validation
# ---------------------------------------------------------------------------


def test_fastapi_retraining_endpoints_auth_manual_trigger_and_rollback(tmp_path, monkeypatch):
    manager = RetrainingPipelineManager(
        registry_dir=tmp_path / "api_registry",
        default_max_rows=500,
    )
    monkeypatch.setattr(retraining_route_mod, "get_retraining_manager", lambda: manager)
    monkeypatch.setattr(settings, "RETRAINING_API_KEY", "sprint8-secret-key")

    client = TestClient(app)
    try:
        # GET /retraining/status works and reports idle state
        r_status = client.get("/retraining/status")
        assert r_status.status_code == 200
        assert r_status.json()["job"]["status"] == "idle"
        assert r_status.json()["audit_chain"]["valid"] is True

        # POST /retraining/trigger-manual rejects missing/wrong X-Retraining-Key with 401
        r_unauth = client.post(
            "/retraining/trigger-manual",
            json={"reason": "Unauthorized trigger", "max_rows": 500, "export_onnx": False},
        )
        assert r_unauth.status_code == 401

        auth_hdr = {"X-Retraining-Key": "sprint8-secret-key"}

        # Trigger run 1 (202 Accepted) and wait for worker completion
        r_trig1 = client.post(
            "/retraining/trigger-manual",
            headers=auth_hdr,
            json={
                "reason": "API manual run 1",
                "actor": "test_admin",
                "max_rows": 500,
                "n_estimators": 30,
                "export_onnx": False,
            },
        )
        assert r_trig1.status_code == 202
        assert r_trig1.json()["accepted"] is True
        dec1 = manager.wait_for_active_job(timeout=60.0)
        assert dec1 is not None and dec1.promoted is True

        time.sleep(0.02)

        # Trigger run 2 (202 Accepted) -> promotes second version
        r_trig2 = client.post(
            "/retraining/trigger-manual",
            headers=auth_hdr,
            json={
                "reason": "API manual run 2",
                "actor": "test_admin",
                "max_rows": 500,
                "n_estimators": 35,
                "random_state": 42,
                "export_onnx": False,
            },
        )
        assert r_trig2.status_code == 202
        dec2 = manager.wait_for_active_job(timeout=60.0)
        assert dec2 is not None and dec2.promoted is True

        # Verify GET /retraining/versions lists both versions
        r_vers = client.get("/retraining/versions")
        assert r_vers.status_code == 200
        assert r_vers.json()["total"] == 2
        assert r_vers.json()["active_production_version_id"] == dec2.candidate_version_id

        # Instant rollback via POST /retraining/rollback restores version 1
        r_rb = client.post(
            "/retraining/rollback",
            headers=auth_hdr,
            json={"actor": "test_admin", "reason": "API rollback verification"},
        )
        assert r_rb.status_code == 200
        assert r_rb.json()["rolled_back"] is True
        assert r_rb.json()["to_version_id"] == dec1.candidate_version_id

        # Verify GET /retraining/audit returns intact hash chain
        r_audit = client.get("/retraining/audit")
        assert r_audit.status_code == 200
        assert r_audit.json()["audit_chain"]["valid"] is True
        assert r_audit.json()["total"] >= 5
    finally:
        manager.shutdown(wait=True)
        reset_retraining_manager()


def test_trigger_retraining_shell_script_is_valid_unix_bash():
    script_path = ROOT_DIR / "scripts" / "trigger_retraining.sh"
    assert script_path.is_file(), "Missing required deliverable scripts/trigger_retraining.sh"
    raw_bytes = script_path.read_bytes()
    assert b"\r\n" not in raw_bytes, "scripts/trigger_retraining.sh must use Unix LF line endings"
    text = raw_bytes.decode("utf-8")
    assert text.startswith("#!/usr/bin/env bash")
    assert "/retraining/trigger-manual" in text
    assert "/retraining/status" in text
    assert "X-Retraining-Key" in text
