"""
Integration, provenance, audit, and latency benchmark tests for THE SYNERGY BRIDGE
and Predictive FastAPI Router (Sprint 5 Student 4).
"""

import json
import time
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from src.bridge.synergy_bridge import (
    SynergyBridge,
    SynergyCitation,
    build_diagnostic_prompt,
)
from src.main import app
from src.models.anomaly_detector import (
    AnomalyDetectionResult,
    AnomalyType,
    IsolationForestAnomalyDetector,
    TelemetryPoint,
)
from src.vector_store import get_vector_store


def _make_warm_bridge(tmp_path: Path) -> SynergyBridge:
    vstore = get_vector_store()
    if vstore.count() == 0:
        pytest.skip("ChromaDB OEM manual collection is empty.")
    detector = IsolationForestAnomalyDetector()
    detector.fit()
    detector.calibrate()
    bridge = SynergyBridge(
        detector=detector,
        vector_store=vstore,
        audit_log_path=tmp_path / "synergy_audit.jsonl",
    )
    # Prime embedder + hybrid index once before SLA timing assertions
    bridge.vector_store.embedder.embed_query("transformer oil temperature warmup")
    return bridge


def test_prompt_constructor_injects_anomalous_telemetry_and_manual_context():
    anomaly = AnomalyDetectionResult(
        asset_id="AST-TRF-001",
        asset_type="Transformer",
        manufacturer="ABB",
        substation_id=1,
        is_anomaly=True,
        anomaly_type=AnomalyType.THERMAL_BUILDUP,
        severity="CRITICAL",
        anomaly_score=0.94,
        raw_decision_score=-0.18,
        decision_threshold=-0.02,
        contributing_features=["temperature_c"],
        feature_deviations={"temperature_c_z": 4.9, "load_percent_z": 0.4, "sf6_pressure_bar_z": 0.0},
        telemetry={"temperature_c": 102.4, "load_percent": 76.0, "sf6_pressure_bar": 6.0},
        inference_latency_ms=3.1,
    )
    cit = SynergyCitation(
        document_name="ABB_DIST_TRAFO_01_distribution-transformer-installation-manual.pdf",
        manual_id="ABB_DIST_TRAFO_01",
        manufacturer="ABB",
        asset_type="transformer",
        page_num=30,
        similarity_score=0.84,
        verified=True,
        excerpt="Check that the temperature rise is within limit; investigate abnormal temperature rise trip.",
    )

    prompt = build_diagnostic_prompt(anomaly, [cit], output_language="en")
    assert "AST-TRF-001" in prompt
    assert "102.4" in prompt
    assert "thermal_buildup" in prompt
    assert "CRITICAL" in prompt
    assert "ABB_DIST_TRAFO_01_distribution-transformer-installation-manual.pdf" in prompt
    assert "Page: 30" in prompt


def test_synergy_bridge_returns_verified_document_and_page_for_every_anomaly_type(tmp_path):
    bridge = _make_warm_bridge(tmp_path)

    # 1. Normal telemetry does NOT trigger RAG or audit logging
    normal_res = bridge.process_telemetry(
        TelemetryPoint(
            asset_id="AST-TRF-001",
            asset_type="Transformer",
            manufacturer="ABB",
            temperature_c=52.0,
            load_percent=62.0,
            sf6_pressure_bar=6.05,
        )
    )
    assert normal_res.is_anomaly is False
    assert normal_res.triggered_rag is False
    assert normal_res.citations == []
    assert normal_res.logged_to_audit is False

    # 2. All three primary electrical anomaly archetypes must produce verified doc + page citations
    cases = [
        (
            TelemetryPoint(
                asset_id="AST-TRF-001",
                asset_type="Transformer",
                manufacturer="ABB",
                substation_id=1,
                temperature_c=103.5,
                load_percent=75.0,
                sf6_pressure_bar=6.0,
            ),
            AnomalyType.THERMAL_BUILDUP,
            "ABB_DIST_TRAFO_01_distribution-transformer-installation-manual.pdf",
        ),
        (
            TelemetryPoint(
                asset_id="AST-TRF-001",
                asset_type="Transformer",
                manufacturer="ABB",
                substation_id=1,
                temperature_c=74.0,
                load_percent=136.0,
                sf6_pressure_bar=6.0,
            ),
            AnomalyType.OVERCURRENT_TRIP,
            "ABB_DIST_TRAFO_01_distribution-transformer-installation-manual.pdf",
        ),
        (
            TelemetryPoint(
                asset_id="AST-SWT-004",
                asset_type="Switchgear",
                manufacturer="Siemens",
                substation_id=1,
                temperature_c=48.0,
                load_percent=58.0,
                sf6_pressure_bar=3.2,
            ),
            AnomalyType.SF6_PRESSURE_DROP,
            "861-96019-en-07-11-17.pdf",
        ),
    ]

    for pt, expected_type, expected_doc in cases:
        res = bridge.process_telemetry(pt, top_k=3)
        assert res.is_anomaly is True
        assert res.triggered_rag is True
        assert res.anomaly.anomaly_type == expected_type
        assert len(res.citations) >= 1, f"Missing citations for {expected_type}"
        assert len(res.troubleshooting_steps) >= 1
        assert res.diagnostic_prompt is not None and pt.asset_id in res.diagnostic_prompt
        assert res.logged_to_audit is True

        # Strictly verify EVERY returned document_name and page_num against ProvenanceTracker
        for cit in res.citations:
            assert cit.verified is True
            assert cit.document_name
            assert cit.page_num >= 1
            ok, reason = bridge.provenance_tracker.verify_page(
                filename=cit.document_name,
                page_num=cit.page_num,
                manual_id=cit.manual_id,
            )
            assert ok, f"Provenance verification failed: {reason}"

        assert res.citations[0].document_name == expected_doc


def test_synergy_bridge_end_to_end_latency_strictly_under_1_5_seconds(tmp_path):
    bridge = _make_warm_bridge(tmp_path)

    # Single warm run to ensure ChromaDB HNSW & BM25 indexes are resident in RAM
    bridge.process_telemetry(
        TelemetryPoint(
            asset_id="AST-WARMUP",
            temperature_c=101.0,
            load_percent=75.0,
            sf6_pressure_bar=6.0,
        )
    )

    test_spikes = [
        TelemetryPoint(
            asset_id="AST-TRF-001",
            asset_type="Transformer",
            manufacturer="ABB",
            temperature_c=106.2,
            load_percent=78.0,
            sf6_pressure_bar=6.0,
        ),
        TelemetryPoint(
            asset_id="AST-TRF-001",
            asset_type="Transformer",
            manufacturer="ABB",
            temperature_c=72.0,
            load_percent=142.0,
            sf6_pressure_bar=6.0,
        ),
        TelemetryPoint(
            asset_id="AST-SWT-004",
            asset_type="Switchgear",
            manufacturer="Siemens",
            temperature_c=47.0,
            load_percent=56.0,
            sf6_pressure_bar=3.1,
        ),
    ]

    for spike in test_spikes:
        t0 = time.perf_counter()
        res = bridge.process_telemetry(spike, top_k=3)
        wall_ms = (time.perf_counter() - t0) * 1000.0
        assert res.is_anomaly is True
        assert len(res.citations) >= 1
        assert res.inference_latency_ms < 20.0
        assert res.total_latency_ms < 1500.0, (
            f"Synergy Bridge total_latency_ms={res.total_latency_ms:.1f}ms exceeded 1500ms SLA"
        )
        assert wall_ms < 1500.0, f"Measured wall latency={wall_ms:.1f}ms exceeded 1500ms SLA"


def test_synergy_bridge_audit_and_observability_logging(tmp_path):
    audit_file = tmp_path / "synergy_audit.jsonl"
    bridge = _make_warm_bridge(tmp_path)

    res = bridge.process_telemetry(
        TelemetryPoint(
            asset_id="AST-AUDIT-99",
            asset_type="Switchgear",
            manufacturer="Siemens",
            substation_id=2,
            temperature_c=49.0,
            load_percent=55.0,
            sf6_pressure_bar=3.0,
        )
    )
    assert res.logged_to_audit is True

    # 1. Verify in-memory audit ring buffer
    logs = bridge.get_audit_logs(asset_id="AST-AUDIT-99")
    assert len(logs) == 1
    assert logs[0].event_id == res.event_id
    assert logs[0].anomaly_type == AnomalyType.SF6_PRESSURE_DROP.value
    assert len(logs[0].verified_citations) >= 1
    assert logs[0].verified_citations[0]["page_num"] >= 1

    # 2. Verify persistent JSONL audit trail
    assert audit_file.is_file()
    lines = [json.loads(line) for line in audit_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines) == 1
    assert lines[0]["asset_id"] == "AST-AUDIT-99"
    assert lines[0]["verified_citations"][0]["document_name"] == "861-96019-en-07-11-17.pdf"


def test_predictive_fastapi_router_endpoints():
    vstore = get_vector_store()
    if vstore.count() == 0:
        pytest.skip("ChromaDB OEM manual collection is empty.")

    with TestClient(app) as client:
        # 1. GET /predictive/model/status
        st = client.get("/predictive/model/status")
        assert st.status_code == 200
        st_data = st.json()
        assert st_data["is_trained"] is True
        assert st_data["calibration"]["f1_score"] >= 0.90

        # 2. POST /predictive/detect (burst)
        det = client.post(
            "/predictive/detect",
            json={
                "readings": [
                    {"asset_id": "AST-TRF-001", "temperature_c": 52.0, "load_percent": 60.0, "sf6_pressure_bar": 6.0},
                    {"asset_id": "AST-TRF-001", "temperature_c": 105.0, "load_percent": 75.0, "sf6_pressure_bar": 6.0},
                ]
            },
        )
        assert det.status_code == 200
        det_data = det.json()
        assert det_data["total_evaluated"] == 2
        assert det_data["anomalies_detected"] == 1
        assert det_data["burst_inference_ms"] < 20.0

        # 3. POST /api/v1/predictive/synergy (versioned alias)
        syn = client.post(
            "/api/v1/predictive/synergy",
            json={
                "telemetry": {
                    "asset_id": "AST-TRF-001",
                    "asset_type": "Transformer",
                    "manufacturer": "ABB",
                    "temperature_c": 104.0,
                    "load_percent": 76.0,
                    "sf6_pressure_bar": 6.0,
                },
                "top_k": 3,
                "language": "en",
            },
        )
        assert syn.status_code == 200
        syn_data = syn.json()
        assert syn_data["is_anomaly"] is True
        assert syn_data["triggered_rag"] is True
        assert len(syn_data["citations"]) >= 1
        assert syn_data["citations"][0]["document_name"]
        assert syn_data["citations"][0]["page_num"] >= 1
        assert syn_data["total_latency_ms"] < 1500.0

        # 4. GET /predictive/audit reflects the Synergy event
        aud = client.get("/predictive/audit?asset_id=AST-TRF-001")
        assert aud.status_code == 200
        assert aud.json()["total"] >= 1
