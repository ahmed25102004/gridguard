"""
GridGuard AI - Lightweight Query Understanding Module

Extracts user intent, target equipment, topic keywords, comparison pairs,
expected information type, and reformulated fallback queries before RAG retrieval
so equipment names alone never dominate relevance scoring.
"""

from __future__ import annotations

from enum import Enum
import re
from typing import Dict, List, Literal, Optional, Tuple
from pydantic import BaseModel, Field


class QueryIntent(str, Enum):
    OPERATING_PRINCIPLE = "operating_principle"
    FAULT_DIAGNOSIS = "fault_diagnosis"
    MAINTENANCE_PROCEDURE = "maintenance_procedure"
    TECHNICAL_COMPARISON = "technical_comparison"
    SPECIFICATION_LOOKUP = "specification_lookup"
    GENERAL_INQUIRY = "general_inquiry"


_ARABIC_CHAR_RE = re.compile(r"[\u0600-\u06FF]")
_ARABIC_REQUEST_RE = re.compile(r"\b(arabic|arabi|3arabi)\b", re.IGNORECASE)

# Generic substation nouns excluded when measuring whether a chunk supports the *topic*
EQUIPMENT_STOPWORDS = {
    "transformer", "transformers", "distribution", "power", "equipment", "device",
    "unit", "asset", "assets", "substation", "substations", "manual", "manuals",
    "abb", "siemens", "schneider", "electric", "hitachi", "ge", "switchgear",
    "panel", "panels", "rrpl", "system", "systems", "electrical",
}

_QUERY_STOPWORDS = {
    "what", "which", "who", "whom", "whose", "when", "where", "why", "how",
    "is", "are", "was", "were", "be", "been", "being", "do", "does", "did",
    "can", "could", "should", "would", "shall", "will", "may", "might", "must",
    "the", "a", "an", "of", "in", "on", "at", "to", "for", "with", "by", "from",
    "and", "or", "between", "about", "into", "explain", "describe", "tell", "me",
    "please", "give", "used", "using", "possible", "exact", "model", "documented",
    "specified", "precautions", "requirements", "required", "prevent", "safe", "unsafe",
    "ensure", "must", "done", "apply", "applied", "needed",
    "according", "strictly", "page", "list", "only", "explicitly", "mentioned", "not",
    "infer", "assume", "add", "any", "that", "stated", "if", "missing", "write",
    "activities", "activity", "table", "details", "based", "solely", "verbatim", "quote",
    "summarize", "summary", "following", "cite", "reference", "without", "assuming",
}

_META_FILLER_TOKENS = {
    "ممكن", "لو", "سمحت", "تشرح", "تشرحلي", "تشرحهالي", "اشرح", "اشرحلي",
    "وضح", "وضحلي", "بسط", "قولي", "فهمني", "ترجم", "ترجملي", "ترجمة",
    "بالعربي", "بالعربية", "بي", "بـ", "في", "من", "على", "عن", "لي", "ليا",
    "العربي", "العربية", "عربي", "عربى", "تاني", "ثاني", "اكتر", "أكثر",
    "بوضوح", "ببساطة", "الكلام", "ده", "دي", "هذا", "هذه", "السابق", "السابقة",
    "الاجابة", "الإجابة", "هل", "ما", "هو", "هي", "ايه", "إيه", "يا", "بشمهندس",
    "المشكله", "المشكلة", "مشكلة", "مشكله", "اعمل", "أعمل", "الحل", "حل",
    "السبب", "سبب", "ازاي", "إزاي", "خطوات", "تصليح",
    "please", "explain", "translate", "in", "arabic", "to", "the", "previous",
    "answer", "this", "it", "for", "me", "more", "simply", "simple", "problem", "issue",
}

_ARABIC_TERM_MAP: Dict[str, str] = {
    "جهد الانهيار": "BDV breakdown voltage dielectric limit",
    "اختبار الزيت": "oil BDV test sampling",
    "زيت المحول": "transformer insulating oil",
    "زيت": "oil",
    "محول": "transformer",
    "محولات": "transformer",
    "عزل": "insulation dielectric",
    "عازل": "insulating dielectric",
    "انهيار": "breakdown BDV dielectric",
    "بوخلز": "Buchholz relay gas oil",
    "بوخلز ريلاي": "Buchholz relay",
    "ريلاي": "relay",
    "غاز": "gas SF6",
    "ضغط": "pressure",
    "كثافة": "density monitor",
    "تسريب": "leak leakage pressure",
    "حرارة": "temperature OTI WTI",
    "سخونة": "temperature overheating cooling",
    "ملفات": "winding WTI",
    "تبريد": "cooling radiator fan",
    "قاطع": "circuit breaker switchgear",
    "مفتاح": "disconnector switch",
    "تشغيل": "commissioning energize operation",
    "صيانة": "maintenance",
    "انذار": "alarm warning",
    "إنذار": "alarm warning",
    "فصل": "trip lockout",
    "حد": "limit threshold minimum maximum",
    "حدود": "limit threshold",
    "فحص": "check test inspection",
    "اختبار": "test",
    "فلترة": "filtration reconditioning",
    "رطوبة": "moisture dry-out",
    "ارضي": "earthing ground",
    "أرضي": "earthing ground",
    "مقاومة العزل": "insulation resistance IR",
    "لوحة": "panel switchgear",
    "لوحات": "panels switchgear",
    "خلية": "panel compartment cubicle",
    "خلايا": "panels compartments switchgear",
    "ضغط عالي": "high voltage HV",
    "ضغط متوسط": "medium voltage MV 33kV 40.5kV",
    "كابل": "cable",
    "كابلات": "cables",
    "قواطع": "circuit breakers switchgear",
    "حماية": "protection relay",
    "مؤشر": "indicator manometer gauge",
    "جهد": "voltage",
    "تيار": "current",
    "عطل": "fault failure alarm",
    "مانوميتر": "manometer pressure gauge",
    "مروحة": "fan cooling ONAF",
    "مراوح": "fans cooling ONAF",
    "نقطة الندى": "dew-point temperature",
    "تهوية": "vent ventilation",
    "بوشنج": "bushing porcelain",
    "عازل خزفي": "porcelain bushing insulator",
    "نسبة التحويل": "voltage ratio tap",
    "عزم الربط": "tightening torque wrench",
    "وظيفة": "function operating principle purpose",
    "وظيفه": "function operating principle purpose",
    "واظيفة": "function operating principle purpose",
    "واظيفه": "function operating principle purpose",
    "فائدة": "function purpose",
    "فايدة": "function purpose",
    "مبدأ عمل": "operating principle electromagnetic induction",
    "فكرة عمل": "operating principle electromagnetic induction",
    "الفرق بين": "difference comparison versus",
}

_DOMAIN_SYNONYM_MAP: Dict[str, List[str]] = {
    "function": ["electromagnetic induction", "voltage transformation", "purpose", "operating principle", "step up", "step down"],
    "principle": ["electromagnetic induction", "magnetic flux", "voltage transformation", "winding"],
    "overheating": ["temperature rise", "temp rise", "heated air", "cooling", "cool", "ambient temperature", "ventilation", "air inlets", "exhaust fans", "oil level", "winding temperature", "fan", "radiator", "overloading"],
    "inspect": ["check", "clean", "examine", "maintenance", "visual inspection", "tightness", "crack", "damage", "leakage", "dirt"],
    "inspected": ["check", "clean", "examine", "maintenance", "visual inspection", "tightness", "crack", "damage", "leakage", "dirt"],
    "inspection": ["check", "clean", "examine", "maintenance", "tightness", "crack", "damage", "leakage"],
    "bushing": ["bushings", "porcelain", "insulators", "rain sheds", "terminal", "gasket", "turret", "oil leakage", "crack", "dirt"],
    "bushings": ["bushing", "porcelain", "insulators", "rain sheds", "terminal", "gasket", "turret", "oil leakage", "crack", "dirt"],
    "oltc": ["on-load tap changer", "on load", "tap changer", "under load", "energized", "arcing"],
    "octc": ["off-circuit tap changer", "off circuit", "off-circuit", "tap changer", "isolated", "arcing"],
    "cause": ["causes", "reason", "due to", "result in", "insufficient", "overload", "fault", "blocked", "low level"],
    "causes": ["cause", "reason", "due to", "result in", "insufficient", "overload", "fault", "blocked", "low level"],
    "limit": ["maximum", "minimum", "threshold", "tolerance", "rating", "celsius", "mpa", "kv", "nm"],
    "temperature": ["ambient", "winding", "oil temperature", "oti", "wti", "thermal", "rise", "cooling"],
    "buchholz": ["buchholz relay", "gas operated", "gas accumulation", "alarm", "trip", "conservator", "oil"],
    "alarm": ["alarm", "warning", "trip", "relay", "protection", "indicator", "fault"],
    "protection": ["relay", "buchholz", "trip", "alarm", "marshalling box", "interlock", "overcurrent", "differential"],
    "fault": ["alarm", "trip", "failure", "buchholz", "overheating", "short circuit", "inspection"],
    "torque": ["tightening torque", "torque wrench", "bolt", "fastening", "nm", "flange"],
    "torques": ["tightening torque", "torque wrench", "bolt", "fastening", "nm", "flange"],
    "intervals": ["frequency", "hourly", "daily", "weekly", "quarterly", "half yearly", "yearly", "two years", "schedule", "inspection"],
    "interval": ["frequency", "hourly", "daily", "weekly", "quarterly", "half yearly", "yearly", "two years", "schedule", "inspection"],
    "maintenance": ["maintenance", "schedule", "frequency", "inspection", "recommended"],
}

_ABBREVIATION_EXPANSIONS: Dict[str, str] = {
    "oltc": "on-load tap changer",
    "octc": "off-circuit tap changer",
    "bdv": "breakdown voltage dielectric",
    "oti": "oil temperature indicator",
    "wti": "winding temperature indicator",
    "sf6": "sulfur hexafluoride SF6 gas",
    "vpis": "voltage presence indicating system",
    "rmu": "ring main unit switchgear",
    "gis": "gas insulated switchgear",
}


class QueryUnderstandingResult(BaseModel):
    """Structured interpretation of an operator's technical question prior to retrieval."""

    original_query: str
    normalized_query: str
    language: Literal["en", "ar"] = "en"
    equipment: Optional[str] = None
    manufacturer: Optional[str] = None
    intent: QueryIntent = QueryIntent.GENERAL_INQUIRY
    topic_keywords: List[str] = Field(default_factory=list)
    synonym_expansions: List[str] = Field(default_factory=list)
    comparison_entities: List[str] = Field(default_factory=list)
    model_identifiers: List[str] = Field(default_factory=list)
    requested_page: Optional[int] = None
    requested_section: Optional[str] = None
    requests_table: bool = False
    requested_categories: List[str] = Field(default_factory=list)
    decomposed_subqueries: List[str] = Field(default_factory=list)
    disallowed_section_hints: List[str] = Field(default_factory=list)
    expected_information: str = ""
    primary_search_query: str = ""
    reformulated_queries: List[str] = Field(default_factory=list)
    allows_general_knowledge_fallback: bool = False


def _detect_language(raw_query: str, language: Optional[str]) -> Literal["en", "ar"]:
    if language in ("ar", "en"):
        return language  # type: ignore[return-value]
    if _ARABIC_CHAR_RE.search(raw_query) or _ARABIC_REQUEST_RE.search(raw_query):
        return "ar"
    return "en"


def _extract_equipment(raw_low: str, asset_type: Optional[str]) -> Optional[str]:
    if "bushing" in raw_low or "بوشنج" in raw_low:
        return "bushing"
    if any(k in raw_low for k in ("oltc", "octc", "tap changer", "tap-changer")):
        return "tap changer"
    if "buchholz" in raw_low or "بوخلز" in raw_low:
        return "buchholz relay"
    if any(k in raw_low for k in ("switchgear", "8da10", "sm6", "rmu", "gis", "breaker", "لوحة", "قاطع", "خلية")):
        return "switchgear"
    if "transformer" in raw_low or "محول" in raw_low:
        return "transformer"
    if asset_type and asset_type.strip():
        return asset_type.strip().lower()
    return None


def _extract_comparison_entities(raw_query: str) -> List[str]:
    patterns = [
        re.compile(r"difference\s+between\s+([a-z0-9\-\s]{2,30}?)\s+(?:and|vs\.?|versus)\s+([a-z0-9\-\s]{2,30}?)(?:\?|$)", re.IGNORECASE),
        re.compile(r"compare\s+([a-z0-9\-\s]{2,30}?)\s+(?:and|with|to|vs\.?|versus)\s+([a-z0-9\-\s]{2,30}?)(?:\?|$)", re.IGNORECASE),
        re.compile(r"\b([A-Za-z0-9\-]{2,20})\s+(?:vs\.?|versus)\s+([A-Za-z0-9\-]{2,20})\b", re.IGNORECASE),
    ]
    for pat in patterns:
        m = pat.search(raw_query)
        if m:
            left = m.group(1).strip(" .,:;?").lower()
            right = m.group(2).strip(" .,:;?").lower()
            if left and right and left != right:
                return [left, right]
    if "oltc" in raw_query.lower() and "octc" in raw_query.lower():
        return ["oltc", "octc"]
    return []


_FREQUENCY_CATEGORY_PATTERNS: List[Tuple[re.Pattern, str, str]] = [
    (re.compile(r"\bhourly\s*/\s*daily\b|\bhourly\b|\bdaily\b", re.IGNORECASE), "Hourly/Daily", "Hourly Daily Ambient Temp Oil Winding Temperature Load Voltage Current"),
    (re.compile(r"\bweekly\b", re.IGNORECASE), "Weekly", "Weekly Dehydrating Breather Oil level Buchholz Relay Gasket Joints Radiators Explosion Vent"),
    (re.compile(r"\bquarterly\b", re.IGNORECASE), "Quarterly", "Quarterly Oil dielectric strength Cable Box Terminal Bushings OCTC OLTC"),
    (re.compile(r"\bhalf[\s\-]?yearly\b|\bsemi[\s\-]?annual\b", re.IGNORECASE), "Half-Yearly", "Half Yearly Earthing Terminals Accessories Auxiliary Circuits"),
    (re.compile(r"(?<!half[\s\-])\byearly\b|\bannual(?:ly)?\b", re.IGNORECASE), "Yearly", "Yearly Buchholz relay Surge relay Insulation Resistance Fastening Bolts Paint-work"),
    (re.compile(r"\b(?:every\s+)?(?:two|2)\s+years?\b", re.IGNORECASE), "Every Two Years", "Two Years Temperature Indicator Oil Gauge Oil conservator"),
    (re.compile(r"\b(?:every\s+)?3\s*[\-–—to]+\s*5\s+years?\b", re.IGNORECASE), "Every 3-5 Years", "3-5 Years Overall paint-Work OCTC switches Core Windings"),
]

_SECTION_REF_RE = re.compile(r"\bsection\s+(\d+(?:\.\d+)*)\b", re.IGNORECASE)


def _extract_requested_section(raw_query: str) -> Optional[str]:
    m = _SECTION_REF_RE.search(raw_query)
    if m:
        return m.group(1)
    m_num = re.search(r"\b(\d+\.\d{2}(?:\.\d{2})?)\b", raw_query)
    if m_num:
        return m_num.group(1)
    return None


def _decompose_query_categories(
    raw_query: str,
    equipment: Optional[str],
    requested_section: Optional[str],
) -> Tuple[List[str], List[str]]:
    """
    Detect multi-frequency or multi-category schedule queries and decompose them into
    focused per-category sub-queries so BM25 + dense retrieval never dilutes recall.
    """
    categories: List[str] = []
    subqueries: List[str] = []
    sec_prefix = f"Section {requested_section} " if requested_section else ""
    eq_prefix = f"{equipment} " if equipment else ""

    for pat, label, kw_hint in _FREQUENCY_CATEGORY_PATTERNS:
        if pat.search(raw_query):
            categories.append(label)
            subqueries.append(f"{sec_prefix}{eq_prefix}maintenance schedule {kw_hint}".strip())

    # Only decompose when multiple categories (>= 2) are explicitly requested
    if len(categories) < 2:
        return categories, []
    return categories, subqueries


def _extract_model_identifiers(raw_query: str) -> List[str]:
    """Identify explicit alphanumeric equipment model numbers in a query."""
    candidates = re.findall(
        r"\b(?=[A-Za-z0-9_-]*[A-Za-z])(?=[A-Za-z0-9_-]*\d)[A-Za-z0-9]{1,8}(?:[-_][A-Za-z0-9]{1,10})+\b"
        r"|\b[A-Za-z]{1,6}\d{2,6}[A-Za-z0-9]*\b"
        r"|\b\d{1,4}[A-Za-z]{1,4}\d{1,4}\b",
        raw_query,
    )
    known_non_models = {"sf6", "24kv", "36kv", "50kv", "220kv", "132kv", "11kv", "33kv", "50hz", "60hz"}
    return [c.lower() for c in candidates if c.lower() not in known_non_models]


def _classify_intent(raw_low: str, comparison_entities: List[str]) -> QueryIntent:
    if comparison_entities or any(k in raw_low for k in ("difference between", " vs ", "versus", "compare", "الفرق بين", "مقارنة")):
        return QueryIntent.TECHNICAL_COMPARISON

    if any(
        k in raw_low
        for k in (
            "what is the function",
            "primary function",
            "operating principle",
            "purpose of a ",
            "purpose of the ",
            "what does a transformer do",
            "وظيفة",
            "وظيفه",
            "واظيفة",
            "واظيفه",
            "مبدأ عمل",
            "فكرة عمل",
            "فائدة",
            "فايدة",
        )
    ) or re.search(r"how\s+(?:does|do)\s+(?:a|an|the)?\s*\w+\s+(?:work|operate|function)\b", raw_low):
        # Distinguish "how do I inspect X" from "how does X work"
        if any(p in raw_low for p in ("inspect", "clean", "test", "install", "check", "maintain")):
            return QueryIntent.MAINTENANCE_PROCEDURE
        return QueryIntent.OPERATING_PRINCIPLE

    if any(
        k in raw_low
        for k in (
            "cause", "causes", "overheating", "overheat", "why does", "why is",
            "fault", "failure", "trip", "tripping", "alarm", "leakage",
            "سخونة", "سبب", "أسباب", "عطل", "انذار", "إنذار",
        )
    ):
        return QueryIntent.FAULT_DIAGNOSIS

    if any(
        k in raw_low
        for k in (
            "inspect", "inspection", "maintenance", "schedule", "clean", "cleaning",
            "commissioning", "procedure", "tighten", "صيانة", "فحص", "اختبار", "تنظيف", "تركيب",
        )
    ) or (
        any(p in raw_low for p in ("how should", "how do i", "how to"))
        and any(v in raw_low for v in ("inspect", "clean", "check", "test", "install", "maintain", "fill", "lift", "replace", "handle", "unload"))
    ):
        return QueryIntent.MAINTENANCE_PROCEDURE

    if any(
        k in raw_low
        for k in (
            "exact", "limit", "limits", "maximum", "minimum", "threshold", "rating",
            "torque", "pressure", "bdv", "voltage", "temperature limit", "model",
            "حد", "حدود", "قيمة", "ضغط", "عزم", "جهد الانهيار",
        )
    ):
        return QueryIntent.SPECIFICATION_LOOKUP

    return QueryIntent.GENERAL_INQUIRY


def understand_query(
    query: str,
    previous_query: Optional[str] = None,
    language: Optional[str] = None,
    manufacturer: Optional[str] = None,
    asset_type: Optional[str] = None,
) -> QueryUnderstandingResult:
    """
    Analyze query intent, equipment target, non-equipment topic terms, expected answer type,
    and reformulated retrieval queries without adding extra network calls.
    """
    raw = " ".join((query or "").split()).strip()
    raw_low = raw.lower()
    detected_lang = _detect_language(raw, language)

    # Expand Arabic technical vocabulary first
    arabic_expansions: List[str] = []
    for ar_phrase, en_equiv in _ARABIC_TERM_MAP.items():
        if ar_phrase in raw:
            arabic_expansions.append(en_equiv)

    # Clean token stream and normalize common operator typo ("assert" -> "asset")
    raw_tokens = [
        ("asset" if t == "assert" else t)
        for t in re.findall(r"[a-z0-9\-]+", raw_low)
    ]
    meaningful_non_filler = [
        t
        for t in raw_tokens
        if t not in _META_FILLER_TOKENS and len(t) >= 2
    ]

    comparison_entities = _extract_comparison_entities(raw)
    intent = _classify_intent(raw_low, comparison_entities)
    equipment = _extract_equipment(raw_low, asset_type)
    model_identifiers = _extract_model_identifiers(raw)

    page_match = re.search(r"\b(?:page|p\.?|صفحة)\s*(\d{1,4})\b", raw_low)
    requested_page = int(page_match.group(1)) if page_match else None
    requests_table = any(k in raw_low for k in ("table", "schedule", "intervals", "rows", "جدول"))
    page_num_token = str(requested_page) if requested_page is not None else None

    # Discriminating topic keywords exclude generic equipment nouns & explicit page numbers
    topic_keywords: List[str] = []
    for tok in meaningful_non_filler:
        if tok in _QUERY_STOPWORDS or tok in EQUIPMENT_STOPWORDS:
            continue
        if page_num_token and tok == page_num_token:
            continue
        if tok not in topic_keywords:
            topic_keywords.append(tok)

    for phrase in arabic_expansions:
        for tok in re.findall(r"[a-z0-9\-]+", phrase.lower()):
            if tok not in _QUERY_STOPWORDS and tok not in EQUIPMENT_STOPWORDS and tok not in topic_keywords:
                topic_keywords.append(tok)

    if comparison_entities:
        for ent in comparison_entities:
            for tok in re.findall(r"[a-z0-9\-]+", ent):
                if tok not in EQUIPMENT_STOPWORDS and tok not in topic_keywords:
                    topic_keywords.append(tok)

    synonym_expansions: List[str] = []
    for kw in list(topic_keywords):
        if kw in _ABBREVIATION_EXPANSIONS and _ABBREVIATION_EXPANSIONS[kw] not in synonym_expansions:
            synonym_expansions.append(_ABBREVIATION_EXPANSIONS[kw])
        for syn in _DOMAIN_SYNONYM_MAP.get(kw, []):
            if syn not in synonym_expansions:
                synonym_expansions.append(syn)

    # Mismatched section hints per intent to suppress irrelevant boilerplate
    if intent == QueryIntent.OPERATING_PRINCIPLE:
        disallowed_sections = [
            "disclaimer", "transportation", "unloading", "packing", "marshaling box",
            "marshalling box", "maintenance schedule", "installation", "tightening", "paint-work",
        ]
        expected_info = "Fundamental operating principle (e.g., electromagnetic induction & voltage transformation), not maintenance schedules or fitting checklists."
        allows_gk = True
    elif intent == QueryIntent.FAULT_DIAGNOSIS:
        disallowed_sections = [
            "disclaimer", "arrangement for transportation", "unloading", "handling & storage",
            "contents", "table of contents",
        ]
        expected_info = "Technical fault/symptom causes, contributing factors, thermal/protection triggers, and diagnostic checks."
        allows_gk = False
    elif intent == QueryIntent.MAINTENANCE_PROCEDURE:
        disallowed_sections = [
            "disclaimer", "arrangement for transportation", "unloading & handling",
            "contents",
        ]
        expected_info = "Actionable inspection, cleaning, testing, or preventive maintenance steps from equipment manuals."
        allows_gk = False
    elif intent == QueryIntent.TECHNICAL_COMPARISON:
        disallowed_sections = ["disclaimer", "contents", "unloading"]
        expected_info = "Direct technical comparison contrasting both referenced devices/modes."
        allows_gk = True
    elif intent == QueryIntent.SPECIFICATION_LOOKUP:
        disallowed_sections = ["disclaimer", "contents"]
        expected_info = "Exact documented numeric limits, tolerances, or model specifications."
        allows_gk = False
    else:
        disallowed_sections = ["disclaimer", "contents"]
        expected_info = "Direct verified technical answer addressing the specific query."
        allows_gk = False

    # Construct retrieval queries (focus on topic & synonyms rather than repeating equipment boilerplate)
    if arabic_expansions and not any(t not in EQUIPMENT_STOPWORDS and t not in _QUERY_STOPWORDS for t in raw_tokens):
        base_en = " ".join(dict.fromkeys(arabic_expansions))
        primary_search = f"{equipment or ''} {base_en}".strip()
    elif detected_lang == "ar" and previous_query and not topic_keywords and not meaningful_non_filler:
        primary_search = previous_query.strip()
    elif detected_lang == "ar" and arabic_expansions:
        en_tokens = [t for t in meaningful_non_filler if t not in EQUIPMENT_STOPWORDS]
        primary_search = " ".join(dict.fromkeys([*en_tokens, *arabic_expansions, equipment or ""])).strip()
    elif intent == QueryIntent.FAULT_DIAGNOSIS and ("overheat" in raw_low or "سخونة" in raw):
        primary_search = f"{equipment or 'transformer'} overheating temp rise heated air cooling air inlets".strip()
    else:
        # Expand abbreviations inline for better dense + BM25 recall
        expanded_inline = list(topic_keywords)
        if equipment and equipment not in expanded_inline:
            expanded_inline.insert(0, equipment)
        for abbr, full in _ABBREVIATION_EXPANSIONS.items():
            if abbr in raw_low and full not in expanded_inline:
                expanded_inline.append(full)
        primary_search = " ".join(expanded_inline).strip() or raw

    # Build up to 2 targeted reformulated queries for retry when initial retrieval lacks relevance
    reformulated: List[str] = []
    if synonym_expansions:
        top_syns = " ".join(synonym_expansions[:5])
        q1 = f"{equipment or ''} {top_syns}".strip()
        if q1 and q1.lower() != primary_search.lower():
            reformulated.append(q1)

    if intent == QueryIntent.FAULT_DIAGNOSIS:
        q2 = f"{equipment or 'transformer'} temperature rise cooling ventilation overload fault warning".strip()
        if q2.lower() not in {primary_search.lower(), *(r.lower() for r in reformulated)}:
            reformulated.append(q2)
    elif intent == QueryIntent.MAINTENANCE_PROCEDURE:
        core_topics = " ".join(topic_keywords[:3]) or "inspection"
        q2 = f"{equipment or 'transformer'} {core_topics} clean check maintenance table".strip()
        if q2.lower() not in {primary_search.lower(), *(r.lower() for r in reformulated)}:
            reformulated.append(q2)
    elif intent == QueryIntent.TECHNICAL_COMPARISON and comparison_entities:
        q2 = " ".join([*comparison_entities, "tap changer operation arcing isolated"])
        if q2.lower() not in {primary_search.lower(), *(r.lower() for r in reformulated)}:
            reformulated.append(q2)

    requested_section = _extract_requested_section(raw)
    requested_categories, decomposed_subqueries = _decompose_query_categories(
        raw, equipment=equipment, requested_section=requested_section
    )
    if len(requested_categories) >= 2 or requested_section in ("6", "4.02.05", "3.17") or any(
        k in raw_low for k in ("maintenance schedule", "torque chart", "torque table", "insulation resistance")
    ):
        requests_table = True

    if requested_section and "." in requested_section and requested_section not in primary_search:
        primary_search = f"{requested_section} {primary_search}".strip()

    # Keyword-only query rewriting: detect short keyword lists without interrogatives/verbs
    # and enrich with asset context + domain synonyms for stronger vector + BM25 recall
    _interrogatives = {"what", "why", "how", "when", "where", "which", "list", "provide", "explain", "describe", "check"}
    is_keyword_only = (
        detected_lang == "en"
        and len(raw_tokens) <= 7
        and not any(tok in _interrogatives for tok in raw_tokens)
        and "?" not in raw
    )
    if is_keyword_only and topic_keywords:
        ctx_parts = [p for p in (equipment, " ".join(topic_keywords)) if p]
        extra_syns = [s for s in synonym_expansions[:3] if s.lower() not in raw_low]
        primary_search = " ".join([*ctx_parts, *extra_syns]).strip()
        if f"What are the {primary_search} requirements and troubleshooting actions?" not in reformulated:
            reformulated.insert(0, f"What are the {primary_search} procedures and alarm indications?")

    return QueryUnderstandingResult(
        original_query=raw,
        normalized_query=" ".join(meaningful_non_filler) or raw_low,
        language=detected_lang,
        equipment=equipment,
        manufacturer=manufacturer.strip() if manufacturer else None,
        intent=intent,
        topic_keywords=topic_keywords,
        synonym_expansions=synonym_expansions[:12],
        comparison_entities=comparison_entities,
        model_identifiers=model_identifiers,
        requested_page=requested_page,
        requested_section=requested_section,
        requests_table=requests_table,
        requested_categories=requested_categories,
        decomposed_subqueries=decomposed_subqueries,
        disallowed_section_hints=disallowed_sections,
        expected_information=expected_info,
        primary_search_query=primary_search,
        reformulated_queries=reformulated[:2],
        allows_general_knowledge_fallback=allows_gk,
    )
