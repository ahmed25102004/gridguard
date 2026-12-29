"""
GridGuard AI - Inspection Report Summarizer Prompt Templates & Markdown Formatter
Sprint 7 — Student 4: AI Engineer 2 (RAG Assistant & Anomaly Detection)

Provides:
  * Token-budgeted operational context compaction (`estimate_tokens`, `compact_context`)
  * LangChain `PromptTemplate` synthesizing raw telemetry, anomalies, breaches,
    MTTR stats, technician work logs, and verbatim OEM manual excerpts into a
    strictly grounded 3-paragraph executive substation health summary.
  * Output parser validating the 3-paragraph contract.
  * Structured Markdown brief formatter containing key metric tables, MTTR stats,
    anomaly/breach highlights, work log summaries, and verbatim OEM references.
"""
from __future__ import annotations

import re
from typing import List, Optional, Tuple

from langchain_core.prompts import PromptTemplate

from ..schemas.summary import (
    AnomalySummary,
    ExecutiveSummaryParagraphs,
    MTTRSummary,
    MetricSummary,
    RepeatedBreachSummary,
    VerbatimManualReference,
)

# Conservative character-to-token ratio (~4 chars/token) for fast budget enforcement
DEFAULT_MAX_CONTEXT_TOKENS = 1350


def estimate_tokens(text: str) -> int:
    """Fast deterministic token estimator (~4 chars per token) with zero API overhead."""
    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)


def truncate_to_token_budget(text: str, max_tokens: int) -> str:
    """Trim text cleanly on word boundary to stay strictly within `max_tokens`."""
    if max_tokens <= 0:
        return ""
    char_limit = max_tokens * 4
    if len(text) <= char_limit:
        return text
    trimmed = text[: max(0, char_limit - 3)].rsplit(" ", 1)[0]
    return f"{trimmed}..."


EXECUTIVE_SUMMARY_TEMPLATE_TEXT = """You are a Senior Substation Reliability & Maintenance AI Engineer for GridGuard.

TASK:
Synthesize the verified operational telemetry, detected anomalies, repeated threshold breaches, outage MTTR statistics, technician work logs, and OEM manual excerpts below into an executive substation asset health summary.

STRICT GROUNDING & FORMAT RULES:
1. Base EVERY statement STRICTLY on the retrieved asset logs, computed statistics, and verbatim OEM manual excerpts provided below. NEVER invent sensor readings, outage durations, torque values, setpoints, or maintenance intervals.
2. Output EXACTLY THREE (3) concise, executive-grade paragraphs using the exact section markers:
   [PARAGRAPH_1]
   (Asset identity, 30-day operational telemetry posture, health score trajectory, and data-completeness note if sparse.)
   [PARAGRAPH_2]
   (Detected Isolation Forest anomalies, repeated threshold breaches, outage/MTTR performance vs benchmark, and technician work log findings.)
   [PARAGRAPH_3]
   (Recommended OEM scheduled maintenance and corrective actions grounded ONLY in the retrieved OEM excerpts, citing exact `[Document: <name>, Page: <page>]` references. If no OEM excerpts were retrieved, state that explicitly and recommend uploading/linking the OEM manual.)
3. Keep the entire response concise and within {max_tokens} tokens.
4. Write in {language_name}.

--- ASSET PROFILE ---
Asset: {asset_id} ({asset_name}) | Type: {asset_type} | Manufacturer: {manufacturer} | Substation: {substation_name}
Inspection Window: Last {window_days} days | Data Completeness: {data_completeness}
{sparse_notice_line}

--- COMPUTED 30-DAY TELEMETRY & ANOMALY SUMMARY ---
{metrics_block}

--- REPEATED THRESHOLD BREACHES ---
{breaches_block}

--- OUTAGE & MTTR STATISTICS ---
{mttr_block}

--- TECHNICIAN WORK LOGS ({work_logs_count} total) ---
{work_logs_block}

--- VERBATIM OEM MANUAL EXCERPTS ---
{oem_excerpts_block}

Generate the 3-paragraph executive summary now using [PARAGRAPH_1], [PARAGRAPH_2], and [PARAGRAPH_3]:"""


EXECUTIVE_SUMMARY_PROMPT = PromptTemplate(
    input_variables=[
        "max_tokens",
        "language_name",
        "asset_id",
        "asset_name",
        "asset_type",
        "manufacturer",
        "substation_name",
        "window_days",
        "data_completeness",
        "sparse_notice_line",
        "metrics_block",
        "breaches_block",
        "mttr_block",
        "work_logs_count",
        "work_logs_block",
        "oem_excerpts_block",
    ],
    template=EXECUTIVE_SUMMARY_TEMPLATE_TEXT,
)


def build_compacted_prompt_inputs(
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
    repeated_breaches: List[RepeatedBreachSummary],
    mttr: MTTRSummary,
    work_logs_count: int,
    work_log_highlights: List[str],
    verbatim_refs: List[VerbatimManualReference],
    max_tokens: int,
    language: str = "en",
    max_context_tokens: int = DEFAULT_MAX_CONTEXT_TOKENS,
) -> dict:
    """
    Assemble compacted, token-budgeted inputs for `EXECUTIVE_SUMMARY_PROMPT`.
    Guarantees the rendered prompt stays strictly bounded for <3.5s LLM synthesis.
    """
    def _fmt(v: Optional[float], unit: str = "") -> str:
        return f"{v:.2f}{unit}" if v is not None else "Not recorded"

    metrics_lines = [
        f"Readings: {metrics.reading_count}",
        f"Temperature: avg={_fmt(metrics.avg_temperature_c, '°C')}, max={_fmt(metrics.max_temperature_c, '°C')}, p95={_fmt(metrics.p95_temperature_c, '°C')}",
        f"Load: avg={_fmt(metrics.avg_load_percent, '%')}, max={_fmt(metrics.max_load_percent, '%')}",
        f"SF6 Pressure: min={_fmt(metrics.min_sf6_pressure_bar, ' bar')}, avg={_fmt(metrics.avg_sf6_pressure_bar, ' bar')}",
        f"Health Score: avg={_fmt(metrics.avg_health_score, '%')}, min={_fmt(metrics.min_health_score, '%')}; Max Failure Prob: {_fmt(metrics.max_failure_probability)}",
        (
            f"Anomalies: {anomalies.anomaly_count}/{anomalies.evaluated_count} readings "
            f"({anomalies.anomaly_rate_percent:.1f}%), dominant={anomalies.dominant_anomaly_types or 'none'}"
        ),
    ]
    metrics_block = "\n".join(metrics_lines)

    if repeated_breaches:
        breaches_block = "\n".join(
            f"- {b.rule_code} ({b.severity}): {b.count}x"
            + (f" [max={b.max_value:.2f}]" if b.max_value is not None else "")
            + (" [REPEATED]" if b.repeated else "")
            for b in repeated_breaches[:8]
        )
    else:
        breaches_block = "No threshold breaches recorded in this window."

    mttr_lines = [
        f"Asset Outages ({window_days}d): {mttr.outage_count}, Customers Affected: {mttr.total_customers_affected}",
        f"Asset MTTR: mean={_fmt(mttr.asset_mttr_minutes, ' min')}, median={_fmt(mttr.asset_median_mttr_minutes, ' min')}, dominant_cause={mttr.dominant_outage_cause or 'None'}",
        f"Benchmark ({mttr.benchmark_asset_type or asset_type}): mean={_fmt(mttr.benchmark_mttr_minutes, ' min')}, P95={_fmt(mttr.benchmark_p95_minutes, ' min')}",
    ]
    mttr_block = "\n".join(mttr_lines)

    work_logs_raw = (
        "\n".join(f"- {item}" for item in work_log_highlights[:6])
        if work_log_highlights
        else "No technician work logs recorded in this window."
    )
    work_logs_block = truncate_to_token_budget(work_logs_raw, max_tokens=260)

    if verbatim_refs:
        oem_lines = []
        for idx, ref in enumerate(verbatim_refs[:4], start=1):
            page_str = (
                f"Page {ref.page_num} (printed p.{ref.printed_page})"
                if ref.printed_page and ref.printed_page != ref.page_num
                else f"Page {ref.page_num}"
            )
            snippet = truncate_to_token_budget(ref.verbatim_excerpt.replace("\n", " "), max_tokens=110)
            oem_lines.append(
                f"[{idx}] Document: {ref.document_name} | Manual ID: {ref.manual_id} | {page_str} "
                f"| Manufacturer: {ref.manufacturer}\n    Verbatim: \"{snippet}\""
            )
        oem_excerpts_block = truncate_to_token_budget("\n".join(oem_lines), max_tokens=520)
    else:
        oem_excerpts_block = "No verified OEM manual excerpts retrieved for this asset."

    # Guard overall context budget
    total_context = "\n".join([metrics_block, breaches_block, mttr_block, work_logs_block, oem_excerpts_block])
    if estimate_tokens(total_context) > max_context_tokens:
        oem_excerpts_block = truncate_to_token_budget(oem_excerpts_block, max_tokens=320)
        work_logs_block = truncate_to_token_budget(work_logs_block, max_tokens=180)

    return {
        "max_tokens": max_tokens,
        "language_name": "Arabic (preserving technical units, asset codes, and verbatim English citations)"
        if language == "ar"
        else "English",
        "asset_id": asset_id,
        "asset_name": asset_name,
        "asset_type": asset_type,
        "manufacturer": manufacturer,
        "substation_name": substation_name or "Unassigned Substation",
        "window_days": window_days,
        "data_completeness": data_completeness.upper(),
        "sparse_notice_line": f"Notice: {sparse_data_notice}" if sparse_data_notice else "",
        "metrics_block": metrics_block,
        "breaches_block": breaches_block,
        "mttr_block": mttr_block,
        "work_logs_count": work_logs_count,
        "work_logs_block": work_logs_block,
        "oem_excerpts_block": oem_excerpts_block,
    }


def parse_three_paragraph_output(raw_text: str) -> Optional[ExecutiveSummaryParagraphs]:
    """
    Parse LLM response containing `[PARAGRAPH_1]`, `[PARAGRAPH_2]`, `[PARAGRAPH_3]`
    markers (or 3 clean blank-line-separated paragraphs). Returns None if malformed.
    """
    if not raw_text or not raw_text.strip():
        return None
    text = raw_text.strip()

    m1 = re.search(r"\[PARAGRAPH_1\]\s*(.*?)\s*(?=\[PARAGRAPH_2\]|$)", text, re.DOTALL | re.IGNORECASE)
    m2 = re.search(r"\[PARAGRAPH_2\]\s*(.*?)\s*(?=\[PARAGRAPH_3\]|$)", text, re.DOTALL | re.IGNORECASE)
    m3 = re.search(r"\[PARAGRAPH_3\]\s*(.*?)\s*$", text, re.DOTALL | re.IGNORECASE)

    if m1 and m2 and m3:
        p1 = " ".join(m1.group(1).split())
        p2 = " ".join(m2.group(1).split())
        p3 = " ".join(m3.group(1).split())
        if p1 and p2 and p3:
            return ExecutiveSummaryParagraphs(
                paragraph_1_operational_health=p1,
                paragraph_2_anomalies_and_breaches=p2,
                paragraph_3_oem_maintenance_actions=p3,
            )

    # Fallback: split into non-empty non-heading paragraphs
    blocks = [
        " ".join(b.split())
        for b in re.split(r"\n\s*\n+", text)
        if b.strip() and not b.strip().startswith("#")
    ]
    if len(blocks) >= 3:
        return ExecutiveSummaryParagraphs(
            paragraph_1_operational_health=blocks[0],
            paragraph_2_anomalies_and_breaches=blocks[1],
            paragraph_3_oem_maintenance_actions=" ".join(blocks[2:]),
        )
    return None


def render_structured_markdown_brief(
    *,
    report_id: str,
    generated_at_iso: str,
    asset_id: str,
    asset_name: str,
    asset_type: str,
    manufacturer: str,
    model_number: Optional[str],
    substation_name: Optional[str],
    window_days: int,
    data_completeness: str,
    sparse_data_notice: Optional[str],
    paragraphs: ExecutiveSummaryParagraphs,
    metrics: MetricSummary,
    anomalies: AnomalySummary,
    repeated_breaches: List[RepeatedBreachSummary],
    mttr: MTTRSummary,
    work_logs_analyzed: int,
    work_log_highlights: List[str],
    recommended_actions: List[str],
    verbatim_references: List[VerbatimManualReference],
) -> str:
    """Format the full inspection brief as a structured, audit-ready Markdown document."""

    def _m(val: Optional[float], suffix: str = "") -> str:
        return f"{val:.2f}{suffix}" if val is not None else "N/A"

    lines: List[str] = [
        f"# Executive Asset Inspection Brief — {asset_id}",
        "",
        f"**Report ID:** `{report_id}` | **Generated:** `{generated_at_iso}` | **Window:** Last {window_days} days",
        f"**Asset:** {asset_name} (`{asset_id}`) | **Type:** {asset_type} | **Manufacturer:** {manufacturer}"
        + (f" | **Model:** {model_number}" if model_number else "")
        + (f" | **Substation:** {substation_name}" if substation_name else ""),
        f"**Data Completeness:** `{data_completeness.upper()}`",
        "",
    ]

    if sparse_data_notice:
        lines.extend([f"> **Data Completeness Notice:** {sparse_data_notice}", ""])

    lines.extend([
        "## Executive Health Summary",
        "",
        paragraphs.paragraph_1_operational_health,
        "",
        paragraphs.paragraph_2_anomalies_and_breaches,
        "",
        paragraphs.paragraph_3_oem_maintenance_actions,
        "",
        "## Key Metric Summary (30-Day Telemetry)",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        f"| Telemetry Readings Analyzed | {metrics.reading_count} |",
        f"| Temperature (Avg / Max / P95) | {_m(metrics.avg_temperature_c, ' °C')} / {_m(metrics.max_temperature_c, ' °C')} / {_m(metrics.p95_temperature_c, ' °C')} |",
        f"| Load Percentage (Avg / Max) | {_m(metrics.avg_load_percent, '%')} / {_m(metrics.max_load_percent, '%')} |",
        f"| SF6 Gas Pressure (Min / Avg) | {_m(metrics.min_sf6_pressure_bar, ' bar')} / {_m(metrics.avg_sf6_pressure_bar, ' bar')} |",
        f"| Asset Health Score (Avg / Min) | {_m(metrics.avg_health_score, '%')} / {_m(metrics.min_health_score, '%')} |",
        f"| Peak Predicted Failure Probability | {_m(metrics.max_failure_probability)} |",
        f"| Detected Anomalies (Isolation Forest) | {anomalies.anomaly_count} / {anomalies.evaluated_count} ({anomalies.anomaly_rate_percent:.1f}%) |",
        "",
        "## Detected Anomalies & Repeated Threshold Breaches",
        "",
    ])

    if anomalies.highlights:
        for h in anomalies.highlights:
            lines.append(f"- **Anomaly:** {h}")
    else:
        lines.append("- No multivariate telemetry anomalies detected in the evaluated readings.")

    if repeated_breaches:
        lines.extend([
            "",
            "| Rule Code | Severity | Occurrences | Repeated | Peak Metric |",
            "| --- | --- | ---: | :---: | --- |",
        ])
        for b in repeated_breaches:
            peak = _m(b.max_value) if b.max_value is not None else "N/A"
            lines.append(
                f"| `{b.rule_code}` | {b.severity} | {b.count} | {'Yes' if b.repeated else 'No'} | {peak} |"
            )
    else:
        lines.append("- No SCADA threshold breaches recorded during this window.")

    lines.extend([
        "",
        "## Outage & MTTR Statistics",
        "",
        "| Reliability Metric | Asset Window | Benchmark Reference |",
        "| --- | --- | --- |",
        f"| Outage Events | {mttr.outage_count} | {mttr.benchmark_asset_type or asset_type} Fleet |",
        f"| Mean Time to Repair (MTTR) | {_m(mttr.asset_mttr_minutes, ' min')} | {_m(mttr.benchmark_mttr_minutes, ' min')} |",
        f"| Median / P95 Restoration | {_m(mttr.asset_median_mttr_minutes, ' min')} (median) | {_m(mttr.benchmark_p95_minutes, ' min')} (P95) |",
        f"| Customers Affected | {mttr.total_customers_affected} | — |",
        f"| Dominant Outage Cause | {mttr.dominant_outage_cause or 'None recorded'} | — |",
        "",
        f"## Technician Work Logs ({work_logs_analyzed} Analyzed)",
        "",
    ])

    if work_log_highlights:
        for item in work_log_highlights:
            lines.append(f"- {item}")
    else:
        lines.append("- No technician work orders or field repair logs recorded in this period.")

    lines.extend(["", "## Recommended OEM Scheduled Maintenance Actions", ""])
    if recommended_actions:
        for idx, act in enumerate(recommended_actions, start=1):
            lines.append(f"{idx}. {act}")
    else:
        lines.append("1. No specific OEM maintenance action could be verified from indexed manuals.")

    lines.extend(["", "## Verbatim OEM Manual References", ""])
    if verbatim_references:
        for ref in verbatim_references:
            page_tag = (
                f"PDF Page {ref.page_num} (Printed p.{ref.printed_page})"
                if ref.printed_page and ref.printed_page != ref.page_num
                else f"Page {ref.page_num}"
            )
            sec = f" — *{ref.section_title}*" if ref.section_title else ""
            lines.append(
                f"- **`[{ref.document_name} | Manual ID: {ref.manual_id} | {page_tag}]`** ({ref.manufacturer}){sec}"
            )
            clean_quote = ref.verbatim_excerpt.strip().replace("\n", "\n  > ")
            lines.append(f"  > {clean_quote}")
    else:
        lines.append(
            "- *No verified OEM manual excerpts matched this asset. Upload and link the manufacturer's PDF manual in OEM K-Base to enable verbatim maintenance citations.*"
        )

    return "\n".join(lines).strip() + "\n"
