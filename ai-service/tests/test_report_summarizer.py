"""
Sprint 7 — Student 4: Automated Inspection Report Summarizer Evaluation Test Suite.

Validates every specification requirement and constraint:
  1. 3-paragraph executive substation health summary structure
  2. Strict grounding in retrieved 30-day asset logs and verbatim OEM manual citations
  3. Detected Isolation Forest anomalies & repeated SCADA threshold breaches
  4. Outage & MTTR statistics (asset 30-day MTTR vs benchmark MTTR)
  5. Structured Markdown output + on-demand valid A4 PDF brief via `POST /agents/summarize-asset`
  6. Token budget compaction & hard <3.5-second latency SLA (including slow-LLM timeout fallback)
  7. Graceful handling of sparse and zero-event asset histories
  8. LangChain LCEL prompt chain invocation with mocked LLM provider
  9. AssetDataFetcher HTTP integration with Backend API
 10. End-to-end Backend proxy `POST /api/v1/ai/assistant/summarize-asset/{asset_id}` (RBAC, tenant scope, AuditLog)
"""
from __future__ import annotations

import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

AI_SERVICE_DIR = Path(__file__).resolve().parent.parent
ROOT_DIR = AI_SERVICE_DIR.parent
for p in (str(AI_SERVICE_DIR), str(ROOT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from src.agents.report_summarizer import (  # noqa: E402
    AssetDataFetcher,
    ReportSummarizerAgent,
    render_inspection_brief_pdf,
)
from src.embeddings.embedder import DocumentChunk, MockEmbedder  # noqa: E402
from src.models.anomaly_detector import get_anomaly_detector  # noqa: E402
from src.prompts.summary_templates import (  # noqa: E402
    EXECUTIVE_SUMMARY_PROMPT,
    estimate_tokens,
    parse_three_paragraph_output,
    truncate_to_token_budget,
)
from src.rag.llm_router import LLMRouter  # noqa: E402
from src.rag.multi_provider_fallback import (  # noqa: E402
    BaseLLMProvider,
    MultiProviderFallbackHandler,
    ProviderResponse,
)
from src.routes.summary import summary_router  # noqa: E402
from src.schemas.summary import (  # noqa: E402
    OutageRecordInput,
    SummarizeAssetRequest,
    TechnicianWorkLogInput,
    TelemetryRecordInput,
    ThresholdBreachInput,
)
from src.vector_store import VectorStoreManager  # noqa: E402


class _MockSuccessLLMProvider(BaseLLMProvider):
    name = "mock_gemini"

    def is_configured(self) -> bool:
        return True

    def generate(
        self,
        prompt: str,
        *,
        max_tokens: int = 500,
        timeout_seconds: float = 2.0,
        citations: Any = None,
    ) -> ProviderResponse:
        text = (
            "[PARAGRAPH_1]\n"
            "Over the last 30 days, Main Power Transformer T1 (TR-CAI-001) recorded 40 telemetry readings "
            "with elevated top-oil temperature averaging 81.4°C (peak 92.5°C) and load averaging 87.2%.\n\n"
            "[PARAGRAPH_2]\n"
            "Isolation Forest screening detected thermal anomalies alongside repeated HIGH_OIL_TEMP breaches (6x) "
            "and 2 outage events averaging 95.0 min MTTR; technician work log WO-2026-101 noted cooling fan capacitor wear.\n\n"
            "[PARAGRAPH_3]\n"
            "Per [Document: Raychem_Transformer_OM.pdf, Page: 30], inspect the Buchholz relay, check cooling fan circuits, "
            "and verify insulating oil dielectric BDV >= 50 kV before returning the unit to full continuous load."
        )
        return ProviderResponse(
            text=text,
            provider=self.name,
            model="gemini-test-lite",
            latency_ms=18.5,
            prompt_tokens=estimate_tokens(prompt),
            completion_tokens=estimate_tokens(text),
        )


class _SlowTimeoutLLMProvider(BaseLLMProvider):
    name = "slow_provider"

    def is_configured(self) -> bool:
        return True

    def generate(
        self,
        prompt: str,
        *,
        max_tokens: int = 500,
        timeout_seconds: float = 1.0,
        citations: Any = None,
    ) -> ProviderResponse:
        time.sleep(2.5)
        return ProviderResponse(text="too late", provider=self.name, model="slow", latency_ms=2500.0)


@pytest.fixture(scope="function")
def seeded_vector_store(tmp_path: Path):
    vstore = VectorStoreManager(
        persist_directory=str(tmp_path / "chroma_summary"),
        collection_name="test_summary_manuals",
        embedder=MockEmbedder(dimension=384),
    )
    chunks = [
        DocumentChunk(
            chunk_id="RAYCHEM_OM_01_p30_c0",
            manual_id="RAYCHEM_OM_01",
            asset_type="transformer",
            manufacturer="Raychem RPG",
            document_name="Raychem_Transformer_OM.pdf",
            page_num=30,
            chunk_index=0,
            chunk_text=(
                "Section 6 Recommended Maintenance Schedule for Transformer: "
                "Check oil temperature indicator (OTI), winding temperature indicator (WTI), "
                "and ONAF cooling fans daily. If top-oil temperature exceeds 85 C, inspect radiator valves, "
                "verify fan motor relays, and sample insulating oil for BDV test (>= 50 kV rms)."
            ),
            metadata={
                "content_manufacturer": "Raychem RPG",
                "printed_page": 29,
                "section_title": "6 RECOMMENDED MAINTENANCE SCHEDULE",
            },
        ),
        DocumentChunk(
            chunk_id="RAYCHEM_OM_01_p18_c0",
            manual_id="RAYCHEM_OM_01",
            asset_type="transformer",
            manufacturer="Raychem RPG",
            document_name="Raychem_Transformer_OM.pdf",
            page_num=18,
            chunk_index=0,
            chunk_text=(
                "Section 3.09 Buchholz Relay Maintenance: When Buchholz gas alarm triggers, "
                "collect gas sample from petcock valve, check for combustible gas indicating internal arcing, "
                "and inspect conservator oil level gauge."
            ),
            metadata={
                "content_manufacturer": "Raychem RPG",
                "printed_page": 17,
                "section_title": "3.09 BUCHHOLZ RELAY",
            },
        ),
    ]
    vstore.add_chunks(chunks)
    return vstore


def _sample_rich_request() -> SummarizeAssetRequest:
    now = datetime.now(timezone.utc)
    telemetry: List[TelemetryRecordInput] = []
    for i in range(30):
        # Mix normal readings with thermal/overload spikes
        is_hot = i >= 22
        telemetry.append(
            TelemetryRecordInput(
                timestamp=now - timedelta(days=29 - i),
                temperature_c=91.5 if is_hot else 56.0 + (i % 5),
                load_percent=95.0 if is_hot else 64.0 + (i % 6),
                sf6_pressure_bar=6.05,
                voltage_rms=231.0,
                current_a=410.0,
                frequency_hz=50.0,
                health_score=62.0 if is_hot else 88.0,
                failure_probability=0.68 if is_hot else 0.14,
            )
        )
    breaches = [
        ThresholdBreachInput(
            rule_code="HIGH_OIL_TEMP",
            severity="CRITICAL",
            metric_name="temperature_c",
            metric_value=89.5 + i,
            threshold=85.0,
            title="Critical Transformer Oil Temperature",
            triggered_at=now - timedelta(days=i),
        )
        for i in range(4)
    ] + [
        ThresholdBreachInput(
            rule_code="HIGH_LOAD",
            severity="WARNING",
            metric_name="load_percent",
            metric_value=93.0,
            threshold=85.0,
            title="Sustained High Load",
            triggered_at=now - timedelta(days=1),
        )
        for _ in range(3)
    ]
    outages = [
        OutageRecordInput(
            outage_id="OUT-001",
            started_at=now - timedelta(days=12, minutes=110),
            restored_at=now - timedelta(days=12),
            duration_minutes=110.0,
            outage_cause="Cooling Fan Fault",
            customers_affected=420,
        ),
        OutageRecordInput(
            outage_id="OUT-002",
            started_at=now - timedelta(days=4, minutes=80),
            restored_at=now - timedelta(days=4),
            duration_minutes=80.0,
            outage_cause="Cooling Fan Fault",
            customers_affected=310,
        ),
    ]
    work_logs = [
        TechnicianWorkLogInput(
            work_order_id=101,
            work_order_number="WO-2026-101",
            title="Inspect ONAF Cooling Fan Bank #2",
            status="Completed",
            priority="High",
            technician_name="Eng. Mahmoud",
            outage_cause="Cooling Fan Fault",
            resolution_notes="Replaced degraded start capacitor on fan bank #2 and cleaned radiator fins.",
            created_at=now - timedelta(days=4),
            completed_at=now - timedelta(days=4) + timedelta(minutes=80),
        )
    ]
    return SummarizeAssetRequest(
        asset_id="TR-CAI-001",
        asset_pk=1,
        asset_name="Main Power Transformer T1",
        asset_type="Transformer",
        manufacturer="Raychem RPG",
        model_number="RPG-25MVA-33kV",
        substation_name="Cairo North Primary (SUB-CAI-01)",
        linked_manual_id="RAYCHEM_OM_01",
        window_days=30,
        telemetry_history=telemetry,
        threshold_breaches=breaches,
        outage_records=outages,
        work_logs=work_logs,
        use_llm=False,
    )


# ==============================================================================
# 1. Evaluation Tests: Grounding, Structure, Metrics, Anomalies, MTTR, Citations
# ==============================================================================

def test_01_grounded_three_paragraph_summary_and_structured_markdown(seeded_vector_store):
    agent = ReportSummarizerAgent(
        vector_store=seeded_vector_store,
        anomaly_detector=get_anomaly_detector(),
    )
    req = _sample_rich_request()
    res = agent.summarize_asset(req)

    # 3 distinct non-empty executive paragraphs
    paras = res.executive_paragraphs.as_list()
    assert len(paras) == 3
    assert all(len(p) >= 40 for p in paras)

    # Exact computed telemetry metrics
    assert res.data_completeness == "complete"
    assert res.key_metrics.reading_count == 30
    assert res.key_metrics.max_temperature_c == 91.5
    assert res.key_metrics.max_load_percent == 95.0

    # Isolation Forest anomalies & repeated breaches surfaced
    assert res.anomalies.anomaly_count >= 1
    repeated_codes = {b.rule_code for b in res.repeated_breaches if b.repeated}
    assert "HIGH_OIL_TEMP" in repeated_codes
    assert "HIGH_LOAD" in repeated_codes

    # Outage MTTR stats computed accurately (mean of 110 & 80 = 95.0 min)
    assert res.mttr_stats.outage_count == 2
    assert res.mttr_stats.asset_mttr_minutes == 95.0
    assert res.mttr_stats.total_customers_affected == 730
    assert res.mttr_stats.dominant_outage_cause == "Cooling Fan Fault"
    assert res.mttr_stats.benchmark_mttr_minutes is not None

    # Verbatim OEM manual citations retrieved & grounded
    assert len(res.verbatim_references) >= 1
    assert any(r.document_name == "Raychem_Transformer_OM.pdf" for r in res.verbatim_references)
    assert any(r.page_num == 30 and r.printed_page == 29 for r in res.verbatim_references)
    assert res.grounding_verified is True

    # Structured Markdown contains all required sections
    md = res.markdown_report
    for heading in (
        "## Executive Health Summary",
        "## Key Metric Summary (30-Day Telemetry)",
        "## Detected Anomalies & Repeated Threshold Breaches",
        "## Outage & MTTR Statistics",
        "## Technician Work Logs",
        "## Recommended OEM Scheduled Maintenance Actions",
        "## Verbatim OEM Manual References",
    ):
        assert heading in md
    assert "Raychem_Transformer_OM.pdf" in md
    assert "95.00 min" in md
    assert "WO-2026-101" in md

    # Completed well within 3.5s SLA
    assert res.within_latency_sla is True
    assert res.generation_ms < 3500.0


def test_02_langchain_lcel_llm_chain_invocation_and_parser(seeded_vector_store):
    router = LLMRouter(
        fallback_handler=MultiProviderFallbackHandler(providers=[_MockSuccessLLMProvider()]),
        cache_enabled=False,
    )
    agent = ReportSummarizerAgent(
        vector_store=seeded_vector_store,
        anomaly_detector=get_anomaly_detector(),
        llm_router=router,
    )
    req = _sample_rich_request()
    req.use_llm = True
    res = agent.summarize_asset(req)

    assert res.synthesis_mode == "llm_chain"
    assert res.provider_used == "mock_gemini"
    assert "WO-2026-101" in res.executive_paragraphs.paragraph_2_anomalies_and_breaches
    assert "Raychem_Transformer_OM.pdf" in res.executive_paragraphs.paragraph_3_oem_maintenance_actions
    assert res.within_latency_sla is True
    assert res.generation_ms < 3500.0


def test_03_sparse_and_empty_asset_data_handled_gracefully(seeded_vector_store):
    agent = ReportSummarizerAgent(
        vector_store=seeded_vector_store,
        anomaly_detector=get_anomaly_detector(),
    )

    # Case A: completely empty asset history (0 readings, 0 outages, 0 work logs)
    empty_req = SummarizeAssetRequest(
        asset_id="NEW-TR-999",
        asset_name="Newly Commissioned Transformer",
        asset_type="Transformer",
        manufacturer="Raychem RPG",
        telemetry_history=[],
        outage_records=[],
        work_logs=[],
        threshold_breaches=[],
        use_llm=False,
    )
    empty_res = agent.summarize_asset(empty_req)
    assert empty_res.data_completeness == "empty"
    assert empty_res.sparse_data_notice is not None
    assert empty_res.key_metrics.reading_count == 0
    assert empty_res.anomalies.anomaly_count == 0
    assert len(empty_res.executive_paragraphs.as_list()) == 3
    assert "0 telemetry readings" in empty_res.executive_paragraphs.paragraph_1_operational_health

    # Case B: sparse asset (only 2 telemetry readings, no work logs)
    sparse_req = SummarizeAssetRequest(
        asset_id="SPARSE-SW-02",
        asset_type="Switch",
        manufacturer="Siemens",
        telemetry_history=[
            TelemetryRecordInput(temperature_c=42.0, load_percent=35.0, sf6_pressure_bar=6.1),
            TelemetryRecordInput(temperature_c=43.5, load_percent=38.0, sf6_pressure_bar=6.08),
        ],
        outage_records=[],
        work_logs=[],
        threshold_breaches=[],
        use_llm=False,
    )
    sparse_res = agent.summarize_asset(sparse_req)
    assert sparse_res.data_completeness == "sparse"
    assert sparse_res.sparse_data_notice is not None
    assert "Sparse operational data" in sparse_res.markdown_report
    assert sparse_res.within_latency_sla is True


def test_04_token_budget_and_hard_3_5s_latency_sla_under_slow_llm(seeded_vector_store):
    # Verify token truncation helper strictly bounds huge logs
    long_text = " ".join(f"log_entry_{i}_temperature_88C" for i in range(500))
    trimmed = truncate_to_token_budget(long_text, max_tokens=100)
    assert estimate_tokens(trimmed) <= 105

    # Verify slow LLM (>2.5s) is cut off inside the hard latency deadline and falls back cleanly
    slow_router = LLMRouter(
        fallback_handler=MultiProviderFallbackHandler(providers=[_SlowTimeoutLLMProvider()]),
        cache_enabled=False,
    )
    agent = ReportSummarizerAgent(
        vector_store=seeded_vector_store,
        anomaly_detector=get_anomaly_detector(),
        llm_router=slow_router,
    )
    req = _sample_rich_request()
    req.use_llm = True
    req.max_latency_seconds = 1.2

    t0 = time.perf_counter()
    res = agent.summarize_asset(req)
    wall_s = time.perf_counter() - t0

    assert res.synthesis_mode == "deterministic_grounded"
    assert wall_s < 3.5
    assert res.generation_ms < 3500.0
    assert len(res.executive_paragraphs.as_list()) == 3


def test_05_asset_data_fetcher_retrieves_from_backend_api(seeded_vector_store):
    now = datetime.now(timezone.utc)

    def _mock_backend(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/telemetry/history":
            return httpx.Response(
                200,
                json=[
                    {
                        "recorded_at": (now - timedelta(days=i)).isoformat(),
                        "temperature_c": 60.0 + i,
                        "load_percent": 70.0,
                        "sf6_pressure_bar": 6.0,
                        "health_score": 82.0,
                    }
                    for i in range(6)
                ],
            )
        if request.url.path == "/telemetry/alerts":
            return httpx.Response(
                200,
                json=[
                    {
                        "asset_code": "TR-CAI-001",
                        "rule_code": "HIGH_LOAD",
                        "severity": "WARNING",
                        "metric_name": "load_percent",
                        "metric_value": 89.0,
                        "title": "Sustained High Load",
                        "triggered_at": now.isoformat(),
                    }
                ],
            )
        if request.url.path == "/work-orders":
            return httpx.Response(
                200,
                json=[
                    {
                        "id": 7,
                        "work_order_number": "WO-007",
                        "equipment_id": "TR-CAI-001",
                        "title": "Thermographic Scan",
                        "status": "Completed",
                        "priority": "Medium",
                        "resolution_notes": "Hotspot on LV bushing C tightened.",
                        "created_at": (now - timedelta(days=2)).isoformat(),
                        "completed_at": (now - timedelta(days=2) + timedelta(minutes=45)).isoformat(),
                    }
                ],
            )
        return httpx.Response(404)

    fetcher = AssetDataFetcher(
        backend_url="http://backend.test:8000",
        http_client=httpx.Client(transport=httpx.MockTransport(_mock_backend)),
    )
    agent = ReportSummarizerAgent(
        vector_store=seeded_vector_store,
        anomaly_detector=get_anomaly_detector(),
        data_fetcher=fetcher,
    )
    # Pass ONLY asset_id (no inline telemetry/work_logs) -> agent fetches automatically
    res = agent.summarize_asset(
        SummarizeAssetRequest(asset_id="TR-CAI-001", asset_type="Transformer", use_llm=False),
        auth_header="Bearer test-jwt",
    )
    assert res.key_metrics.reading_count == 6
    assert res.work_logs_analyzed == 1
    assert any(b.rule_code == "HIGH_LOAD" for b in res.repeated_breaches)
    assert "Thermographic Scan" in res.markdown_report


def test_06_api_endpoint_returns_json_markdown_and_valid_pdf(seeded_vector_store, monkeypatch):
    agent = ReportSummarizerAgent(
        vector_store=seeded_vector_store,
        anomaly_detector=get_anomaly_detector(),
    )
    monkeypatch.setattr("src.routes.summary.get_report_summarizer", lambda: agent)

    mini_app = FastAPI()
    mini_app.include_router(summary_router)
    client = TestClient(mini_app)

    payload = _sample_rich_request().model_dump(mode="json")

    # 1. JSON format
    r_json = client.post("/agents/summarize-asset", json=payload)
    assert r_json.status_code == 200
    data = r_json.json()
    assert data["asset_id"] == "TR-CAI-001"
    assert data["within_latency_sla"] is True
    assert "# Executive Asset Inspection Brief" in data["markdown_report"]

    # 2. Markdown download format
    r_md = client.post("/agents/summarize-asset?format=markdown", json=payload)
    assert r_md.status_code == 200
    assert r_md.headers["content-type"].startswith("text/markdown")
    assert "## Verbatim OEM Manual References" in r_md.text

    # 3. PDF download format
    r_pdf = client.post("/agents/summarize-asset?format=pdf", json=payload)
    assert r_pdf.status_code == 200
    assert r_pdf.headers["content-type"] == "application/pdf"
    assert r_pdf.content.startswith(b"%PDF")
    assert len(r_pdf.content) > 2000


def test_07_backend_proxy_endpoint_rbac_tenant_isolation_and_audit(seeded_vector_store, monkeypatch):
    import geoalchemy2.admin.dialects.sqlite as sqlite_admin
    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    sqlite_admin.after_create = lambda *args, **kwargs: None
    sqlite_admin.before_drop = lambda *args, **kwargs: None

    from backend.src.database import Base, get_db
    from backend.src.helpers.auth import create_access_token, hash_password
    from backend.src.main import app as backend_app
    from backend.src.models import (
        Asset,
        AssetStatus,
        AssetType,
        AuditLog,
        Role,
        Substation,
        TelemetryReading,
        User,
        WorkOrder,
        WorkOrderPriority,
        WorkOrderStatus,
    )
    from backend.src.routes.ai_assistant import get_ai_proxy_service
    from backend.src.services.ai_proxy_service import AIProxyService

    monkeypatch.setattr("backend.src.helpers.auth.is_token_blacklisted", lambda token: False)

    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _spatial(conn, _rec):
        conn.create_function("GeomFromEWKT", 1, lambda x: x)
        conn.create_function("AsEWKB", 1, lambda x: x)
        conn.create_function("ST_AsBinary", 1, lambda x: x)

    Base.metadata.create_all(bind=engine)
    db = sessionmaker(autocommit=False, autoflush=False, bind=engine)()

    r_eng = Role(name="Engineer", description="Eng")
    r_viewer = Role(name="Viewer", description="Viewer")
    db.add_all([r_eng, r_viewer])
    db.commit()

    sub1 = Substation(id=1, name="Cairo North", code="SUB-CAI-01", location="30,31", voltage_level_kv=220.0, status="OPERATIONAL")
    sub2 = Substation(id=2, name="Alex West", code="SUB-ALX-02", location="31,29", voltage_level_kv=132.0, status="OPERATIONAL")
    db.add_all([sub1, sub2])
    db.commit()

    eng1 = User(email="eng1.sum@gridguard.io", hashed_password=hash_password("Pass123!"), full_name="Eng 1", role_id=r_eng.id, substation_id=sub1.id, is_active=True)
    viewer = User(email="view.sum@gridguard.io", hashed_password=hash_password("Pass123!"), full_name="Viewer", role_id=r_viewer.id, is_active=True)
    db.add_all([eng1, viewer])
    db.commit()

    a1 = Asset(id=1, asset_id="TR-CAI-001", name="Cairo Trafo", asset_type=AssetType.TRANSFORMER.value, manufacturer="Raychem RPG", status=AssetStatus.ACTIVE.value, substation_id=sub1.id, linked_manual_id="RAYCHEM_OM_01")
    a2 = Asset(id=2, asset_id="TR-ALX-002", name="Alex Trafo", asset_type=AssetType.TRANSFORMER.value, manufacturer="ABB", status=AssetStatus.ACTIVE.value, substation_id=sub2.id)
    db.add_all([a1, a2])
    db.commit()

    now = datetime.now(timezone.utc)
    for i in range(6):
        db.add(TelemetryReading(asset_code=a1.asset_id, asset_pk=a1.id, substation_id=sub1.id, asset_type="Transformer", temperature_c=72.0 + i * 3, load_percent=82.0 + i * 2, health_score=78.0, source="esp32_http", recorded_at=now - timedelta(days=i)))
    db.add(WorkOrder(title="Oil Sample Check", substation_id=sub1.id, equipment_id=a1.asset_id, asset_id=a1.id, status=WorkOrderStatus.COMPLETED.value, priority=WorkOrderPriority.MEDIUM.value, resolution_notes="BDV measured 56 kV.", created_by_id=eng1.id, created_at=now - timedelta(days=3), completed_at=now - timedelta(days=3) + timedelta(minutes=60)))
    db.commit()

    # Wire real ai-service summarizer over in-process ASGI MockTransport
    agent = ReportSummarizerAgent(vector_store=seeded_vector_store, anomaly_detector=get_anomaly_detector())
    monkeypatch.setattr("src.routes.summary.get_report_summarizer", lambda: agent)
    ai_mini = FastAPI()
    ai_mini.include_router(summary_router)
    ai_tc = TestClient(ai_mini)

    def _transport(request: httpx.Request) -> httpx.Response:
        q = f"?{request.url.query.decode()}" if request.url.query else ""
        r = ai_tc.post(f"{request.url.path}{q}", content=request.content, headers={"content-type": "application/json"})
        return httpx.Response(status_code=r.status_code, content=r.content, headers=dict(r.headers))

    proxy = AIProxyService(ai_service_url="http://ai.test:8001", http_client=httpx.AsyncClient(transport=httpx.MockTransport(_transport)))
    backend_app.dependency_overrides[get_db] = lambda: (yield db)
    backend_app.dependency_overrides[get_ai_proxy_service] = lambda: proxy

    client = TestClient(backend_app)
    eng_hdr = {"Authorization": f"Bearer {create_access_token({'sub': eng1.email, 'role': 'Engineer'})}"}
    view_hdr = {"Authorization": f"Bearer {create_access_token({'sub': viewer.email, 'role': 'Viewer'})}"}

    try:
        # Viewer forbidden (403)
        assert client.post(f"/api/v1/ai/assistant/summarize-asset/{a1.id}", headers=view_hdr).status_code == 403
        # Cross-substation asset forbidden (403)
        assert client.post(f"/api/v1/ai/assistant/summarize-asset/{a2.id}", headers=eng_hdr).status_code == 403

        # Own substation PDF brief succeeds + writes AuditLog
        r_pdf = client.post(f"/api/v1/ai/assistant/summarize-asset/{a1.id}?format=pdf", headers=eng_hdr)
        assert r_pdf.status_code == 200
        assert r_pdf.headers["content-type"] == "application/pdf"
        assert r_pdf.content.startswith(b"%PDF")

        audit = db.query(AuditLog).filter(AuditLog.action_type == "ASSET_INSPECTION_SUMMARY").first()
        assert audit is not None and audit.asset_id == a1.id and audit.user_id == eng1.id
    finally:
        backend_app.dependency_overrides.clear()
        db.close()
        Base.metadata.drop_all(bind=engine)
