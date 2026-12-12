"""
Automated unit and benchmark tests for GridGuard Multivariate Isolation Forest
Anomaly Detector (Sprint 5 Student 4).
"""

import time
import numpy as np
from sklearn.metrics import f1_score

from src.models.anomaly_detector import (
    ANOMALY_FEATURES,
    AnomalyType,
    IsolationForestAnomalyDetector,
    TelemetryPoint,
    generate_synthetic_fault_dataset,
)


def test_calibration_achieves_f1_at_least_0_90_on_synthetic_fault_bursts():
    detector = IsolationForestAnomalyDetector(n_estimators=64, max_samples=256, random_state=42)
    detector.fit()
    report = detector.calibrate()

    assert report.f1_score >= 0.90, f"Calibration F1 too low: {report.f1_score}"
    assert report.precision >= 0.85
    assert report.recall >= 0.90
    assert report.per_fault_recall["thermal_buildup"] >= 0.90
    assert report.per_fault_recall["overcurrent_trip"] >= 0.90
    assert report.per_fault_recall["sf6_pressure_drop"] >= 0.90

    # Verify generalization on an unseen independent synthetic holdout seed
    x_unseen, y_unseen, _labels = generate_synthetic_fault_dataset(
        n_normal=800,
        n_faults_per_type=100,
        seed=999,
    )
    preds = (detector.decision_scores(x_unseen) < detector.decision_threshold).astype(int)
    holdout_f1 = float(f1_score(y_unseen, preds, zero_division=0))
    assert holdout_f1 >= 0.90, f"Independent holdout F1 too low: {holdout_f1:.4f}"


def test_detect_normal_and_classified_fault_archetypes():
    detector = IsolationForestAnomalyDetector()
    detector.fit()
    detector.calibrate()

    normal = detector.detect(
        TelemetryPoint(
            asset_id="AST-TRF-001",
            temperature_c=54.0,
            load_percent=63.0,
            sf6_pressure_bar=6.05,
        )
    )
    assert normal.is_anomaly is False
    assert normal.anomaly_type == AnomalyType.NORMAL
    assert normal.severity == "NORMAL"

    thermal = detector.detect(
        TelemetryPoint(
            asset_id="AST-TRF-001",
            asset_type="Transformer",
            manufacturer="ABB",
            temperature_c=104.5,
            load_percent=76.0,
            sf6_pressure_bar=6.0,
        )
    )
    assert thermal.is_anomaly is True
    assert thermal.anomaly_type == AnomalyType.THERMAL_BUILDUP
    assert thermal.severity == "CRITICAL"
    assert "temperature_c" in thermal.contributing_features

    overcurrent = detector.detect(
        TelemetryPoint(
            asset_id="AST-TRF-001",
            asset_type="Transformer",
            manufacturer="ABB",
            temperature_c=74.0,
            load_percent=134.0,
            sf6_pressure_bar=6.0,
        )
    )
    assert overcurrent.is_anomaly is True
    assert overcurrent.anomaly_type == AnomalyType.OVERCURRENT_TRIP
    assert overcurrent.severity == "CRITICAL"
    assert "load_percent" in overcurrent.contributing_features

    sf6_drop = detector.detect(
        TelemetryPoint(
            asset_id="AST-SWT-004",
            asset_type="Switchgear",
            manufacturer="Siemens",
            temperature_c=48.0,
            load_percent=58.0,
            sf6_pressure_bar=3.4,
        )
    )
    assert sf6_drop.is_anomaly is True
    assert sf6_drop.anomaly_type == AnomalyType.SF6_PRESSURE_DROP
    assert sf6_drop.severity == "CRITICAL"
    assert "sf6_pressure_bar" in sf6_drop.contributing_features


def test_inference_latency_strictly_under_20ms_per_streaming_burst():
    detector = IsolationForestAnomalyDetector()
    detector.fit()
    detector.calibrate()

    # Warm up runtime paths
    detector.detect({"asset_id": "WARMUP", "temperature_c": 52.0, "load_percent": 60.0, "sf6_pressure_bar": 6.0})

    burst = [
        TelemetryPoint(
            asset_id=f"AST-TRF-{i:03d}",
            temperature_c=52.0 + (45.0 if i == 0 else (i % 6)),
            load_percent=64.0 + (50.0 if i == 1 else (i % 5)),
            sf6_pressure_bar=3.8 if i == 2 else 6.05,
        )
        for i in range(25)
    ]

    latencies_ms = []
    for _ in range(15):
        t0 = time.perf_counter()
        results, reported_ms = detector.detect_burst(burst)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert len(results) == 25
        assert results[0].is_anomaly is True
        assert results[1].is_anomaly is True
        assert results[2].is_anomaly is True
        latencies_ms.append(reported_ms)
        assert elapsed_ms < 40.0

    p95_ms = float(np.percentile(latencies_ms, 95))
    mean_ms = float(np.mean(latencies_ms))
    assert p95_ms < 20.0, f"p95 burst inference {p95_ms:.2f}ms exceeded 20ms constraint"
    assert mean_ms < 20.0, f"mean burst inference {mean_ms:.2f}ms exceeded 20ms constraint"


def test_joblib_serialization_roundtrip_fidelity(tmp_path):
    detector = IsolationForestAnomalyDetector()
    detector.fit()
    orig_report = detector.calibrate()

    artifact = detector.save(tmp_path / "iforest_test.joblib")
    assert artifact.is_file()

    reloaded = IsolationForestAnomalyDetector.load(artifact)
    assert reloaded.is_trained is True
    assert reloaded.decision_threshold == detector.decision_threshold
    assert reloaded.calibration_report is not None
    assert reloaded.calibration_report.f1_score == orig_report.f1_score
    assert list(ANOMALY_FEATURES) == ["temperature_c", "load_percent", "sf6_pressure_bar"]

    sample = TelemetryPoint(
        asset_id="AST-TRF-007",
        temperature_c=102.0,
        load_percent=80.0,
        sf6_pressure_bar=6.0,
    )
    r1 = detector.detect(sample)
    r2 = reloaded.detect(sample)
    assert r1.is_anomaly == r2.is_anomaly
    assert r1.raw_decision_score == r2.raw_decision_score
    assert r1.anomaly_type == r2.anomaly_type
