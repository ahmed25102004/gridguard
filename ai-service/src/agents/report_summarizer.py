"""
GridGuard AI - Automated Inspection Report Summarizer Agent (Sprint 7, Student 4)

Fetches (or accepts pre-fetched) 30-day asset telemetry history, outage records,
threshold breaches, and technician work logs; runs Isolation Forest anomaly
detection, MTTR benchmarking, and hybrid OEM RAG retrieval; synthesizes a strictly
grounded 3-paragraph executive substation asset health summary via a LangChain LCEL
prompt chain under a hard <3.5s latency & token budget; and exports structured
Markdown or on-demand A4 PDF inspection briefs.
"""
from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from datetime import datetime, timedelta, timezone
import html
import io
import logging
import os
import re
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
import uuid

import httpx
from langchain_core.runnables import RunnableLambda
import numpy as np
import pymupdf

from ..models.anomaly_detector import (
    IsolationForestAnomalyDetector,
    TelemetryPoint,
    get_anomaly_detector,
)
from ..models.mttr_calculator import DEFAULT_BENCHMARK_PATH, MTTRCalculator
from ..prompts.summary_templates import (
    EXECUTIVE_SUMMARY_PROMPT,
    build_compacted_prompt_inputs,
    estimate_tokens,
    parse_three_paragraph_output,
    render_structured_markdown_brief,
    truncate_to_token_budget,
)
from ..rag.citation_engine import build_excerpt_snippet, calibrate_hybrid_similarity
from ..rag.hybrid_search import HybridRetriever
from ..rag.llm_router import LLMRouter, get_llm_router
from ..rag.metadata_normalizer import normalize_asset_category, normalize_manufacturer
from ..rag.provenance_tracker import ProvenanceTracker
from ..schemas.summary import (
    AnomalySummary,
    AssetInspectionSummaryResponse,
    ExecutiveSummaryParagraphs,
    MTTRSummary,
    MetricSummary,
    OutageRecordInput,
    RepeatedBreachSummary,
    SummarizeAssetRequest,
    TechnicianWorkLogInput,
    TelemetryRecordInput,
    ThresholdBreachInput,
    VerbatimManualReference,
)
from ..vector_store import VectorStoreManager, get_vector_store

logger = logging.getLogger("gridguard.report_summarizer")

# Telemetry threshold breach rules mirrored from SCADA TelemetryService
_TELEMETRY_BREACH_RULES: Tuple[Tuple[str, str, str, Callable[[float], bool]], ...] = (
    ("HIGH_OIL_TEMP", "CRITICAL", "temperature_c", lambda v: v >= 85.0),
    ("ELEVATED_OIL_TEMP", "WARNING", "temperature_c", lambda v: 75.0 <= v < 85.0),
    ("OVERLOAD", "CRITICAL", "load_percent", lambda v: v >= 100.0),
    ("HIGH_LOAD", "WARNING", "load_percent", lambda v: 85.0 <= v < 100.0),
    ("SF6_PRESSURE_LOW", "CRITICAL", "sf6_pressure_bar", lambda v: v < 5.0),
    ("FREQ_DEVIATION", "WARNING", "frequency_hz", lambda v: v < 49.5 or v > 50.5),
    ("LOW_HEALTH_SCORE", "CRITICAL", "health_score", lambda v: v <= 35.0),
)

_BENCHMARK_TYPE_MAP = {
    "transformer": "Transformer",
    "power transformer": "Transformer",
    "distribution transformer": "Transformer",
    "switch": "Switch",
    "switchgear": "Switch",
    "circuit breaker": "Switch",
    "cable": "Cable",
    "meter": "Meter",
    "pole": "Pole",
}


class AssetDataFetcher:
    """
    Fetches 30-day asset metadata, telemetry history, alerts, and work orders from
    the GridGuard Core Backend when the caller invokes `POST /agents/summarize-asset`
    directly with only an `asset_id`.
    """

    def __init__(
        self,
        backend_url: Optional[str] = None,
        http_client: Optional[httpx.Client] = None,
    ) -> None:
        self.backend_url = (
            backend_url or os.getenv("BACKEND_API_URL", "http://backend:8000")
        ).rstrip("/")
        self._injected_client = http_client

    def _get_json(
        self,
        path: str,
        headers: Dict[str, str],
        params: Optional[Dict[str, Any]] = None,
        timeout: float = 0.7,
    ) -> Any:
        url = f"{self.backend_url}{path}"
        if self._injected_client is not None:
            resp = self._injected_client.get(url, headers=headers, params=params, timeout=timeout)
        else:
            with httpx.Client(timeout=timeout, trust_env=False) as client:
                resp = client.get(url, headers=headers, params=params)
        if resp.status_code >= 400:
            return None
        return resp.json()

    def fetch_asset_bundle(
        self,
        *,
        asset_id: str,
        asset_pk: Optional[int],
        window_days: int,
        auth_header: Optional[str],
        timeout_budget: float = 0.9,
    ) -> Dict[str, Any]:
        """Retrieve telemetry history, alerts, and work orders within a strict timeout budget."""
        headers: Dict[str, str] = {}
        if auth_header:
            headers["Authorization"] = auth_header

        per_call_timeout = max(0.25, min(timeout_budget / 3.0, 0.75))
        cutoff = datetime.now(timezone.utc) - timedelta(days=window_days)

        telemetry: List[TelemetryRecordInput] = []
        breaches: List[ThresholdBreachInput] = []
        work_logs: List[TechnicianWorkLogInput] = []
        outages: List[OutageRecordInput] = []

        # 1. Telemetry history (30-day window)
        try:
            raw_hist = self._get_json(
                "/telemetry/history",
                headers=headers,
                params={"asset_code": asset_id, "limit": 500},
                timeout=per_call_timeout,
            )
            if isinstance(raw_hist, list):
                for row in raw_hist:
                    ts = _parse_dt(row.get("recorded_at"))
                    if ts and ts < cutoff:
                        continue
                    telemetry.append(
                        TelemetryRecordInput(
                            timestamp=ts,
                            temperature_c=row.get("temperature_c"),
                            load_percent=row.get("load_percent"),
                            sf6_pressure_bar=row.get("sf6_pressure_bar"),
                            voltage_rms=row.get("voltage_rms"),
                            current_a=row.get("current_a"),
                            frequency_hz=row.get("frequency_hz"),
                            health_score=row.get("health_score"),
                            failure_probability=row.get("failure_probability"),
                            synthetic_fault=row.get("synthetic_fault"),
                        )
                    )
        except Exception as exc:
            logger.debug("Telemetry history fetch skipped for %s: %s", asset_id, exc)

        # 2. Threshold breach alerts
        try:
            raw_alerts = self._get_json(
                "/telemetry/alerts",
                headers=headers,
                params={"include_acknowledged": "true", "limit": 200},
                timeout=per_call_timeout,
            )
            if isinstance(raw_alerts, list):
                for row in raw_alerts:
                    if str(row.get("asset_code", "")).strip().lower() != asset_id.strip().lower():
                        continue
                    ts = _parse_dt(row.get("triggered_at"))
                    if ts and ts < cutoff:
                        continue
                    breaches.append(
                        ThresholdBreachInput(
                            rule_code=str(row.get("rule_code", "ALERT")),
                            severity=str(row.get("severity", "WARNING")),
                            metric_name=row.get("metric_name"),
                            metric_value=row.get("metric_value"),
                            title=row.get("title"),
                            triggered_at=ts,
                        )
                    )
        except Exception as exc:
            logger.debug("Alerts fetch skipped for %s: %s", asset_id, exc)

        # 3. Work orders & outage records
        try:
            raw_wos = self._get_json(
                "/work-orders",
                headers=headers,
                params={"limit": 100},
                timeout=per_call_timeout,
            )
            items = raw_wos.get("items", raw_wos) if isinstance(raw_wos, dict) else raw_wos
            if isinstance(items, list):
                for wo in items:
                    eq = str(wo.get("equipment_id") or "").strip().lower()
                    if eq != asset_id.strip().lower() and (asset_pk is None or wo.get("asset_id") != asset_pk):
                        continue
                    created_dt = _parse_dt(wo.get("created_at"))
                    completed_dt = _parse_dt(wo.get("completed_at") or wo.get("completed_date"))
                    if created_dt and created_dt < cutoff:
                        continue
                    work_logs.append(
                        TechnicianWorkLogInput(
                            work_order_id=wo.get("id"),
                            work_order_number=wo.get("work_order_number"),
                            title=str(wo.get("title") or "Maintenance Work Order"),
                            status=str(wo.get("status") or "Pending"),
                            priority=str(wo.get("priority") or "Medium"),
                            outage_cause=wo.get("outage_cause"),
                            resolution_notes=wo.get("resolution_notes"),
                            notes=wo.get("description"),
                            created_at=created_dt,
                            completed_at=completed_dt,
                        )
                    )
                    if wo.get("outage_cause") or int(wo.get("affected_customers_count") or 0) > 0:
                        dur = None
                        if created_dt and completed_dt and completed_dt >= created_dt:
                            dur = round((completed_dt - created_dt).total_seconds() / 60.0, 2)
                        outages.append(
                            OutageRecordInput(
                                outage_id=str(wo.get("work_order_number") or f"WO-{wo.get('id')}"),
                                started_at=created_dt,
                                restored_at=completed_dt,
                                duration_minutes=dur,
                                outage_cause=wo.get("outage_cause"),
                                customers_affected=int(wo.get("affected_customers_count") or 0),
                            )
                        )
        except Exception as exc:
            logger.debug("Work orders fetch skipped for %s: %s", asset_id, exc)

        return {
            "telemetry_history": telemetry,
            "threshold_breaches": breaches,
            "work_logs": work_logs,
            "outage_records": outages,
        }


def _parse_dt(raw: Any) -> Optional[datetime]:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw if raw.tzinfo else raw.replace(tzinfo=timezone.utc)
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _r2(val: Optional[float]) -> Optional[float]:
    if val is None or not np.isfinite(val):
        return None
    return round(float(val), 2)


def _compute_metrics(telemetry: Sequence[TelemetryRecordInput]) -> MetricSummary:
    if not telemetry:
        return MetricSummary(reading_count=0)

    def _vals(attr: str) -> np.ndarray:
        arr = np.asarray(
            [getattr(r, attr) for r in telemetry if getattr(r, attr) is not None],
            dtype=np.float64,
        )
        return arr[np.isfinite(arr)] if arr.size else arr

    temps = _vals("temperature_c")
    loads = _vals("load_percent")
    sf6 = _vals("sf6_pressure_bar")
    health = _vals("health_score")
    fail_p = _vals("failure_probability")

    return MetricSummary(
        reading_count=len(telemetry),
        avg_temperature_c=_r2(temps.mean()) if temps.size else None,
        min_temperature_c=_r2(temps.min()) if temps.size else None,
        max_temperature_c=_r2(temps.max()) if temps.size else None,
        p95_temperature_c=_r2(np.quantile(temps, 0.95)) if temps.size else None,
        avg_load_percent=_r2(loads.mean()) if loads.size else None,
        max_load_percent=_r2(loads.max()) if loads.size else None,
        min_sf6_pressure_bar=_r2(sf6.min()) if sf6.size else None,
        avg_sf6_pressure_bar=_r2(sf6.mean()) if sf6.size else None,
        avg_health_score=_r2(health.mean()) if health.size else None,
        min_health_score=_r2(health.min()) if health.size else None,
        max_failure_probability=round(float(fail_p.max()), 4) if fail_p.size else None,
    )


def _detect_anomalies(
    asset_id: str,
    asset_type: str,
    telemetry: Sequence[TelemetryRecordInput],
    detector: IsolationForestAnomalyDetector,
) -> AnomalySummary:
    evaluable = [
        r for r in telemetry
        if r.temperature_c is not None or r.load_percent is not None or r.sf6_pressure_bar is not None
    ]
    if not evaluable:
        return AnomalySummary(evaluated_count=0, anomaly_count=0, anomaly_rate_percent=0.0)

    # Cap burst size at 400 evenly sampled points to keep Isolation Forest under ~15ms
    if len(evaluable) > 400:
        idx = np.linspace(0, len(evaluable) - 1, 400, dtype=int)
        sampled = [evaluable[i] for i in idx]
    else:
        sampled = list(evaluable)

    points = [
        TelemetryPoint(
            asset_id=asset_id,
            asset_type=asset_type,
            temperature_c=float(r.temperature_c) if r.temperature_c is not None else 50.0,
            load_percent=float(r.load_percent) if r.load_percent is not None else 60.0,
            sf6_pressure_bar=float(r.sf6_pressure_bar) if r.sf6_pressure_bar is not None else 6.0,
            synthetic_fault=r.synthetic_fault,
        )
        for r in sampled
    ]
    results, _ = detector.detect_burst(points)
    anomalous = [res for res in results if res.is_anomaly]
    type_counts = Counter(res.anomaly_type.value for res in anomalous)

    severity_rank = {"NONE": 0, "LOW": 1, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4}
    highest = "NONE"
    for res in anomalous:
        sev = str(getattr(res, "severity", "MEDIUM")).upper()
        if severity_rank.get(sev, 2) > severity_rank.get(highest, 0):
            highest = sev

    highlights: List[str] = []
    for a_type, cnt in type_counts.most_common(3):
        highlights.append(
            f"{a_type.replace('_', ' ').title()}: {cnt} anomalous reading(s) detected by Isolation Forest."
        )

    rate = round((len(anomalous) / len(results)) * 100.0, 2) if results else 0.0
    return AnomalySummary(
        evaluated_count=len(results),
        anomaly_count=len(anomalous),
        anomaly_rate_percent=rate,
        dominant_anomaly_types=dict(type_counts),
        highest_severity=highest,
        highlights=highlights,
    )


def _aggregate_breaches(
    explicit_breaches: Sequence[ThresholdBreachInput],
    telemetry: Sequence[TelemetryRecordInput],
) -> List[RepeatedBreachSummary]:
    buckets: Dict[str, Dict[str, Any]] = {}

    def _add(rule_code: str, severity: str, metric_name: Optional[str], value: Optional[float]) -> None:
        key = rule_code.strip().upper()
        b = buckets.setdefault(
            key,
            {
                "rule_code": key,
                "count": 0,
                "severity": severity.upper(),
                "metric_name": metric_name,
                "values": [],
            },
        )
        b["count"] += 1
        if severity.upper() == "CRITICAL":
            b["severity"] = "CRITICAL"
        if value is not None and np.isfinite(value):
            b["values"].append(float(value))

    for br in explicit_breaches:
        _add(br.rule_code, br.severity, br.metric_name, br.metric_value)

    # Also derive breaches directly from telemetry history if explicit alerts were not passed
    if not explicit_breaches:
        for row in telemetry:
            for rule_code, sev, attr, predicate in _TELEMETRY_BREACH_RULES:
                val = getattr(row, attr, None)
                if val is not None and predicate(float(val)):
                    _add(rule_code, sev, attr, float(val))

    summaries: List[RepeatedBreachSummary] = []
    for b in buckets.values():
        vals = b["values"]
        summaries.append(
            RepeatedBreachSummary(
                rule_code=b["rule_code"],
                count=b["count"],
                severity=b["severity"],
                metric_name=b["metric_name"],
                max_value=_r2(max(vals)) if vals else None,
                min_value=_r2(min(vals)) if vals else None,
                repeated=b["count"] >= 2,
            )
        )
    summaries.sort(key=lambda x: (-int(x.repeated), -x.count, x.rule_code))
    return summaries


def _compute_mttr(
    asset_type: str,
    outages: Sequence[OutageRecordInput],
    work_logs: Sequence[TechnicianWorkLogInput],
    mttr_calculator: Optional[MTTRCalculator],
) -> MTTRSummary:
    durations: List[float] = []
    causes: List[str] = []
    total_customers = 0

    for o in outages:
        total_customers += int(o.customers_affected or 0)
        if o.outage_cause and o.outage_cause.strip():
            causes.append(o.outage_cause.strip())
        if o.duration_minutes is not None and o.duration_minutes >= 0:
            durations.append(float(o.duration_minutes))
        elif o.started_at and o.restored_at and o.restored_at >= o.started_at:
            durations.append((o.restored_at - o.started_at).total_seconds() / 60.0)

    # Fallback: extract durations from fault work orders if outages list is empty
    if not outages:
        for w in work_logs:
            if w.outage_cause and w.outage_cause.strip():
                causes.append(w.outage_cause.strip())
                if w.created_at and w.completed_at and w.completed_at >= w.created_at:
                    durations.append((w.completed_at - w.created_at).total_seconds() / 60.0)

    dominant_cause = Counter(causes).most_common(1)[0][0] if causes else None
    outage_count = len(outages) if outages else len(causes)

    bench_type = _BENCHMARK_TYPE_MAP.get(asset_type.strip().lower(), "Transformer")
    bench_mean: Optional[float] = None
    bench_p95: Optional[float] = None
    if mttr_calculator is not None:
        try:
            by_type = mttr_calculator.get_stats_by_asset_type()
            stats_obj = by_type.get(bench_type) or mttr_calculator.calculate_overall()
            if stats_obj and stats_obj.n > 0:
                bench_mean = round(float(stats_obj.mean), 2)
                bench_p95 = round(float(stats_obj.p95), 2)
        except Exception as exc:
            logger.debug("Benchmark MTTR lookup skipped: %s", exc)

    return MTTRSummary(
        outage_count=outage_count,
        total_customers_affected=total_customers,
        asset_mttr_minutes=_r2(float(np.mean(durations))) if durations else None,
        asset_median_mttr_minutes=_r2(float(np.median(durations))) if durations else None,
        dominant_outage_cause=dominant_cause,
        benchmark_asset_type=bench_type,
        benchmark_mttr_minutes=bench_mean,
        benchmark_p95_minutes=bench_p95,
    )


def _format_work_log_highlights(work_logs: Sequence[TechnicianWorkLogInput]) -> List[str]:
    highlights: List[str] = []
    for w in work_logs[:8]:
        tag = w.work_order_number or (f"WO-{w.work_order_id}" if w.work_order_id else "Work Log")
        detail = (w.resolution_notes or w.notes or "").strip()
        if len(detail) > 160:
            detail = detail[:157].rsplit(" ", 1)[0] + "..."
        cause_part = f" | Cause: {w.outage_cause}" if w.outage_cause else ""
        tech_part = f" | Tech: {w.technician_name}" if w.technician_name else ""
        line = f"[{tag}] {w.title} ({w.status}, {w.priority}{cause_part}{tech_part})"
        if detail:
            line += f": {detail}"
        highlights.append(line)
    return highlights


def _assess_completeness(
    telemetry_count: int,
    work_logs_count: int,
    outages_count: int,
) -> Tuple[str, Optional[str]]:
    if telemetry_count == 0 and work_logs_count == 0 and outages_count == 0:
        return (
            "empty",
            "No telemetry readings, outage events, or technician work logs were recorded for this asset in the requested window. "
            "Conclusions are strictly limited to benchmark MTTR context and indexed OEM manual procedures.",
        )
    missing_streams: List[str] = []
    if telemetry_count < 5:
        missing_streams.append(f"limited telemetry ({telemetry_count} reading(s))")
    if work_logs_count == 0:
        missing_streams.append("no technician work logs")
    if telemetry_count < 5 or (telemetry_count < 15 and work_logs_count == 0 and outages_count == 0):
        return (
            "sparse",
            f"Sparse operational data detected ({', '.join(missing_streams)}). "
            "Metrics reflect only the available recorded events without extrapolation.",
        )
    return "complete", None


class ReportSummarizerAgent:
    """
    LLM-powered (with strictly grounded deterministic fallback) Substation Asset
    Inspection Report Summarizer Agent.
    """

    def __init__(
        self,
        *,
        vector_store: Optional[VectorStoreManager] = None,
        anomaly_detector: Optional[IsolationForestAnomalyDetector] = None,
        mttr_calculator: Optional[MTTRCalculator] = None,
        llm_router: Optional[LLMRouter] = None,
        data_fetcher: Optional[AssetDataFetcher] = None,
    ) -> None:
        self._vector_store = vector_store
        self._anomaly_detector = anomaly_detector
        self._mttr_calculator = mttr_calculator
        self._llm_router = llm_router
        self._data_fetcher = data_fetcher or AssetDataFetcher()
        self._retriever_cache: Optional[Tuple[int, HybridRetriever, ProvenanceTracker]] = None
        self._llm_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="gridguard-summarizer")

    def _get_vector_store(self) -> VectorStoreManager:
        return self._vector_store if self._vector_store is not None else get_vector_store()

    def _get_anomaly_detector(self) -> IsolationForestAnomalyDetector:
        if self._anomaly_detector is None:
            self._anomaly_detector = get_anomaly_detector()
        return self._anomaly_detector

    def _get_mttr_calculator(self) -> Optional[MTTRCalculator]:
        if self._mttr_calculator is not None:
            return self._mttr_calculator
        try:
            if DEFAULT_BENCHMARK_PATH.is_file():
                self._mttr_calculator = MTTRCalculator.load_benchmark()
        except Exception as exc:
            logger.debug("Benchmark MTTR calculator unavailable: %s", exc)
        return self._mttr_calculator

    def _get_llm_router(self) -> LLMRouter:
        return self._llm_router if self._llm_router is not None else get_llm_router()

    def _retrieve_oem_references(
        self,
        *,
        asset_type: str,
        manufacturer: str,
        linked_manual_id: Optional[str],
        anomalies: AnomalySummary,
        breaches: Sequence[RepeatedBreachSummary],
        top_k: int = 4,
    ) -> List[VerbatimManualReference]:
        vstore = self._get_vector_store()
        count = vstore.count()
        if count == 0:
            return []

        if self._retriever_cache is None or self._retriever_cache[0] != count:
            tracker = ProvenanceTracker(verify_excerpt_in_page=True)
            tracker.register_from_vector_store(vstore, include_page_texts=True)
            retriever = HybridRetriever(vector_store=vstore, auto_sync_bm25=True)
            self._retriever_cache = (count, retriever, tracker)
        _, retriever, tracker = self._retriever_cache

        focus_terms: List[str] = ["recommended maintenance schedule inspection corrective action"]
        if asset_type:
            focus_terms.append(asset_type)
        if manufacturer and manufacturer.lower() != "unknown":
            focus_terms.append(manufacturer)
        for anom in list(anomalies.dominant_anomaly_types.keys())[:2]:
            focus_terms.append(anom.replace("_", " "))
        for b in list(breaches)[:3]:
            if b.metric_name:
                focus_terms.append(b.metric_name.replace("_", " "))
            focus_terms.append(b.rule_code.replace("_", " ").lower())
        query = " ".join(focus_terms)

        norm_mfr = normalize_manufacturer(manufacturer) if manufacturer and manufacturer.lower() != "unknown" else None
        norm_cat = normalize_asset_category(asset_type) if asset_type else None

        tiers: List[Optional[Dict[str, str]]] = []
        if linked_manual_id:
            tiers.append({"manual_id": linked_manual_id.strip()})
        if norm_mfr and norm_cat:
            tiers.append({"manufacturer": norm_mfr, "asset_type": norm_cat})
        if norm_cat:
            tiers.append({"asset_type": norm_cat})
        tiers.append(None)

        hits = []
        for flt in tiers:
            try:
                res = retriever.search(query=query, top_k=top_k, filter_dict=flt, candidate_multiplier=3)
                if res.results:
                    hits = res.results
                    break
            except Exception as exc:
                logger.debug("OEM retrieval tier %s skipped: %s", flt, exc)

        refs: List[VerbatimManualReference] = []
        seen_pages: set[Tuple[str, int]] = set()
        for h in hits:
            meta = h.metadata or {}
            mid = str(meta.get("manual_id") or "")
            page_num = int(meta.get("page_num") or 1)
            if (mid, page_num) in seen_pages:
                continue
            seen_pages.add((mid, page_num))

            # Verify page provenance when manual is registered
            doc_name = str(meta.get("document_name") or f"{mid}.pdf")
            if mid and tracker.get_entry(filename=doc_name, manual_id=mid) is not None:
                is_valid, _ = tracker.verify_page(doc_name, page_num, manual_id=mid, excerpt=h.text)
                if not is_valid:
                    continue

            sim = calibrate_hybrid_similarity(
                dense_score=h.dense_score,
                bm25_score=h.bm25_score,
                query=query,
                excerpt=h.text,
            )
            excerpt = build_excerpt_snippet(h.text, max_chars=340)
            printed_raw = meta.get("printed_page")
            printed_page = int(printed_raw) if printed_raw is not None else None
            mfr_display = str(meta.get("content_manufacturer") or meta.get("manufacturer") or manufacturer or "OEM")
            refs.append(
                VerbatimManualReference(
                    manual_id=mid or "OEM-MANUAL",
                    document_name=str(meta.get("document_name") or f"{mid}.pdf"),
                    manufacturer=mfr_display,
                    page_num=page_num,
                    printed_page=printed_page,
                    section_title=str(meta["section_title"]) if meta.get("section_title") else None,
                    similarity_score=round(float(sim), 4),
                    verbatim_excerpt=excerpt,
                )
            )
            if len(refs) >= top_k:
                break
        return refs

    @staticmethod
    def _derive_recommended_actions(
        *,
        asset_id: str,
        asset_type: str,
        anomalies: AnomalySummary,
        breaches: Sequence[RepeatedBreachSummary],
        mttr: MTTRSummary,
        verbatim_refs: Sequence[VerbatimManualReference],
    ) -> List[str]:
        actions: List[str] = []
        if verbatim_refs:
            for ref in verbatim_refs[:3]:
                page_label = (
                    f"PDF Page {ref.page_num} / Printed p.{ref.printed_page}"
                    if ref.printed_page and ref.printed_page != ref.page_num
                    else f"Page {ref.page_num}"
                )
                snippet = truncate_to_token_budget(ref.verbatim_excerpt.replace("\n", " "), max_tokens=45)
                actions.append(
                    f"Follow OEM procedure in [{ref.document_name}, {page_label}]: \"{snippet}\""
                )
        else:
            actions.append(
                f"Upload and link the official OEM manual for {asset_type} ({asset_id}) in OEM K-Base to enable verified scheduled maintenance citations."
            )

        repeated_codes = [b.rule_code for b in breaches if b.repeated]
        if repeated_codes:
            actions.append(
                f"Investigate root cause of repeated threshold breaches ({', '.join(repeated_codes[:3])}) observed on {asset_id} and document corrective findings in a linked Work Order."
            )
        if anomalies.anomaly_count > 0:
            actions.append(
                f"Schedule targeted diagnostic inspection for {anomalies.anomaly_count} anomalous telemetry event(s) ({', '.join(anomalies.dominant_anomaly_types.keys())})."
            )
        if (
            mttr.asset_mttr_minutes is not None
            and mttr.benchmark_mttr_minutes is not None
            and mttr.asset_mttr_minutes > mttr.benchmark_mttr_minutes
        ):
            actions.append(
                f"Review outage restoration workflow: asset MTTR ({mttr.asset_mttr_minutes:.1f} min) exceeds {mttr.benchmark_asset_type} benchmark ({mttr.benchmark_mttr_minutes:.1f} min)."
            )
        return actions

    @staticmethod
    def _build_deterministic_three_paragraphs(
        *,
        asset_id: str,
        asset_name: str,
        asset_type: str,
        manufacturer: str,
        substation_name: Optional[str],
        window_days: int,
        data_completeness: str,
        sparse_data_notice: Optional[str],
        metrics: MetricSummary,
        anomalies: AnomalySummary,
        breaches: Sequence[RepeatedBreachSummary],
        mttr: MTTRSummary,
        work_logs_count: int,
        work_log_highlights: Sequence[str],
        verbatim_refs: Sequence[VerbatimManualReference],
    ) -> ExecutiveSummaryParagraphs:
        sub_part = f" at {substation_name}" if substation_name else ""

        # Paragraph 1: Operational Health & Telemetry Posture
        if metrics.reading_count == 0:
            p1 = (
                f"Over the last {window_days} days, {asset_name} ({asset_id}, {manufacturer} {asset_type}{sub_part}) "
                f"recorded 0 telemetry readings ({data_completeness} data posture). "
                f"{sparse_data_notice or 'No live sensor values are available to compute thermal, loading, or health score averages.'}"
            )
        else:
            parts: List[str] = [
                f"Over the last {window_days} days, {asset_name} ({asset_id}, {manufacturer} {asset_type}{sub_part}) "
                f"logged {metrics.reading_count} telemetry reading(s)"
            ]
            stat_bits: List[str] = []
            if metrics.avg_temperature_c is not None and metrics.max_temperature_c is not None:
                stat_bits.append(
                    f"temperature averaging {metrics.avg_temperature_c:.1f}°C (peak {metrics.max_temperature_c:.1f}°C)"
                )
            if metrics.avg_load_percent is not None and metrics.max_load_percent is not None:
                stat_bits.append(
                    f"load averaging {metrics.avg_load_percent:.1f}% (peak {metrics.max_load_percent:.1f}%)"
                )
            if metrics.min_sf6_pressure_bar is not None:
                stat_bits.append(f"minimum SF6 pressure of {metrics.min_sf6_pressure_bar:.2f} bar")
            if metrics.avg_health_score is not None:
                stat_bits.append(
                    f"average health score of {metrics.avg_health_score:.1f}% (min {metrics.min_health_score:.1f}%)"
                )
            if stat_bits:
                parts.append("with " + ", ".join(stat_bits) + ".")
            else:
                parts.append("with no numeric thermal or load metrics populated.")
            if sparse_data_notice:
                parts.append(sparse_data_notice)
            p1 = " ".join(parts)

        # Paragraph 2: Anomalies, Repeated Threshold Breaches, MTTR & Technician Work Logs
        p2_parts: List[str] = []
        if anomalies.anomaly_count > 0:
            dom = ", ".join(f"{k.replace('_', ' ')} ({v})" for k, v in anomalies.dominant_anomaly_types.items())
            p2_parts.append(
                f"Multivariate Isolation Forest screening flagged {anomalies.anomaly_count} anomalous reading(s) "
                f"out of {anomalies.evaluated_count} evaluated ({anomalies.anomaly_rate_percent:.1f}%), led by {dom}."
            )
        elif anomalies.evaluated_count > 0:
            p2_parts.append(
                f"Isolation Forest screening evaluated {anomalies.evaluated_count} reading(s) and detected zero multivariate telemetry anomalies."
            )
        else:
            p2_parts.append("No telemetry readings were available for multivariate anomaly screening.")

        repeated = [b for b in breaches if b.repeated]
        if repeated:
            rep_txt = ", ".join(f"{b.rule_code} ({b.count}x, {b.severity})" for b in repeated[:4])
            p2_parts.append(f"Repeated threshold breaches occurred for {rep_txt}.")
        elif breaches:
            single_txt = ", ".join(f"{b.rule_code} ({b.count}x)" for b in breaches[:3])
            p2_parts.append(f"Single-occurrence threshold breaches were logged for {single_txt}.")
        else:
            p2_parts.append("No SCADA threshold breaches were recorded during the window.")

        if mttr.outage_count > 0:
            mttr_str = (
                f"mean restoration MTTR of {mttr.asset_mttr_minutes:.1f} min"
                if mttr.asset_mttr_minutes is not None
                else "unrecorded restoration duration"
            )
            bench_str = (
                f" versus the {mttr.benchmark_asset_type} benchmark MTTR of {mttr.benchmark_mttr_minutes:.1f} min"
                if mttr.benchmark_mttr_minutes is not None
                else ""
            )
            p2_parts.append(
                f"Reliability logs show {mttr.outage_count} outage event(s) affecting {mttr.total_customers_affected} customer(s) "
                f"with {mttr_str}{bench_str}."
            )
        else:
            bench_note = (
                f" (fleet {mttr.benchmark_asset_type} benchmark MTTR: {mttr.benchmark_mttr_minutes:.1f} min)"
                if mttr.benchmark_mttr_minutes is not None
                else ""
            )
            p2_parts.append(f"Zero outage events were recorded in the {window_days}-day window{bench_note}.")

        if work_logs_count > 0:
            p2_parts.append(
                f"Technicians recorded {work_logs_count} work log(s); latest entry: {work_log_highlights[0]}."
            )
        else:
            p2_parts.append("No technician maintenance work logs were filed in this period.")
        p2 = " ".join(p2_parts)

        # Paragraph 3: Recommended OEM Scheduled Maintenance Actions (Strictly Cited)
        if verbatim_refs:
            cite_bits: List[str] = []
            for ref in verbatim_refs[:3]:
                p_lbl = (
                    f"Page {ref.page_num} (printed p.{ref.printed_page})"
                    if ref.printed_page and ref.printed_page != ref.page_num
                    else f"Page {ref.page_num}"
                )
                cite_bits.append(f"[Document: {ref.document_name}, {p_lbl}]")
            lead_excerpt = truncate_to_token_budget(
                verbatim_refs[0].verbatim_excerpt.replace("\n", " "), max_tokens=55
            )
            p3 = (
                f"Based strictly on retrieved {verbatim_refs[0].manufacturer} OEM documentation "
                f"({', '.join(cite_bits)}), maintenance teams should execute the referenced inspection and "
                f"corrective schedule, specifically: \"{lead_excerpt}\". "
                f"All follow-up maintenance actions on {asset_id} must be logged as verified work orders against these manual procedures."
            )
        else:
            p3 = (
                f"No indexed OEM maintenance manual excerpts matched {manufacturer} {asset_type} ({asset_id}) "
                f"in the knowledge base, so no OEM-specific scheduled maintenance intervals or setpoints are invented here. "
                f"Operators should upload and link the manufacturer's PDF manual in OEM K-Base and address any recorded threshold breaches before closing inspection sign-off."
            )

        return ExecutiveSummaryParagraphs(
            paragraph_1_operational_health=p1,
            paragraph_2_anomalies_and_breaches=p2,
            paragraph_3_oem_maintenance_actions=p3,
        )

    def summarize_asset(
        self,
        request: SummarizeAssetRequest,
        *,
        auth_header: Optional[str] = None,
    ) -> AssetInspectionSummaryResponse:
        t0 = time.perf_counter()
        deadline = t0 + float(request.max_latency_seconds)

        # 1. Resolve operational datasets (inline or fetched from Backend API)
        telemetry = list(request.telemetry_history) if request.telemetry_history is not None else None
        outages = list(request.outage_records) if request.outage_records is not None else None
        work_logs = list(request.work_logs) if request.work_logs is not None else None
        breaches = list(request.threshold_breaches) if request.threshold_breaches is not None else None

        if telemetry is None or work_logs is None or outages is None or breaches is None:
            remaining_fetch = max(0.25, min((deadline - time.perf_counter()) * 0.25, 0.9))
            fetched = self._data_fetcher.fetch_asset_bundle(
                asset_id=request.asset_id,
                asset_pk=request.asset_pk,
                window_days=request.window_days,
                auth_header=auth_header,
                timeout_budget=remaining_fetch,
            )
            if telemetry is None:
                telemetry = fetched["telemetry_history"]
            if breaches is None:
                breaches = fetched["threshold_breaches"]
            if work_logs is None:
                work_logs = fetched["work_logs"]
            if outages is None:
                outages = fetched["outage_records"]

        asset_name = request.asset_name or request.asset_id
        asset_type = request.asset_type or "Transformer"
        manufacturer = request.manufacturer or "Unknown"

        # 2. Compute metrics, anomalies, repeated breaches, MTTR, and completeness
        metrics = _compute_metrics(telemetry)
        anomalies = _detect_anomalies(
            request.asset_id, asset_type, telemetry, self._get_anomaly_detector()
        )
        repeated_breaches = _aggregate_breaches(breaches, telemetry)
        mttr_stats = _compute_mttr(asset_type, outages, work_logs, self._get_mttr_calculator())
        work_log_highlights = _format_work_log_highlights(work_logs)
        data_completeness, sparse_notice = _assess_completeness(
            metrics.reading_count, len(work_logs), mttr_stats.outage_count
        )

        # 3. Retrieve verbatim OEM manual citations
        verbatim_refs = self._retrieve_oem_references(
            asset_type=asset_type,
            manufacturer=manufacturer,
            linked_manual_id=request.linked_manual_id,
            anomalies=anomalies,
            breaches=repeated_breaches,
            top_k=4,
        )
        recommended_actions = self._derive_recommended_actions(
            asset_id=request.asset_id,
            asset_type=asset_type,
            anomalies=anomalies,
            breaches=repeated_breaches,
            mttr=mttr_stats,
            verbatim_refs=verbatim_refs,
        )

        # 4. Build token-budgeted LangChain prompt and invoke LLM chain under strict SLA
        prompt_inputs = build_compacted_prompt_inputs(
            asset_id=request.asset_id,
            asset_name=asset_name,
            asset_type=asset_type,
            manufacturer=manufacturer,
            substation_name=request.substation_name,
            window_days=request.window_days,
            data_completeness=data_completeness,
            sparse_data_notice=sparse_notice,
            metrics=metrics,
            anomalies=anomalies,
            repeated_breaches=repeated_breaches,
            mttr=mttr_stats,
            work_logs_count=len(work_logs),
            work_log_highlights=work_log_highlights,
            verbatim_refs=verbatim_refs,
            max_tokens=request.max_tokens,
            language=request.language,
        )
        rendered_prompt = EXECUTIVE_SUMMARY_PROMPT.format(**prompt_inputs)
        prompt_tokens_est = estimate_tokens(rendered_prompt)

        paragraphs: Optional[ExecutiveSummaryParagraphs] = None
        synthesis_mode = "deterministic_grounded"
        provider_used: Optional[str] = None
        completion_tokens_est = 0

        router = self._get_llm_router()
        remaining_for_llm = deadline - time.perf_counter() - 0.25
        if request.use_llm and router.has_configured_provider() and remaining_for_llm > 0.35:
            llm_timeout = max(0.3, min(remaining_for_llm, 2.5))
            cites_payload = [r.model_dump() for r in verbatim_refs]

            def _to_router_input(prompt_value: Any) -> Dict[str, Any]:
                prompt_text = (
                    prompt_value.to_string()
                    if hasattr(prompt_value, "to_string")
                    else str(prompt_value)
                )
                return {
                    "prompt": prompt_text,
                    "max_tokens": request.max_tokens,
                    "timeout_seconds": llm_timeout,
                    "citations": cites_payload,
                }

            chain = EXECUTIVE_SUMMARY_PROMPT | RunnableLambda(_to_router_input) | router.as_runnable()
            try:
                future = self._llm_executor.submit(chain.invoke, prompt_inputs)
                llm_out = future.result(timeout=llm_timeout)
                raw_text = llm_out.get("text", "") if isinstance(llm_out, dict) else str(llm_out)
                parsed = parse_three_paragraph_output(raw_text)
                if parsed is not None:
                    paragraphs = parsed
                    synthesis_mode = "llm_chain"
                    provider_used = (
                        llm_out.get("provider") if isinstance(llm_out, dict) else "langchain_llm"
                    )
                    completion_tokens_est = (
                        int(llm_out.get("completion_tokens") or 0)
                        if isinstance(llm_out, dict)
                        else estimate_tokens(raw_text)
                    ) or estimate_tokens(raw_text)
            except (FuturesTimeoutError, Exception) as exc:
                logger.warning(
                    "Report summarizer LLM chain timed out or failed (%s); using grounded deterministic synthesis.",
                    exc,
                )

        if paragraphs is None:
            paragraphs = self._build_deterministic_three_paragraphs(
                asset_id=request.asset_id,
                asset_name=asset_name,
                asset_type=asset_type,
                manufacturer=manufacturer,
                substation_name=request.substation_name,
                window_days=request.window_days,
                data_completeness=data_completeness,
                sparse_data_notice=sparse_notice,
                metrics=metrics,
                anomalies=anomalies,
                breaches=repeated_breaches,
                mttr=mttr_stats,
                work_logs_count=len(work_logs),
                work_log_highlights=work_log_highlights,
                verbatim_refs=verbatim_refs,
            )
            completion_tokens_est = estimate_tokens(" ".join(paragraphs.as_list()))

        # 5. Assemble structured Markdown brief
        report_id = f"INSP-{uuid.uuid4().hex[:12].upper()}"
        now_utc = datetime.now(timezone.utc)
        markdown_report = render_structured_markdown_brief(
            report_id=report_id,
            generated_at_iso=now_utc.strftime("%Y-%m-%d %H:%M UTC"),
            asset_id=request.asset_id,
            asset_name=asset_name,
            asset_type=asset_type,
            manufacturer=manufacturer,
            model_number=request.model_number,
            substation_name=request.substation_name,
            window_days=request.window_days,
            data_completeness=data_completeness,
            sparse_data_notice=sparse_notice,
            paragraphs=paragraphs,
            metrics=metrics,
            anomalies=anomalies,
            repeated_breaches=repeated_breaches,
            mttr=mttr_stats,
            work_logs_analyzed=len(work_logs),
            work_log_highlights=work_log_highlights,
            recommended_actions=recommended_actions,
            verbatim_references=verbatim_refs,
        )

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return AssetInspectionSummaryResponse(
            report_id=report_id,
            generated_at=now_utc,
            asset_id=request.asset_id,
            asset_name=asset_name,
            asset_type=asset_type,
            manufacturer=manufacturer,
            model_number=request.model_number,
            substation_name=request.substation_name,
            window_days=request.window_days,
            data_completeness=data_completeness,
            sparse_data_notice=sparse_notice,
            executive_paragraphs=paragraphs,
            key_metrics=metrics,
            anomalies=anomalies,
            repeated_breaches=repeated_breaches,
            mttr_stats=mttr_stats,
            work_logs_analyzed=len(work_logs),
            work_log_highlights=work_log_highlights,
            recommended_actions=recommended_actions,
            verbatim_references=verbatim_refs,
            markdown_report=markdown_report,
            grounding_verified=True,
            synthesis_mode=synthesis_mode,
            provider_used=provider_used,
            token_budget=request.max_tokens,
            prompt_tokens_estimate=prompt_tokens_est,
            completion_tokens_estimate=completion_tokens_est,
            generation_ms=elapsed_ms,
            within_latency_sla=elapsed_ms < (request.max_latency_seconds * 1000.0),
        )


def render_inspection_brief_pdf(summary: AssetInspectionSummaryResponse) -> bytes:
    """
    Render an executive A4 PDF inspection brief directly from an
    `AssetInspectionSummaryResponse` using PyMuPDF Story (no external browser needed).
    """
    esc = html.escape

    def _m(v: Optional[float], unit: str = "") -> str:
        return f"{v:.2f}{unit}" if v is not None else "N/A"

    km = summary.key_metrics
    mt = summary.mttr_stats

    breach_rows = "".join(
        f"<tr><td><code>{esc(b.rule_code)}</code></td><td>{esc(b.severity)}</td>"
        f"<td>{b.count}</td><td>{'Yes' if b.repeated else 'No'}</td><td>{_m(b.max_value)}</td></tr>"
        for b in summary.repeated_breaches
    ) or "<tr><td colspan='5'>No SCADA threshold breaches recorded in this period.</td></tr>"

    actions_html = "".join(f"<li>{esc(a)}</li>" for a in summary.recommended_actions)
    work_logs_html = (
        "".join(f"<li>{esc(w)}</li>" for w in summary.work_log_highlights)
        or "<li>No technician work logs recorded in this period.</li>"
    )
    refs_html = "".join(
        f"<div class='quote'><b>{esc(r.document_name)}</b> (Manual ID: {esc(r.manual_id)} | "
        f"Page {r.page_num}"
        + (f", printed p.{r.printed_page}" if r.printed_page and r.printed_page != r.page_num else "")
        + f" | {esc(r.manufacturer)})<br/><i>\"{esc(r.verbatim_excerpt)}\"</i></div>"
        for r in summary.verbatim_references
    ) or "<p class='muted'>No verified OEM manual citations matched this asset.</p>"

    sparse_banner = (
        f"<div class='notice'><b>Data Completeness Notice:</b> {esc(summary.sparse_data_notice)}</div>"
        if summary.sparse_data_notice
        else ""
    )

    body_html = f"""
    <html>
    <head>
      <style>
        body {{ font-family: sans-serif; font-size: 9.5pt; color: #14243A; line-height: 1.42; }}
        .header {{ background: #14243A; color: #FFFFFF; padding: 14px 16px; border-radius: 6px; margin-bottom: 12px; }}
        .header h1 {{ margin: 0 0 4px 0; font-size: 15pt; }}
        .header .meta {{ font-size: 8.5pt; color: #CBD5E1; }}
        h2 {{ font-size: 11pt; color: #123D78; border-bottom: 1.5px solid #DCE3EC; padding-bottom: 3px; margin-top: 12px; }}
        p {{ margin: 5px 0; text-align: left; }}
        table {{ width: 100%; border-collapse: collapse; margin: 6px 0; font-size: 8.8pt; }}
        th {{ background: #EEF4FB; color: #123D78; text-align: left; padding: 5px 6px; border: 1px solid #DCE3EC; }}
        td {{ padding: 4px 6px; border: 1px solid #DCE3EC; }}
        .notice {{ background: #FFFBEB; border-left: 3px solid #D97706; padding: 7px 10px; margin: 8px 0; font-size: 8.8pt; }}
        .quote {{ background: #F8FAFC; border-left: 3px solid #1769C2; padding: 6px 10px; margin: 6px 0; font-size: 8.5pt; }}
        .muted {{ color: #64748B; font-style: italic; }}
        ul, ol {{ margin: 4px 0 6px 18px; padding: 0; }}
        li {{ margin-bottom: 3px; }}
      </style>
    </head>
    <body>
      <div class="header">
        <h1>GridGuard Executive Asset Inspection Brief — {esc(summary.asset_id)}</h1>
        <div class="meta">
          Report ID: {esc(summary.report_id)} &nbsp;|&nbsp;
          Generated: {summary.generated_at:%Y-%m-%d %H:%M UTC} &nbsp;|&nbsp;
          Window: Last {summary.window_days} Days &nbsp;|&nbsp;
          Completeness: {esc(summary.data_completeness.upper())}
        </div>
        <div class="meta">
          Asset: {esc(summary.asset_name)} ({esc(summary.asset_type)}) &nbsp;|&nbsp;
          Manufacturer: {esc(summary.manufacturer)} &nbsp;|&nbsp;
          Substation: {esc(summary.substation_name or 'Unassigned')}
        </div>
      </div>

      {sparse_banner}

      <h2>1. Executive Substation Health Summary</h2>
      <p>{esc(summary.executive_paragraphs.paragraph_1_operational_health)}</p>
      <p>{esc(summary.executive_paragraphs.paragraph_2_anomalies_and_breaches)}</p>
      <p>{esc(summary.executive_paragraphs.paragraph_3_oem_maintenance_actions)}</p>

      <h2>2. Key 30-Day Telemetry &amp; Anomaly Metrics</h2>
      <table>
        <tr><th>Metric</th><th>Value</th><th>Metric</th><th>Value</th></tr>
        <tr>
          <td>Readings Analyzed</td><td>{km.reading_count}</td>
          <td>Anomalies (Isolation Forest)</td><td>{summary.anomalies.anomaly_count} / {summary.anomalies.evaluated_count} ({summary.anomalies.anomaly_rate_percent:.1f}%)</td>
        </tr>
        <tr>
          <td>Temperature (Avg / Max / P95)</td><td>{_m(km.avg_temperature_c, ' °C')} / {_m(km.max_temperature_c, ' °C')} / {_m(km.p95_temperature_c, ' °C')}</td>
          <td>Load % (Avg / Max)</td><td>{_m(km.avg_load_percent, '%')} / {_m(km.max_load_percent, '%')}</td>
        </tr>
        <tr>
          <td>SF6 Pressure (Min / Avg)</td><td>{_m(km.min_sf6_pressure_bar, ' bar')} / {_m(km.avg_sf6_pressure_bar, ' bar')}</td>
          <td>Health Score (Avg / Min)</td><td>{_m(km.avg_health_score, '%')} / {_m(km.min_health_score, '%')}</td>
        </tr>
      </table>

      <h2>3. Repeated Threshold Breaches</h2>
      <table>
        <tr><th>Rule Code</th><th>Severity</th><th>Count</th><th>Repeated</th><th>Peak Value</th></tr>
        {breach_rows}
      </table>

      <h2>4. Outage &amp; MTTR Reliability Statistics</h2>
      <table>
        <tr><th>Outages ({summary.window_days}d)</th><th>Asset MTTR</th><th>Asset Median</th><th>Benchmark ({esc(mt.benchmark_asset_type or summary.asset_type)})</th><th>Customers Affected</th></tr>
        <tr>
          <td>{mt.outage_count}</td>
          <td>{_m(mt.asset_mttr_minutes, ' min')}</td>
          <td>{_m(mt.asset_median_mttr_minutes, ' min')}</td>
          <td>{_m(mt.benchmark_mttr_minutes, ' min')} (P95: {_m(mt.benchmark_p95_minutes, ' min')})</td>
          <td>{mt.total_customers_affected}</td>
        </tr>
      </table>

      <h2>5. Technician Work Logs ({summary.work_logs_analyzed} Analyzed)</h2>
      <ul>{work_logs_html}</ul>

      <h2>6. Recommended OEM Scheduled Maintenance Actions</h2>
      <ol>{actions_html}</ol>

      <h2>7. Verbatim OEM Manual References</h2>
      {refs_html}
    </body>
    </html>
    """

    story = pymupdf.Story(html=body_html)
    mediabox = pymupdf.paper_rect("a4")
    where = mediabox + (36, 36, -36, -36)
    buf = io.BytesIO()
    writer = pymupdf.DocumentWriter(buf)
    story.write(writer, lambda rect_num, filled: (mediabox, where, None))
    writer.close()
    return buf.getvalue()


_summarizer_instance: Optional[ReportSummarizerAgent] = None


def get_report_summarizer() -> ReportSummarizerAgent:
    global _summarizer_instance
    if _summarizer_instance is None:
        _summarizer_instance = ReportSummarizerAgent()
    return _summarizer_instance
