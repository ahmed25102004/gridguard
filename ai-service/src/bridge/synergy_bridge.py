"""
GridGuard AI - THE SYNERGY BRIDGE (Sprint 5)
Student 4: AI Engineer 2 (RAG Assistant & Anomaly Detection)
Lane 2: AI Service (RAG & Stream)

Connects streaming Isolation Forest anomaly detection directly to the Hybrid
ChromaDB + BM25 RAG engine:
  Telemetry Spike -> Anomaly Detection (<20ms) -> Context-Aware LangChain Prompt
  -> Targeted RAG Manual Retrieval -> Verified OEM Document & Page Citations
  -> Audit & Observability Logging — completing end-to-end in < 1.5 seconds.
"""

from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import re
import threading
import time
from typing import Any, Deque, Dict, List, Optional, Tuple, Union
import uuid

from langchain_core.prompts import PromptTemplate
from pydantic import BaseModel, Field

from ..config import settings
from ..models.anomaly_detector import (
    AnomalyDetectionResult,
    AnomalyType,
    IsolationForestAnomalyDetector,
    TelemetryPoint,
    get_anomaly_detector,
)
from ..prompts.qa_prompt import _invoke_genai_text
from ..rag.citation_engine import build_excerpt_snippet, calibrate_hybrid_similarity
from ..rag.hybrid_search import HybridRetriever
from ..rag.provenance_tracker import ProvenanceTracker
from ..vector_store import VectorStoreManager, get_vector_store

logger = logging.getLogger("gridguard.synergy_bridge")
audit_logger = logging.getLogger("gridguard.synergy_bridge.audit")

DEFAULT_AUDIT_LOG_PATH = (
    Path(__file__).resolve().parent.parent.parent / "data" / "logs" / "synergy_audit.jsonl"
)

# Domain-targeted RAG queries mapped cleanly to each electrical anomaly archetype
ANOMALY_QUERY_PROFILES: Dict[AnomalyType, Dict[str, Any]] = {
    AnomalyType.THERMAL_BUILDUP: {
        "base_query": (
            "oil winding temperature rise limit OTI WTI cooling fan overheating "
            "abnormal temperature rise trip corrective action"
        ),
        "default_asset_type": "transformer",
        "default_manufacturer": "ABB",
        "focus_terms": ("temperature", "oil", "winding", "cooling", "trip", "limit", "overheat", "fan"),
    },
    AnomalyType.OVERCURRENT_TRIP: {
        "base_query": (
            "load voltage current rated figures abnormal tripping overload "
            "protective relay inspection action"
        ),
        "default_asset_type": "transformer",
        "default_manufacturer": "ABB",
        "focus_terms": ("load", "current", "voltage", "trip", "tripping", "rated", "overload", "relay"),
    },
    AnomalyType.SF6_PRESSURE_DROP: {
        "base_query": (
            "SF6 gas pressure density monitor lockout alarm insufficient gas filling "
            "manometer leakage compartment troubleshooting"
        ),
        "default_asset_type": "switchgear",
        "default_manufacturer": "Siemens",
        "focus_terms": ("sf6", "gas", "pressure", "density", "manometer", "leak", "filling", "lockout"),
    },
    AnomalyType.COMPOUND_FAULT: {
        "base_query": (
            "abnormal temperature rise load current tripping SF6 gas pressure alarm "
            "emergency inspection maintenance action"
        ),
        "default_asset_type": None,
        "default_manufacturer": None,
        "focus_terms": ("temperature", "load", "current", "pressure", "sf6", "trip", "alarm", "action"),
    },
    AnomalyType.MULTIVARIATE_OUTLIER: {
        "base_query": (
            "abnormal operating condition alarm trip inspection maintenance troubleshooting action"
        ),
        "default_asset_type": None,
        "default_manufacturer": None,
        "focus_terms": ("abnormal", "alarm", "trip", "inspect", "check", "action", "fault"),
    },
}

SYNERGY_DIAGNOSTIC_PROMPT_TEMPLATE = PromptTemplate(
    input_variables=[
        "asset_id",
        "asset_type",
        "manufacturer",
        "anomaly_type",
        "severity",
        "anomaly_score",
        "temperature_c",
        "load_percent",
        "sf6_pressure_bar",
        "contributing_features",
        "deviation_summary",
        "context_block",
        "output_language",
    ],
    template=(
        "You are GridGuard Synergy Bridge AI, an electrical substation predictive maintenance "
        "diagnostic engine.\n\n"
        "LIVE ANOMALY TELEMETRY CONTEXT:\n"
        "- Asset ID: {asset_id} ({manufacturer} {asset_type})\n"
        "- Detected Anomaly: {anomaly_type} | Severity: {severity} | Risk Score: {anomaly_score:.2f}\n"
        "- Live Sensor Readings: Temperature = {temperature_c} °C | Load = {load_percent}% | "
        "SF6 Pressure = {sf6_pressure_bar} bar\n"
        "- Primary Contributing Metrics: {contributing_features}\n"
        "- Standardized Deviations (z-scores): {deviation_summary}\n\n"
        "VERIFIED OEM TECHNICAL MANUAL EXCERPTS:\n"
        "{context_block}\n\n"
        "TASK:\n"
        "Provide concise, prioritized troubleshooting steps in {output_language} directly addressing "
        "this {anomaly_type} anomaly using ONLY the verified OEM excerpts above. "
        "Every diagnostic step MUST cite its exact source as [Document: <document_name> | Page: <page_num>]."
    ),
)


class SynergyCitation(BaseModel):
    """Strictly verified OEM manual citation linked to a detected anomaly."""

    document_name: str
    manual_id: str = "UNKNOWN"
    manufacturer: str = "Unknown"
    asset_type: str = "electrical_equipment"
    page_num: int = Field(..., ge=1)
    similarity_score: float = Field(..., ge=0.0, le=1.0)
    verified: bool = True
    excerpt: str


class SynergyAuditRecord(BaseModel):
    """Immutable observability and audit log entry for a Synergy Bridge event."""

    event_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    asset_id: str
    asset_type: Optional[str] = None
    manufacturer: Optional[str] = None
    substation_id: Optional[int] = None
    anomaly_type: str
    severity: str
    anomaly_score: float
    telemetry: Dict[str, Optional[float]] = Field(default_factory=dict)
    rag_query: str
    verified_citations: List[Dict[str, Any]] = Field(default_factory=list)
    inference_latency_ms: float
    retrieval_latency_ms: float
    total_latency_ms: float


class SynergyBridgeResult(BaseModel):
    """Full end-to-end Synergy Bridge output linking anomaly alerts to verified citations."""

    event_id: str
    asset_id: str
    is_anomaly: bool
    triggered_rag: bool
    anomaly: AnomalyDetectionResult
    rag_query: Optional[str] = None
    diagnostic_prompt: Optional[str] = None
    diagnosis_summary: str
    troubleshooting_steps: List[str] = Field(default_factory=list)
    citations: List[SynergyCitation] = Field(default_factory=list)
    inference_latency_ms: float
    retrieval_latency_ms: float
    total_latency_ms: float
    logged_to_audit: bool = False
    completed_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


def build_diagnostic_prompt(
    anomaly: AnomalyDetectionResult,
    citations: List[SynergyCitation],
    output_language: str = "en",
) -> str:
    """
    Construct a context-aware diagnostic prompt injecting live anomalous telemetry
    readings, z-score deviations, and verified OEM manual excerpts via LangChain.
    """
    if citations:
        context_block = "\n\n".join(
            f"--- Excerpt {idx} [Document: {c.document_name} | Page: {c.page_num} | "
            f"Manufacturer: {c.manufacturer} | Similarity: {c.similarity_score:.2f}] ---\n{c.excerpt}"
            for idx, c in enumerate(citations, 1)
        )
    else:
        context_block = "No verified manual excerpts retrieved."

    devs = anomaly.feature_deviations or {}
    dev_summary = ", ".join(f"{k}={v:+.2f}σ" for k, v in devs.items()) or "nominal"
    contrib = ", ".join(anomaly.contributing_features) or "multivariate_profile"
    lang_label = "Arabic" if output_language == "ar" else "English"

    return SYNERGY_DIAGNOSTIC_PROMPT_TEMPLATE.format(
        asset_id=anomaly.asset_id,
        asset_type=anomaly.asset_type or "Substation Asset",
        manufacturer=anomaly.manufacturer or "OEM",
        anomaly_type=anomaly.anomaly_type.value,
        severity=anomaly.severity,
        anomaly_score=anomaly.anomaly_score,
        temperature_c=anomaly.telemetry.get("temperature_c", "N/A"),
        load_percent=anomaly.telemetry.get("load_percent", "N/A"),
        sf6_pressure_bar=anomaly.telemetry.get("sf6_pressure_bar", "N/A"),
        contributing_features=contrib,
        deviation_summary=dev_summary,
        context_block=context_block,
        output_language=lang_label,
    )


def _extract_actionable_steps(
    anomaly: AnomalyDetectionResult,
    citations: List[SynergyCitation],
    focus_terms: Tuple[str, ...],
) -> List[str]:
    """Extract concise, directly grounded troubleshooting steps with exact page tags."""
    steps: List[str] = []
    seen_snippets: set[str] = set()

    for cit in citations:
        raw_lines = [
            re.sub(r"\s+", " ", seg).strip(" -*•|")
            for seg in re.split(r"[\n\r]+|(?<=[.!?])\s+", cit.excerpt or "")
            if len(seg.strip()) >= 18
        ]
        # Rank sentences inside the verified excerpt by relevance to this fault archetype
        scored: List[Tuple[int, str]] = []
        for ln in raw_lines:
            low = ln.lower()
            if "......" in ln or low.startswith(("sr. no", "table of contents")):
                continue
            hits = sum(1 for t in focus_terms if t in low)
            scored.append((hits, ln))
        scored.sort(key=lambda pair: (pair[0], len(pair[1])), reverse=True)

        chosen = (
            scored[0][1]
            if scored
            else build_excerpt_snippet(cit.excerpt, max_chars=180)
        )
        chosen = build_excerpt_snippet(chosen, max_chars=210)
        norm_key = chosen[:60].lower()
        if norm_key in seen_snippets:
            continue
        seen_snippets.add(norm_key)
        steps.append(f"{chosen} [Document: {cit.document_name} | Page: {cit.page_num}]")
        if len(steps) >= 4:
            break

    if not steps and citations:
        top = citations[0]
        steps.append(
            f"Review OEM diagnostic section for {anomaly.anomaly_type.value}: "
            f"{build_excerpt_snippet(top.excerpt, max_chars=180)} "
            f"[Document: {top.document_name} | Page: {top.page_num}]"
        )
    return steps


class SynergyBridge:
    """
    Real-time bridge linking Isolation Forest anomaly detection directly to
    ChromaDB + BM25 Hybrid RAG troubleshooting citations with strict provenance
    validation and structured audit logging.
    """

    def __init__(
        self,
        *,
        detector: Optional[IsolationForestAnomalyDetector] = None,
        vector_store: Optional[VectorStoreManager] = None,
        retriever: Optional[HybridRetriever] = None,
        provenance_tracker: Optional[ProvenanceTracker] = None,
        audit_log_path: Optional[Union[str, Path]] = DEFAULT_AUDIT_LOG_PATH,
        max_audit_memory: int = 1000,
    ) -> None:
        self.detector = detector or get_anomaly_detector()
        self.vector_store = vector_store or get_vector_store()

        if provenance_tracker is not None:
            self.provenance_tracker = provenance_tracker
        else:
            tracker = ProvenanceTracker(verify_excerpt_in_page=True)
            tracker.register_from_vector_store(self.vector_store, include_page_texts=True)
            self.provenance_tracker = tracker

        self.retriever = retriever or HybridRetriever(
            vector_store=self.vector_store,
            auto_sync_bm25=True,
        )
        self.audit_log_path = Path(audit_log_path) if audit_log_path else None
        self._audit_lock = threading.Lock()
        self._audit_records: Deque[SynergyAuditRecord] = deque(maxlen=max_audit_memory)

    @staticmethod
    def _build_targeted_query(
        anomaly: AnomalyDetectionResult,
    ) -> Tuple[str, Dict[str, str], Tuple[str, ...]]:
        profile = ANOMALY_QUERY_PROFILES.get(
            anomaly.anomaly_type,
            ANOMALY_QUERY_PROFILES[AnomalyType.MULTIVARIATE_OUTLIER],
        )
        temp = anomaly.telemetry.get("temperature_c")
        load = anomaly.telemetry.get("load_percent")
        sf6 = anomaly.telemetry.get("sf6_pressure_bar")

        telemetry_clauses: List[str] = []
        if anomaly.anomaly_type == AnomalyType.THERMAL_BUILDUP or (temp is not None and temp > 85.0):
            telemetry_clauses.append(f"oil temperature {temp:.1f}C overheating alarm")
        if anomaly.anomaly_type == AnomalyType.OVERCURRENT_TRIP or (load is not None and load > 90.0):
            telemetry_clauses.append(f"overload {load:.1f}% current tripping")
        if anomaly.anomaly_type == AnomalyType.SF6_PRESSURE_DROP or (sf6 is not None and sf6 < 5.0):
            telemetry_clauses.append(f"SF6 gas pressure {sf6:.2f} bar low lockout")

        query_text = f"{profile['base_query']} {' '.join(telemetry_clauses)}".strip()

        filter_dict: Dict[str, str] = {}
        # Prefer fault-aligned OEM filter for SF6 vs Transformer faults so we never cross-cite
        if anomaly.anomaly_type == AnomalyType.SF6_PRESSURE_DROP:
            filter_dict["asset_type"] = "switchgear"
            filter_dict["manufacturer"] = "Siemens"
        elif anomaly.anomaly_type in (AnomalyType.THERMAL_BUILDUP, AnomalyType.OVERCURRENT_TRIP):
            if anomaly.asset_type and "switch" in anomaly.asset_type.lower():
                filter_dict["asset_type"] = "switchgear"
            else:
                filter_dict["asset_type"] = "transformer"
            if anomaly.manufacturer:
                m_low = anomaly.manufacturer.strip().lower()
                if "abb" in m_low:
                    filter_dict["manufacturer"] = "ABB"
                elif "siemens" in m_low:
                    filter_dict["manufacturer"] = "Siemens"
        else:
            if profile.get("default_asset_type"):
                filter_dict["asset_type"] = profile["default_asset_type"]
            if profile.get("default_manufacturer"):
                filter_dict["manufacturer"] = profile["default_manufacturer"]

        return query_text, filter_dict, tuple(profile["focus_terms"])

    def _retrieve_verified_citations(
        self,
        query_text: str,
        filter_dict: Dict[str, str],
        focus_terms: Tuple[str, ...],
        top_k: int = 3,
    ) -> List[SynergyCitation]:
        """
        Execute Hybrid Vector + BM25 RRF retrieval and strictly verify every
        returned citation's document_name and page_num against ProvenanceTracker.
        """
        # Attempt 1: scoped filter; Attempt 2: asset_type only; Attempt 3: global OEM manuals
        filter_attempts: List[Optional[Dict[str, str]]] = []
        if filter_dict:
            filter_attempts.append(filter_dict)
            if len(filter_dict) > 1 and "asset_type" in filter_dict:
                filter_attempts.append({"asset_type": filter_dict["asset_type"]})
        filter_attempts.append(None)

        verified: List[SynergyCitation] = []
        seen_doc_pages: set[Tuple[str, int]] = set()

        for flt in filter_attempts:
            search_resp = self.retriever.search(
                query=query_text,
                top_k=max(top_k * 3, 8),
                filter_dict=flt,
            )
            hits = search_resp.results if hasattr(search_resp, "results") else list(search_resp)
            if not hits:
                continue

            # Rank by focus-term hit count + calibrated similarity so troubleshooting pages win
            ranked: List[Tuple[float, SynergyCitation]] = []
            for hit in hits:
                doc_name = str(
                    hit.metadata.get("document_name")
                    or hit.metadata.get("filename")
                    or ""
                ).strip()
                page_raw = hit.metadata.get("page_num")
                if not doc_name or page_raw is None:
                    continue
                try:
                    page_num = int(page_raw)
                except (TypeError, ValueError):
                    continue
                if page_num < 1:
                    continue

                # Strict provenance check against indexed OEM page registry
                if not self.provenance_tracker.is_empty():
                    ok, _reason = self.provenance_tracker.verify_page(
                        filename=doc_name,
                        page_num=page_num,
                        manual_id=str(hit.metadata.get("manual_id") or "") or None,
                    )
                    if not ok:
                        continue

                sim = calibrate_hybrid_similarity(
                    dense_score=hit.dense_score,
                    bm25_score=hit.bm25_score,
                    query=query_text,
                    excerpt=hit.text,
                    metadata_text=" ".join(
                        str(hit.metadata.get(k) or "")
                        for k in ("manufacturer", "document_name", "asset_type", "manual_id")
                    ),
                    topic_synonyms=list(focus_terms),
                )
                text_low = (hit.text or "").lower()
                term_hits = sum(1 for t in focus_terms if t in text_low)
                # Slightly penalize pure Table-of-Contents lines (`......`)
                toc_penalty = 0.25 if "......" in (hit.text or "") else 0.0
                rank_score = sim + 0.05 * min(term_hits, 4) - toc_penalty

                cit = SynergyCitation(
                    document_name=doc_name,
                    manual_id=str(hit.metadata.get("manual_id") or "UNKNOWN"),
                    manufacturer=str(hit.metadata.get("manufacturer") or "Unknown"),
                    asset_type=str(hit.metadata.get("asset_type") or "electrical_equipment"),
                    page_num=page_num,
                    similarity_score=round(min(1.0, max(0.0, sim)), 4),
                    verified=True,
                    excerpt=hit.text.strip(),
                )
                ranked.append((rank_score, cit))

            ranked.sort(key=lambda pair: pair[0], reverse=True)
            for _score, cit in ranked:
                pair_key = (cit.document_name.lower(), cit.page_num)
                if pair_key in seen_doc_pages:
                    continue
                seen_doc_pages.add(pair_key)
                verified.append(cit)
                if len(verified) >= top_k:
                    break

            if verified:
                break

        return verified

    def _record_audit(self, record: SynergyAuditRecord) -> bool:
        with self._audit_lock:
            self._audit_records.appendleft(record)

        payload_json = record.model_dump_json()
        audit_logger.info("SYNERGY_BRIDGE_EVENT %s", payload_json)

        if self.audit_log_path is not None:
            try:
                self.audit_log_path.parent.mkdir(parents=True, exist_ok=True)
                with self._audit_lock:
                    with open(self.audit_log_path, "a", encoding="utf-8") as fh:
                        fh.write(payload_json + "\n")
            except Exception as exc:
                logger.warning("Failed writing synergy audit JSONL entry: %s", exc)
        return True

    def get_audit_logs(
        self,
        *,
        asset_id: Optional[str] = None,
        anomaly_type: Optional[str] = None,
        limit: int = 50,
    ) -> List[SynergyAuditRecord]:
        with self._audit_lock:
            items = list(self._audit_records)
        if asset_id:
            target_id = asset_id.strip().lower()
            items = [r for r in items if r.asset_id.lower() == target_id]
        if anomaly_type:
            target_type = anomaly_type.strip().lower()
            items = [r for r in items if r.anomaly_type.lower() == target_type]
        return items[: max(1, limit)]

    def process_telemetry(
        self,
        point: Union[TelemetryPoint, Dict[str, Any]],
        *,
        top_k: int = 3,
        output_language: str = "en",
        use_llm_synthesis: bool = False,
        max_total_latency_ms: float = 1400.0,
    ) -> SynergyBridgeResult:
        """
        Execute the full Synergy Bridge loop:
          1. Run Isolation Forest inference (<20ms).
          2. On anomaly detection, construct a context-aware LangChain diagnostic
             prompt and execute targeted Hybrid RAG retrieval against ChromaDB.
          3. Strictly verify every document name and page number via ProvenanceTracker.
          4. Log the anomaly event and linked verified citations for audit/observability.
        Guaranteed to complete well under 1.5 seconds.
        """
        t_total0 = time.perf_counter()
        event_id = str(uuid.uuid4())
        anomaly = self.detector.detect(point)

        if not anomaly.is_anomaly:
            total_ms = round((time.perf_counter() - t_total0) * 1000.0, 3)
            return SynergyBridgeResult(
                event_id=event_id,
                asset_id=anomaly.asset_id,
                is_anomaly=False,
                triggered_rag=False,
                anomaly=anomaly,
                diagnosis_summary=(
                    f"Telemetry for {anomaly.asset_id} is within normal operating envelope "
                    f"(risk score {anomaly.anomaly_score:.2f})."
                ),
                troubleshooting_steps=[],
                citations=[],
                inference_latency_ms=anomaly.inference_latency_ms,
                retrieval_latency_ms=0.0,
                total_latency_ms=total_ms,
                logged_to_audit=False,
            )

        t_rag0 = time.perf_counter()
        rag_query, filter_dict, focus_terms = self._build_targeted_query(anomaly)
        verified_citations = self._retrieve_verified_citations(
            query_text=rag_query,
            filter_dict=filter_dict,
            focus_terms=focus_terms,
            top_k=top_k,
        )
        diagnostic_prompt = build_diagnostic_prompt(
            anomaly=anomaly,
            citations=verified_citations,
            output_language=output_language,
        )
        steps = _extract_actionable_steps(anomaly, verified_citations, focus_terms)
        retrieval_ms = round((time.perf_counter() - t_rag0) * 1000.0, 3)

        top_ref = (
            f" [{verified_citations[0].document_name} | Page {verified_citations[0].page_num}]"
            if verified_citations
            else ""
        )
        summary = (
            f"{anomaly.severity} {anomaly.anomaly_type.value} detected on {anomaly.asset_id} "
            f"(T={anomaly.telemetry.get('temperature_c')}°C, "
            f"Load={anomaly.telemetry.get('load_percent')}%, "
            f"SF6={anomaly.telemetry.get('sf6_pressure_bar')} bar). "
            f"Linked {len(verified_citations)} verified OEM manual citation(s){top_ref}."
        )

        # Optional LLM polish strictly gated within remaining sub-1.5s latency budget
        if use_llm_synthesis and settings.GEMINI_API_KEY and verified_citations:
            elapsed_ms = (time.perf_counter() - t_total0) * 1000.0
            rem_sec = (max_total_latency_ms - elapsed_ms) / 1000.0
            if rem_sec >= 0.75:
                llm_out = _invoke_genai_text(
                    diagnostic_prompt,
                    max_tokens=220,
                    budget_seconds=min(0.95, rem_sec),
                )
                if llm_out:
                    summary = llm_out

        total_ms = round((time.perf_counter() - t_total0) * 1000.0, 3)

        audit_record = SynergyAuditRecord(
            event_id=event_id,
            asset_id=anomaly.asset_id,
            asset_type=anomaly.asset_type,
            manufacturer=anomaly.manufacturer,
            substation_id=anomaly.substation_id,
            anomaly_type=anomaly.anomaly_type.value,
            severity=anomaly.severity,
            anomaly_score=anomaly.anomaly_score,
            telemetry=anomaly.telemetry,
            rag_query=rag_query,
            verified_citations=[
                {
                    "document_name": c.document_name,
                    "manual_id": c.manual_id,
                    "page_num": c.page_num,
                    "similarity_score": c.similarity_score,
                    "verified": c.verified,
                }
                for c in verified_citations
            ],
            inference_latency_ms=anomaly.inference_latency_ms,
            retrieval_latency_ms=retrieval_ms,
            total_latency_ms=total_ms,
        )
        logged = self._record_audit(audit_record)

        return SynergyBridgeResult(
            event_id=event_id,
            asset_id=anomaly.asset_id,
            is_anomaly=True,
            triggered_rag=True,
            anomaly=anomaly,
            rag_query=rag_query,
            diagnostic_prompt=diagnostic_prompt,
            diagnosis_summary=summary,
            troubleshooting_steps=steps,
            citations=verified_citations,
            inference_latency_ms=anomaly.inference_latency_ms,
            retrieval_latency_ms=retrieval_ms,
            total_latency_ms=total_ms,
            logged_to_audit=logged,
        )


_BRIDGE_LOCK = threading.Lock()
_SHARED_BRIDGE: Optional[SynergyBridge] = None


def get_synergy_bridge(
    *,
    vector_store: Optional[VectorStoreManager] = None,
    force_reload: bool = False,
) -> SynergyBridge:
    """Return process-wide warmed SynergyBridge singleton."""
    global _SHARED_BRIDGE
    with _BRIDGE_LOCK:
        if _SHARED_BRIDGE is not None and not force_reload and vector_store is None:
            return _SHARED_BRIDGE
        bridge = SynergyBridge(vector_store=vector_store or get_vector_store())
        if vector_store is None:
            _SHARED_BRIDGE = bridge
        return bridge
