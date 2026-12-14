"""
GridGuard AI - Retrieval Relevance & Claim-Support Validation

Validates whether retrieved manual passages actually answer the user's question
(by intent, discriminating topic terms, and section relevance) BEFORE passing
context to Gemini or marking an answer as verified.
"""

from __future__ import annotations

from enum import Enum
import re
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple
from pydantic import BaseModel, Field

from .query_understanding import EQUIPMENT_STOPWORDS, QueryIntent, QueryUnderstandingResult


DEFAULT_RELEVANCE_THRESHOLD = 0.45


class VerificationStatus(str, Enum):
    VERIFIED_MANUAL_ANSWER = "Verified Manual Answer"
    PARTIALLY_SUPPORTED = "Partially Supported"
    GENERAL_KNOWLEDGE_ANSWER = "General Knowledge Answer"
    INSUFFICIENT_EVIDENCE = "Insufficient Evidence"
    RETRIEVAL_FAILED = "Retrieval Failed"


_TOC_DOT_LINE_RE = re.compile(r"\.{5,}\s*\d+")

_PRINCIPLE_SIGNALS = (
    "electromagnetic induction",
    "mutual induction",
    "magnetic flux",
    "faraday",
    "voltage transformation",
    "step up",
    "step down",
    "step-up",
    "step-down",
    "primary winding",
    "secondary winding",
    "turns ratio",
    "transfers electrical energy",
    "transfer electrical energy",
    "alternating magnetic",
)

_MAINTENANCE_ONLY_SIGNALS = (
    "recommended maintenance schedule",
    "clean if necessary",
    "marshaling box",
    "marshalling box",
    "dry cloth",
    "paint-work",
    "fastening bolts",
    "arrangement for transportation",
    "unloading & handling",
    "oil samples from tank bottom",
    "unskilled",
    "liability of raychem",
    "disclaimer",
    "supervision of a competent electrical engineer",
)

_TRANSPORT_SIGNALS = (
    "arrangement for transportation",
    "dispatched in clean & dry condition",
    "unloading & handling",
    "unloading",
    "handling & storage",
    "lifting lugs",
    "lifting procedure",
    "crane sling",
    "transit damage",
)

_ACTION_TERMS = {
    "inspect", "inspected", "inspection", "check", "checked", "clean", "cleaned",
    "cleaning", "examine", "test", "testing", "verify", "tighten", "replace",
    "repair", "replenish", "drain", "filter", "monitor", "lubricate", "wipe",
    "remove", "stain", "stains", "dirt", "crack", "cracks", "leak", "leakage",
    "install", "commission", "commissioning", "operate", "operating", "handle",
    "handling", "lift", "lifting", "fill", "filling", "settle", "vent", "torque",
    "select", "selectable", "adjust", "lockout", "isolate", "isolated", "earthing",
}

_CAUSAL_THERMAL_TERMS = {
    "overheating", "overheat", "temperature", "rise", "heated", "cooling",
    "ventilation", "air", "inlets", "outlets", "exhaust", "fan", "fans",
    "radiator", "overload", "overloading", "fluctuating", "ambient", "winding",
    "oil", "trip", "alarm", "short", "fault", "arcing", "blocked", "level",
}


class ChunkRelevanceAssessment(BaseModel):
    """Per-chunk topic, intent, and non-equipment evidence assessment."""

    chunk_id: str = ""
    document_name: str = ""
    page_num: int = 1
    is_relevant: bool
    relevance_score: float = Field(..., ge=0.0, le=1.0)
    topic_coverage: float = Field(..., ge=0.0, le=1.0)
    matched_topics: List[str] = Field(default_factory=list)
    matched_entities: List[str] = Field(default_factory=list)
    is_toc_or_boilerplate: bool = False
    is_mismatched_section: bool = False
    rejection_reason: Optional[str] = None


class RetrievalRelevanceReport(BaseModel):
    """Aggregate validation verdict over retrieved candidate chunks."""

    has_relevant_evidence: bool
    relevant_count: int
    rejected_count: int
    max_relevance_score: float = Field(..., ge=0.0, le=1.0)
    covered_comparison_entities: List[str] = Field(default_factory=list)
    missing_comparison_entities: List[str] = Field(default_factory=list)
    is_partial_comparison: bool = False
    status_reason: str = ""
    assessments: List[ChunkRelevanceAssessment] = Field(default_factory=list)


_ADMIN_BOILERPLATE_SIGNALS = (
    "warranty terms & conditions",
    "photographic evidence of the issue",
    "liability for damages arising out of",
    "disclaimer & warning",
)


def _is_toc_chunk(text: str) -> bool:
    toc_lines = _TOC_DOT_LINE_RE.findall(text or "")
    if len(toc_lines) >= 2:
        return True
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    if lines and sum(1 for ln in lines if "......" in ln) >= max(2, len(lines) // 2):
        return True
    return False


def _extract_chunk_fields(item: Any) -> Tuple[str, str, Dict[str, Any], float, float]:
    if isinstance(item, dict):
        meta = dict(item.get("metadata") or {})
        text = str(item.get("text") or item.get("excerpt") or item.get("chunk_text") or "").strip()
        cid = str(item.get("chunk_id") or "")
        dense = float(item.get("dense_score") or item.get("similarity_score") or 0.0)
        bm25 = float(item.get("bm25_score") or 0.0)
        return cid, text, meta, dense, bm25
    if hasattr(item, "model_dump"):
        data = item.model_dump()
        meta = dict(data.get("metadata") or {})
        if not meta:
            meta = {
                k: data.get(k)
                for k in ("document_name", "manual_id", "manufacturer", "asset_type", "page_num")
                if data.get(k) is not None
            }
        text = str(data.get("text") or data.get("excerpt") or "").strip()
        cid = str(data.get("chunk_id") or "")
        dense = float(data.get("dense_score") or data.get("similarity_score") or 0.0)
        bm25 = float(data.get("bm25_score") or 0.0)
        return cid, text, meta, dense, bm25
    return "", str(item), {}, 0.0, 0.0


def validate_chunk_relevance(
    chunk_text: str,
    metadata: Dict[str, Any],
    qu: QueryUnderstandingResult,
    *,
    chunk_id: str = "",
    dense_score: Optional[float] = None,
    bm25_score: Optional[float] = None,
    min_relevance_score: float = DEFAULT_RELEVANCE_THRESHOLD,
) -> ChunkRelevanceAssessment:
    """
    Evaluate whether a single chunk substantively answers the question's intent
    and topic rather than merely containing the equipment noun.
    """
    text = (chunk_text or "").strip()
    text_low = text.lower()
    doc_name = str(metadata.get("document_name") or metadata.get("filename") or "Unknown")
    page_num = int(metadata.get("page_num") or 1)
    combined_meta = " ".join(
        str(metadata.get(k) or "")
        for k in ("document_name", "manual_id", "manufacturer", "asset_type", "section_header")
    ).lower()

    if not text:
        return ChunkRelevanceAssessment(
            chunk_id=chunk_id,
            document_name=doc_name,
            page_num=page_num,
            is_relevant=False,
            relevance_score=0.0,
            topic_coverage=0.0,
            rejection_reason="Empty chunk text.",
        )

    is_toc = _is_toc_chunk(text)
    if is_toc:
        return ChunkRelevanceAssessment(
            chunk_id=chunk_id,
            document_name=doc_name,
            page_num=page_num,
            is_relevant=False,
            relevance_score=0.05,
            topic_coverage=0.0,
            is_toc_or_boilerplate=True,
            rejection_reason="Table of contents index without explanatory technical evidence.",
        )

    if any(sig in text_low for sig in _ADMIN_BOILERPLATE_SIGNALS) and not any(
        w in qu.original_query.lower() for w in ("warranty", "liability", "disclaimer")
    ):
        return ChunkRelevanceAssessment(
            chunk_id=chunk_id,
            document_name=doc_name,
            page_num=page_num,
            is_relevant=False,
            relevance_score=0.08,
            topic_coverage=0.0,
            is_toc_or_boilerplate=True,
            rejection_reason="Administrative warranty/disclaimer boilerplate rather than technical evidence.",
        )

    # Check if an explicit undocumented model identifier was requested
    if qu.model_identifiers:
        haystack = f"{text_low} {combined_meta}"
        missing_models = [m for m in qu.model_identifiers if m not in haystack]
        if missing_models:
            return ChunkRelevanceAssessment(
                chunk_id=chunk_id,
                document_name=doc_name,
                page_num=page_num,
                is_relevant=False,
                relevance_score=0.10,
                topic_coverage=0.0,
                rejection_reason=f"Requested model {', '.join(missing_models)} is not documented in this passage.",
            )

    # Mismatched section detection (e.g. tank transport for overheating/maintenance, or maintenance for operating principle)
    is_mismatched = False
    for hint in qu.disallowed_section_hints:
        if hint in text_low[:220] and hint not in qu.original_query.lower():
            is_mismatched = True
            break

    # Intent-specific validation rules
    if qu.intent == QueryIntent.OPERATING_PRINCIPLE:
        has_principle = any(sig in text_low for sig in _PRINCIPLE_SIGNALS)
        is_maint_boilerplate = any(sig in text_low for sig in _MAINTENANCE_ONLY_SIGNALS)
        if not has_principle:
            reason = (
                "Passage covers maintenance/installation details rather than transformer operating principle."
                if (is_maint_boilerplate or is_mismatched)
                else "Passage does not explain fundamental operating principle or energy/voltage transformation."
            )
            return ChunkRelevanceAssessment(
                chunk_id=chunk_id,
                document_name=doc_name,
                page_num=page_num,
                is_relevant=False,
                relevance_score=0.18,
                topic_coverage=0.0,
                is_mismatched_section=True,
                rejection_reason=reason,
            )
        matched_sigs = [sig for sig in _PRINCIPLE_SIGNALS if sig in text_low]
        score = min(1.0, 0.55 + 0.12 * len(matched_sigs))
        return ChunkRelevanceAssessment(
            chunk_id=chunk_id,
            document_name=doc_name,
            page_num=page_num,
            is_relevant=score >= min_relevance_score,
            relevance_score=round(score, 4),
            topic_coverage=1.0,
            matched_topics=matched_sigs[:5],
        )

    if qu.intent == QueryIntent.FAULT_DIAGNOSIS:
        # Reject shipping/transport/handling passages unless query asks about transport
        if any(sig in text_low for sig in _TRANSPORT_SIGNALS) and "transport" not in qu.original_query.lower():
            return ChunkRelevanceAssessment(
                chunk_id=chunk_id,
                document_name=doc_name,
                page_num=page_num,
                is_relevant=False,
                relevance_score=0.12,
                topic_coverage=0.0,
                is_mismatched_section=True,
                rejection_reason="Passage discusses equipment transportation/handling rather than fault diagnosis.",
            )

        topic_pool = [
            t for t in qu.topic_keywords
            if t not in EQUIPMENT_STOPWORDS and t not in {"cause", "causes", "fault", "problem"}
        ]
        matched = [t for t in topic_pool if t in text_low]
        syn_matched = [s for s in qu.synonym_expansions if s in text_low]
        thermal_hits = [t for t in _CAUSAL_THERMAL_TERMS if t in text_low]

        if "overheat" in qu.original_query.lower() or "سخونة" in qu.original_query:
            has_thermal_substance = any(
                k in text_low
                for k in (
                    "overheat", "temperature rise", "temp rise", "temp.", "heated air",
                    "cool the", "air inlets", "exhaust fan", "ambient temp",
                    "oil / winding temp", "temperature indicator", "winding temp",
                    "winding temperature", "fluctuating load", "cooling",
                )
            )
            if not has_thermal_substance:
                return ChunkRelevanceAssessment(
                    chunk_id=chunk_id,
                    document_name=doc_name,
                    page_num=page_num,
                    is_relevant=False,
                    relevance_score=0.22,
                    topic_coverage=0.15,
                    is_mismatched_section=is_mismatched,
                    rejection_reason="Passage does not address thermal overheating, temperature rise, or cooling causes.",
                )
            cov = min(1.0, (len(set(matched + syn_matched)) + 0.5 * len(thermal_hits)) / 3.0)
            score = min(1.0, 0.45 + 0.35 * cov + 0.20 * max(0.0, float(dense_score or 0.0)))
            return ChunkRelevanceAssessment(
                chunk_id=chunk_id,
                document_name=doc_name,
                page_num=page_num,
                is_relevant=score >= min_relevance_score,
                relevance_score=round(score, 4),
                topic_coverage=round(cov, 4),
                matched_topics=list(dict.fromkeys([*matched, *syn_matched, *thermal_hits[:4]]))[:6],
            )

        cov = (len(matched) + 0.6 * len(syn_matched)) / max(1.0, float(len(topic_pool)))
        cov = min(1.0, cov)
        score = min(1.0, 0.35 + 0.45 * cov + 0.20 * max(0.0, float(dense_score or 0.0)))
        ok = score >= min_relevance_score and (len(matched) >= 1 or len(syn_matched) >= 2) and not is_mismatched
        return ChunkRelevanceAssessment(
            chunk_id=chunk_id,
            document_name=doc_name,
            page_num=page_num,
            is_relevant=ok,
            relevance_score=round(score, 4),
            topic_coverage=round(cov, 4),
            matched_topics=list(dict.fromkeys([*matched, *syn_matched]))[:6],
            rejection_reason=None if ok else "Insufficient fault-diagnosis topic overlap.",
        )

    if qu.intent == QueryIntent.MAINTENANCE_PROCEDURE:
        if any(sig in text_low for sig in _TRANSPORT_SIGNALS) and not any(
            k in qu.original_query.lower() for k in ("transport", "unload", "lift", "lifting", "handle", "handling", "receipt", "storage")
        ):
            return ChunkRelevanceAssessment(
                chunk_id=chunk_id,
                document_name=doc_name,
                page_num=page_num,
                is_relevant=False,
                relevance_score=0.15,
                topic_coverage=0.0,
                is_mismatched_section=True,
                rejection_reason="Transportation/handling section is not a maintenance procedure.",
            )

        topic_pool = [
            t for t in qu.topic_keywords
            if t not in EQUIPMENT_STOPWORDS
        ]
        matched = [t for t in topic_pool if t in text_low or (len(t) > 4 and t[:4] in text_low)]
        syn_matched = [s for s in qu.synonym_expansions if s in text_low]
        action_hits = [a for a in _ACTION_TERMS if a in text_low]

        # When query targets a specific component (e.g. bushing), require that component or close synonym
        component_terms = [t for t in topic_pool if t not in _ACTION_TERMS]
        component_hit = (
            not component_terms
            or any(c in text_low or (len(c) > 4 and c[:4] in text_low) for c in component_terms)
            or any(s in text_low for s in syn_matched)
        )
        has_action = len(action_hits) >= 1 or (float(dense_score or 0.0) >= 0.72)
        cov = min(1.0, (len(matched) + 0.5 * len(syn_matched)) / max(1.0, float(len(topic_pool))))
        score = min(1.0, 0.25 + 0.45 * cov + 0.15 * min(1.0, len(action_hits) / 2.0) + 0.20 * max(0.0, float(dense_score or 0.0)))
        ok = (component_hit and has_action and score >= min_relevance_score) or (
            float(dense_score or 0.0) >= 0.72 and cov >= 0.35 and not is_mismatched
        )
        return ChunkRelevanceAssessment(
            chunk_id=chunk_id,
            document_name=doc_name,
            page_num=page_num,
            is_relevant=ok,
            relevance_score=round(score, 4),
            topic_coverage=round(cov, 4),
            matched_topics=list(dict.fromkeys([*matched, *action_hits[:3]]))[:6],
            rejection_reason=None if ok else "Passage lacks both target component and actionable inspection procedure.",
        )

    if qu.intent == QueryIntent.TECHNICAL_COMPARISON and qu.comparison_entities:
        matched_entities: List[str] = []
        for ent in qu.comparison_entities:
            exp = [ent, *_DOMAIN_SYNONYMS_FOR_COMPARE.get(ent, [])]
            if any(tok in text_low for tok in exp):
                matched_entities.append(ent)

        # Require substantive operational detail, not just an incidental acronym mention in an electrical rule
        has_explanatory_detail = any(
            k in text_low
            for k in (
                "off-circuit", "on-load", "under load", "isolated", "arcing",
                "switch", "switches", "tap", "changed", "operated", "check", "differs",
            )
        )
        ok = len(matched_entities) >= 1 and has_explanatory_detail
        cov = len(matched_entities) / max(1, len(qu.comparison_entities))
        score = min(1.0, (0.45 + 0.45 * cov) if ok else 0.18)
        return ChunkRelevanceAssessment(
            chunk_id=chunk_id,
            document_name=doc_name,
            page_num=page_num,
            is_relevant=ok,
            relevance_score=round(score, 4),
            topic_coverage=round(cov, 4),
            matched_entities=matched_entities,
            matched_topics=matched_entities,
            rejection_reason=None if ok else "Acronym mentioned without comparative or operational explanation.",
        )

    # SPECIFICATION_LOOKUP or GENERAL_INQUIRY
    topic_pool = [t for t in qu.topic_keywords if t not in EQUIPMENT_STOPWORDS]
    if not topic_pool:
        cov = 0.7 if max(0.0, float(dense_score or 0.0)) >= 0.40 else 0.2
    else:
        matched = [t for t in topic_pool if t in text_low or (len(t) > 4 and t[:4] in text_low)]
        syn_matched = [s for s in qu.synonym_expansions if s in text_low]
        cov = min(1.0, (len(matched) + 0.5 * len(syn_matched)) / len(topic_pool))
    score = min(1.0, 0.40 * max(0.0, float(dense_score or 0.0)) + 0.60 * cov)
    if bm25_score and bm25_score > 4.0 and cov >= 0.35:
        score = min(1.0, score + 0.12)
    ok = (score >= min_relevance_score or (float(dense_score or 0.0) >= 0.65 and cov >= 0.25)) and not is_mismatched
    return ChunkRelevanceAssessment(
        chunk_id=chunk_id,
        document_name=doc_name,
        page_num=page_num,
        is_relevant=ok,
        relevance_score=round(score, 4),
        topic_coverage=round(cov, 4),
        matched_topics=[t for t in topic_pool if t in text_low][:6],
        is_mismatched_section=is_mismatched,
        rejection_reason=None if ok else "Insufficient topic overlap with query.",
    )


_DOMAIN_SYNONYMS_FOR_COMPARE: Dict[str, List[str]] = {
    "oltc": ["on-load tap changer", "on load tap", "load tap changer"],
    "octc": ["off-circuit tap changer", "off circuit tap", "off-circuit"],
}


def validate_retrieval_relevance(
    candidates: Sequence[Any],
    qu: QueryUnderstandingResult,
    *,
    min_relevance_score: float = DEFAULT_RELEVANCE_THRESHOLD,
) -> Tuple[List[Any], List[Any], RetrievalRelevanceReport]:
    """
    Filter and rank retrieved candidates strictly by intent + topic relevance.
    Returns `(relevant_candidates, rejected_candidates, report)`.
    """
    relevant: List[Tuple[float, Any]] = []
    rejected: List[Any] = []
    assessments: List[ChunkRelevanceAssessment] = []
    covered_entities: Set[str] = set()

    for item in candidates:
        cid, text, meta, dense, bm25 = _extract_chunk_fields(item)
        ass = validate_chunk_relevance(
            text,
            meta,
            qu,
            chunk_id=cid,
            dense_score=dense,
            bm25_score=bm25,
            min_relevance_score=min_relevance_score,
        )
        assessments.append(ass)
        if ass.is_relevant:
            covered_entities.update(ass.matched_entities)
            # Composite sort prefers topic relevance + non-TOC substance over raw equipment keyword count
            relevant.append((ass.relevance_score + 0.25 * dense, item))
        else:
            rejected.append(item)

    relevant.sort(key=lambda pair: pair[0], reverse=True)
    relevant_items = [pair[1] for pair in relevant]

    missing_entities = [
        ent for ent in qu.comparison_entities
        if ent not in covered_entities
    ]
    is_partial_comparison = bool(
        qu.intent == QueryIntent.TECHNICAL_COMPARISON
        and covered_entities
        and missing_entities
    )
    max_rel = max((a.relevance_score for a in assessments), default=0.0)

    if not candidates:
        reason = "No candidate manual chunks were retrieved from the vector or keyword indexes."
    elif not relevant_items:
        reasons = [a.rejection_reason for a in assessments if a.rejection_reason]
        reason = reasons[0] if reasons else "Retrieved chunks lacked topic relevance to the question."
    elif is_partial_comparison:
        reason = (
            f"Manual passages document {', '.join(sorted(covered_entities)).upper()} "
            f"but do not explain {', '.join(missing_entities).upper()}."
        )
    else:
        reason = "Retrieved passages passed intent and topic relevance checks."

    report = RetrievalRelevanceReport(
        has_relevant_evidence=len(relevant_items) > 0,
        relevant_count=len(relevant_items),
        rejected_count=len(rejected),
        max_relevance_score=round(max_rel, 4),
        covered_comparison_entities=sorted(covered_entities),
        missing_comparison_entities=missing_entities,
        is_partial_comparison=is_partial_comparison,
        status_reason=reason,
        assessments=assessments,
    )
    return relevant_items, rejected, report


def verify_claim_support(claim_text: str, passage_text: str) -> Tuple[bool, float]:
    """
    Verify that a cited passage actually supports an individual claim in the generated answer.
    Excludes generic equipment nouns (`transformer`, `abb`, etc.) from overlap credit and
    handles bilingual Arabic answers with parenthetical technical terms cleanly.
    """
    raw_claim = claim_text or ""
    has_arabic = bool(re.search(r"[\u0600-\u06FF]", raw_claim))
    claim_tokens = {
        tok
        for tok in re.findall(r"[a-z0-9]{3,}", raw_claim.lower())
        if tok not in EQUIPMENT_STOPWORDS and tok not in {"page", "document", "manual", "according", "verified"}
    }
    if not claim_tokens:
        return True, 1.0

    passage_low = (passage_text or "").lower()
    hits = 0
    for tok in claim_tokens:
        if tok in passage_low:
            hits += 1
        elif tok.endswith("s") and tok[:-1] in passage_low:
            hits += 1
        elif tok.endswith("ing") and tok[:-3] in passage_low:
            hits += 1
        elif tok.endswith("ed") and tok[:-2] in passage_low:
            hits += 1
        else:
            syns = _DOMAIN_SYNONYM_MAP_FOR_CLAIMS.get(tok, ())
            if any(s in passage_low for s in syns):
                hits += 1

    ratio = hits / len(claim_tokens)
    if has_arabic and hits >= 1:
        return True, round(ratio, 4)
    return (hits >= 2 or ratio >= 0.25), round(ratio, 4)


_DOMAIN_SYNONYM_MAP_FOR_CLAIMS: Dict[str, Tuple[str, ...]] = {
    "overheating": ("temperature rise", "heated", "cooling", "hot"),
    "overheat": ("temperature rise", "heated", "cooling"),
    "bushing": ("insulators", "porcelain", "rain sheds", "turret"),
    "bushings": ("insulators", "porcelain", "rain sheds", "turret"),
    "inspect": ("check", "clean", "examine"),
    "energized": ("off-circuit", "isolated", "arcing", "circuit"),
    "isolation": ("isolated", "off-circuit"),
}
