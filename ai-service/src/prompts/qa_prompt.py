from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
import re
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
from ..config import settings
from ..rag.query_understanding import (
    QueryIntent,
    QueryUnderstandingResult,
    understand_query,
)
from ..rag.relevance_validator import (
    RetrievalRelevanceReport,
    VerificationStatus,
    validate_chunk_relevance,
    verify_claim_support,
)
from ..schemas.document import Citation, QueryResponse

# Standardized fallback message when retrieved context is absent or below similarity threshold
UNGROUNDED_FALLBACK_MESSAGE = (
    "The provided equipment manuals do not contain sufficient verified technical details to answer this query. "
    "Please consult official manufacturer engineering support or verify the manual has been ingested."
)

UNGROUNDED_FALLBACK_MESSAGE_AR = (
    "لم يُعثر على تفاصيل فنية كافية وموثقة داخل الكتيبات المتاحة للإجابة عن هذا السؤال. "
    "يُرجى كتابة اسم المعدة أو العطل بوضوح، أو الرجوع إلى الدعم الفني للمصنّع."
)

_ARABIC_CHAR_RE = re.compile(r"[\u0600-\u06FF]")
_ARABIC_REQUEST_RE = re.compile(r"\b(arabic|arabi|3arabi)\b", re.IGNORECASE)

# Conversational filler words (stripped to detect pure follow-up/translation requests)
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

# Domain Arabic -> English technical term expansion for hybrid/dense retrieval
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
    "سخونة": "temperature overheating",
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
    "وظيفة": "general",
    "وظيفه": "general",
    "واظيفة": "general",
    "واظيفه": "general",
    "فائدة": "general",
    "فايدة": "general",
    "بتعمل": "general",
    "بيعمل": "general",
    "دور": "general",
}

# Complete-sentence technical translations (longest/most specific match first — zero partial Franken-words!)
_SENTENCE_AR_PATTERNS: List[Tuple[str, str]] = [
    ("the values must not drop below the temperature-dependent limit values",
     "يجب ألا تنخفض قيم الضغط عن الحدود المسموح بها حسب درجة الحرارة."),
    ("values must not drop below the temperature-dependent limit values",
     "يجب ألا تنخفض قيم الضغط عن الحدود المسموح بها حسب درجة الحرارة."),
    ("to exclude any gas losses caused by transportation",
     "يجب فحص مؤشرات مانومترات ضغط الغاز على اللوحات للتأكد من عدم فقدان أو تسريب الغاز أثناء النقل."),
    ("do not install, commission or operate a switchgear with incorrect or too low sf6 gas pressures",
     "يُحظر تماماً تركيب أو تشغيل خلايا القواطع إذا كان ضغط غاز SF6 غير صحيح أو منخفضاً عن الحد المسموح."),
    ("insufficient gas filling can cause injury or property damage",
     "تحذير: نقص تعبئة غاز SF6 قد يؤدي إلى إصابات خطيرة أو تلف المعدات."),
    ("operating the switchgear without service readiness due to insufficient gas filling",
     "تشغيل القاطع دون جاهزية الخدمة وبنقص في تعبئة الغاز قد يسبب إصابات وتلفاً في أجزاء الخلية."),
    ("before performing any switching operation, check the gas pressure",
     "قبل تنفيذ أي عملية فصل أو توصيل، يجب التحقق من ضغط الغاز على المؤشرات المخصصة."),
    ("the sealed pressure system of the switchgear contains the insulating gas sf6",
     "تحتوي الخلية على نظام ضغط محكم الإغلاق معبأ بغاز العزل SF6 (تُراجع كمية الغاز الدقيقة على لوحة البيانات)."),
    ("example for a typical amount of sf6 gas: 8da10 circuit-breaker panel",
     "كمثال لخلية قاطع 8DA10 (36 kV / 40 kA / 1250 A): كمية الغاز المعتادة حوالي 2.8 kg SF6."),
    ("respective amount of sf6 gas included is indicated on the rating plate",
     "تُحدد الكمية الدقيقة لغاز SF6 لكل وحدة على لوحة البيانات (Rating Plate)."),
    ("installation work with sf6 gas before commissioning",
     "يجب إنهاء أعمال تجهيز غاز SF6 قبل إجراء اختبار تحمل الجهد في الموقع."),
    ("short-duration power-frequency withstand voltage test",
     "يجب إتمام تجهيزات غاز SF6 قبل بدء اختبار تحمل الجهد الكهربائي في الموقع."),
    ("vent the cable basement and any hollows in the floors with special care",
     "بعد العمل مع غاز SF6، يجب تهوية غرفة الكابلات وأي تجاويف أرضية بعناية تامة لأن الغاز أثقل من الهواء."),
    ("dew-point temperature",
     "مراقبة ضغط الغاز: درجة نقطة الندى المحددة هي -15 °C."),
    ("monitoring the gas pressure",
     "تعتمد كفاءة عمل القاطع وسلامته على المراقبة المستمرة لضغط غاز SF6."),
    ("pre-commissioning checks and tests on transformer",
     "يجب إجراء فحوصات واختبارات ما قبل التشغيل على المحول والأجهزة قبل إدخاله الخدمة."),
    ("only qualified personnel should perform these tests",
     "يجب أن ينفّذ هذه الاختبارات فنيون ومهندسون مؤهلون فقط."),
    ("improper testing by unqualified persons could result in serious injury or death",
     "إجراء الاختبارات بواسطة أشخاص غير مؤهلين قد يؤدي إلى إصابة خطيرة أو الوفاة."),
    ("ensure that transformer is completely isolated at hv & lv sides",
     "تأكد من عزل المحول تماماً من جهتي الجهد العالي (HV) والمنخفض (LV) وتأريض جميع الأجزاء غير الحاملة للتيار."),
    ("bdv value of oil should be more than 50kv",
     "يجب أن تكون قيمة جهد الانهيار (BDV) لزيت المحول أكبر من 50 kV (rms) عند مسافة خلوص 2.5 mm بين الأقطاب."),
    ("oil samples from tank bottom, tank top, radiator",
     "تُؤخذ عينات الزيت بعناية من قاع الخزان وأعلاه والرادياتير لإجراء اختبار الـ BDV."),
    ("if bdv value is low, then it may be necessary to dry-out & clean the oil",
     "إذا كانت قيمة BDV منخفضة، يلزم تجفيف الزيت وتنقيته حتى يعود مستوى العزل للقيم المقبولة."),
    ("main objective of any preventive maintenance activity",
     "تهدف الصيانة الوقائية إلى الحفاظ على خصائص الزيت والمواد عبر الفحص الدوري والاختبار وإعادة التأهيل عند الحاجة."),
    ("reconditioning by centrifugal separation or filtration does not remove the acidity",
     "تنقية الزيت بالفصل الطردي أو الفلترة تزيل الرطوبة والرواسب والأتربة، لكنها لا تزيل الحموضة من الزيت."),
    ("oil is a very important liquid being used both as a coolant & dielectric",
     "يُعد الزيت مادة أساسية للتبريد والعزل الكهربائي معاً داخل المحول."),
    ("the buchholz (gas / liquid operated) relay is connected in the pipe work",
     "يُركَّب ريلاي بوخلز في الأنبوب الواصل بين خزان المحول وخزان التمدد (Conservator) للحماية من تجمّع الغاز واندفاع الزيت."),
    ("if a valve is fitted to isolate the conservator, the buchholz relay",
     "عند وجود صمام عزل، يكون ريلاي بوخلز عادةً في جهة خزان المحول."),
    ("with an incipient fault, gas is produced at a very slow rate",
     "عند حدوث عطل ابتدائي يتجمّع الغاز ببطء فتعمل عوامة الإنذار العلوية عند امتلاء حجم محدد من الغاز."),
    ("routinely inspected and the operation of relay is ensured by injecting air",
     "يجب فحص ريلاي بوخلز دورياً والتأكد من عمله بحقن هواء واختبار تلامسات الإنذار والفصل."),
    ("operation of all the alarm / trip contacts shall be checked at marshalling box",
     "يتم فحص تلامسات الإنذار والفصل لريلاي بوخلز ومؤشرات الحرارة داخل صندوق التجميع (Marshalling Box)."),
    ("alarm and trip contacts of oil temperature indicator",
     "يتم ضبط ومراجعة تلامسات الإنذار والفصل لمؤشر حرارة الزيت (OTI) ومؤشر حرارة الملفات (WTI)."),
    ("transformers are designed, manufactured and tested",
     "محولات التوزيع مصممة ومختبرة وفق أعلى معايير الجودة والاعتمادية في الخدمة، مع تجهيزات قياسية لتشغيل آمن ونظام تبريد وعزل بالزيت."),
    ("marshaling box is provided to marshal all the transformer auxiliary wiring",
     "يضم المحول صندوق تجميع (Marshalling Box) لتوصيل وتنظيم الأسلاك المساعدة ومؤشرات الحماية."),
    ("minimum requirements for the safe & correct operation of a transformer",
     "تتضمن التجهيزات القياسية الأساسية لتشغيل المحول بأمان: لوحة البيانات، مغير الجهد، خزان التمدد، ومؤشرات الحرارة والزيت."),
    ("the transformer along with all its accessories / fittings should be installed",
     "يجب تركيب وتشغيل وصيانة المحول وجميع ملحقاته تحت إشراف مهندس كهرباء مختص وفقاً للمواصفات القياسية وممارسات الهندسة السليمة، مع فحص التجهيزات والتوصيلات بانتظام."),
]

_PDF_NOISE_RE = re.compile(
    r"(?:Revision\s+\d+|INSTALLATION\s+AND\s+OPERATING\s+INSTRUCTIONS|861-\d+\.\d+|\b\d{1,3}/\d{2,3}\b|\bDescription\b|\bInstallation\b|➭)",
    re.IGNORECASE,
)


def _normalize_token_stream(text: str) -> str:
    return re.sub(r"[^\w\u0600-\u06FF\s.-]", " ", text.lower())


_GENERIC_ASSET_TOKENS = {"asset", "assert", "equipment", "unit", "device"}


def resolve_search_query_and_language(
    query: str,
    previous_query: Optional[str] = None,
    language: Optional[str] = None,
    manufacturer: Optional[str] = None,
    asset_type: Optional[str] = None,
) -> Tuple[str, str]:
    """
    Determine output language ('ar' or 'en') and build an English-friendly vector
    retrieval query, falling back to `previous_query` for pure meta/translation prompts
    such as 'ممكن تشرحلي بي العربي'.
    """
    raw = (query or "").strip()
    has_arabic = bool(_ARABIC_CHAR_RE.search(raw))
    asks_arabic = has_arabic or bool(_ARABIC_REQUEST_RE.search(raw))

    if language in ("ar", "en"):
        out_lang = language
    else:
        out_lang = "ar" if asks_arabic else "en"

    # Expand Arabic domain phrases into English retrieval terms
    expanded_terms: List[str] = []
    for ar_phrase, en_equiv in _ARABIC_TERM_MAP.items():
        if ar_phrase in raw:
            expanded_terms.append(en_equiv)

    # Check if any meaningful non-filler tokens remain in the user query itself
    tokens = [t for t in _normalize_token_stream(raw).split() if t]
    meaningful_non_filler = [
        ("asset" if t == "assert" else t)
        for t in tokens
        if t not in _META_FILLER_TOKENS and len(t) >= 2 and not _ARABIC_CHAR_RE.search(t)
    ]
    specific_tokens = [t for t in meaningful_non_filler if t not in _GENERIC_ASSET_TOKENS]

    context_hints = " ".join(
        part.strip()
        for part in (manufacturer or "", asset_type or "")
        if part and part.strip()
    )

    if expanded_terms:
        base_terms = " ".join(dict.fromkeys(expanded_terms))
        if specific_tokens:
            search_query = f"{' '.join(specific_tokens)} {base_terms}".strip()
        elif context_hints:
            search_query = f"{context_hints} {base_terms}".strip()
        elif previous_query and previous_query.strip():
            search_query = f"{previous_query.strip()} {base_terms}".strip()
        else:
            search_query = base_terms
    elif specific_tokens:
        # User supplied real English technical tokens alongside Arabic/meta words
        search_query = " ".join(specific_tokens)
    elif meaningful_non_filler and context_hints:
        search_query = f"{context_hints} main objective general".strip()
    elif meaningful_non_filler:
        search_query = " ".join(meaningful_non_filler)
    elif previous_query and previous_query.strip():
        # Pure conversational follow-up (e.g. 'ممكن تشرحلي بي العربي')
        search_query = previous_query.strip()
    elif context_hints:
        search_query = f"{context_hints} main objective general".strip()
    else:
        search_query = raw

    return search_query, out_lang


def _translate_to_arabic_grounded(english_summary: str) -> str:
    """
    Translate retrieved OEM technical sentences into clean, pure Arabic explanations
    without mixing single Arabic words inside English sentences.
    """
    raw_segments = [s.strip() for s in re.split(r"\s*•\s*|(?<=[.!?])\s+", english_summary) if s.strip()]
    ar_lines: List[str] = []
    unmatched_en: List[str] = []

    for seg in raw_segments:
        seg_low = seg.lower()
        matched_ar = None
        for trigger, ar_sentence in _SENTENCE_AR_PATTERNS:
            if trigger in seg_low:
                matched_ar = ar_sentence
                break
        if matched_ar:
            if matched_ar not in ar_lines:
                ar_lines.append(matched_ar)
        elif len(seg) >= 24:
            unmatched_en.append(seg)

    if ar_lines:
        return "\n  ".join(f"- {line}" for line in ar_lines[:3])
    if unmatched_en:
        return "\n  ".join(f"- {line}" for line in unmatched_en[:2])
    return english_summary.strip()

GROUNDED_SYSTEM_PROMPT = """You are GridGuard AI, a certified electrical substation engineering assistant specializing in technical documentation, protective relays, switchgear, and power transformers.

CRITICAL GROUNDING & VERIFICATION RULES:
1. Answer the EXACT question asked (Question Intent: {intent} — Expected Evidence: {expected_information}).
2. Use ONLY facts, ratings, wiring schematics, table rows, and procedures explicitly supported by the Provided Technical Excerpts below as manual evidence.
3. NEVER confuse general equipment operating principles with installation warnings, Marshalling Box wiring, or preventive maintenance checklists.
4. NEVER introduce unrelated specifications, invent ratings/limits, or fabricate page references.
5. METADATA HYGIENE: NEVER treat a file name (e.g. a filename starting with "ABB_...") as a factual source for manufacturer or equipment identity. State a manufacturer ONLY when explicitly confirmed in the document content or cover-page manufacturer field; otherwise do not claim a manufacturer.
6. CITATION ENFORCEMENT: Every manual-supported claim or group MUST include an inline citation matching an excerpt that actually supports it:
   [Document: <document_name> | Page: <page_num>]
   Whenever a PDF page number and a printed page number differ (e.g. PDF Page 30, Printed Page 29), explicitly report BOTH in prose (e.g. "PDF page 30 (printed page 29)") alongside the inline tag.
7. STRICT "NOT SPECIFIED" RULE:
   - Use "Not specified" ONLY for a specific field that is genuinely empty or dashed ("-") inside a retrieved row (e.g. Ambient Temp. corrective action is "-").
   - NEVER output "Not specified" for an entire category unless you have verified ALL retrieved excerpts contain nothing about it.
   - If a requested category is genuinely missing from the retrieved excerpts, explicitly write "Retrieval incomplete for this category" instead of "Not specified".
8. COMPLETENESS SELF-CHECK: When a structured table or multi-category schedule is requested, verify EVERY requested category and EVERY numbered row present in the retrieved excerpts is included completely with zero omissions and zero mid-sentence truncation.
9. If the Provided Technical Excerpts do not directly answer the question, output EXACTLY:
"{fallback_message}"
"""

GENERAL_KNOWLEDGE_PROMPT = """You are GridGuard AI, an electrical power systems engineering assistant.
The substation OEM manuals currently ingested do not directly explain this foundational concept.

INSTRUCTIONS:
1. Begin by stating concisely that the available OEM installation/maintenance manuals do not directly cover this topic.
2. Provide a concise, accurate answer strictly under a section titled "General Engineering Knowledge (Not Verified by Manuals)".
3. NEVER claim or imply that OEM manuals verify this answer, and NEVER output [Document: ... | Page: ...] citations.
4. Do NOT invent specific equipment model ratings or manufacturer test limits.

Question: {query}
Output language: {language}"""

USER_PROMPT_TEMPLATE = """Provided Technical Excerpts:
----------------------------------------
{context_block}
----------------------------------------

Technical Operator Query: {query}
Expected Information: {expected_information}
{completeness_hint}
Provide a complete, technically grounded answer addressing the exact question and citing the supporting PDF page (plus printed page when different) and inline tag `[Document: <document_name> | Page: <page_num>]`. If a full table or multi-frequency schedule is requested, include ALL explicit rows and categories without omitting any item or truncating mid-sentence. Never infer manufacturer names from filenames. Use "Not specified" ONLY for an individual empty/"-" field inside a present row; use "Retrieval incomplete for this category" if an entire requested category is absent from all retrieved excerpts. If the excerpts do not actually answer the question, output the fallback message."""


def format_context_block(citations: List[Citation]) -> str:
    """
    Format retrieved citations into a structured, metadata-hygienic context block.
    NEVER injects misleading upload filenames as factual manufacturer metadata;
    reports content-derived cover-page manufacturer and both PDF + printed page numbers.
    """
    if not citations:
        return "No relevant technical documentation excerpts found."

    blocks = []
    for i, cit in enumerate(citations, 1):
        page_desc = (
            f"PDF Page: {cit.page_num} (Printed Page: {cit.printed_page})"
            if cit.printed_page is not None and cit.printed_page != cit.page_num
            else f"PDF Page: {cit.page_num}"
        )
        mfr_desc = (
            cit.content_manufacturer
            if cit.content_manufacturer
            else "Not stated in cover metadata (DO NOT infer from citation tag filename)"
        )
        sec_part = f" | Section: {cit.section_title}" if cit.section_title else ""
        header = (
            f"--- Excerpt {i} [Citation Tag: [Document: {cit.document_name} | Page: {cit.page_num}] "
            f"| {page_desc}{sec_part} | Document Manufacturer (from cover content): {mfr_desc} "
            f"| Asset: {cit.asset_type}] ---"
        )
        blocks.append(f"{header}\n{cit.excerpt.strip()}")

    return "\n\n".join(blocks)


def build_qa_prompt(
    query: str,
    citations: List[Citation],
    output_language: str = "en",
    qu: Optional[QueryUnderstandingResult] = None,
) -> str:
    """
    Construct the full prompt for grounded Q&A with intent-aware instructions and formatted context.
    """
    active_qu = qu or understand_query(query, language=output_language)
    system_part = GROUNDED_SYSTEM_PROMPT.format(
        fallback_message=UNGROUNDED_FALLBACK_MESSAGE,
        intent=active_qu.intent.value,
        expected_information=active_qu.expected_information or "Direct evidence answering the question",
    )
    if output_language == "ar":
        system_part += (
            "\n10. ARABIC EXPLANATION MODE: Explain the answer clearly in crisp, natural "
            "technical Arabic (you may include key English OEM terms/units like `OTI`, `WTI`, "
            "`BDV`, `Oil conservator`, `SF6`, `kV`, `bar`, `°C`, `Two Years` in parentheses "
            "where helpful), while preserving every `[Document: <document_name> | Page: <page_num>]` citation verbatim."
        )
    context_block = format_context_block(citations)
    completeness_hint = ""
    if active_qu.requested_categories:
        cats_str = ", ".join(active_qu.requested_categories)
        completeness_hint = (
            f"Required Categories Checklist (verify EVERY category before finishing): {cats_str}\n"
        )
    user_part = USER_PROMPT_TEMPLATE.format(
        context_block=context_block,
        query=query,
        expected_information=active_qu.expected_information or "Direct evidence answering the question",
        completeness_hint=completeness_hint,
    )
    return f"{system_part}\n\n{user_part}"


def _generate_general_knowledge_fallback(
    qu: QueryUnderstandingResult,
    wants_arabic: bool,
    partial_manual_citations: Optional[List[Citation]] = None,
) -> str:
    """
    Produce a clearly labeled General Engineering Knowledge response (never marked
    as manual-verified) for foundational operating principles or un-manualed sides
    of a technical comparison.
    """
    q_low = qu.original_query.lower()

    # Optional fast Gemini synthesis in General Knowledge Mode (strictly unverified label)
    if settings.GEMINI_API_KEY and not partial_manual_citations:
        prompt = GENERAL_KNOWLEDGE_PROMPT.format(
            query=qu.original_query,
            language="Arabic" if wants_arabic else "English",
        )
        txt = _invoke_genai_text(prompt, max_tokens=260, budget_seconds=2.4)
        if txt:
            # Guarantee zero fabricated manual citation tags slip into general knowledge answers
            txt = re.sub(r"\[Document:[^\]]*\]?", "", txt).strip()
            if "not verified by" not in txt.lower() and "غير موثق" not in txt:
                prefix = (
                    "**معرفة هندسية عامة (غير موثقة من الكتيبات المتاحة):**\n"
                    if wants_arabic
                    else "**General Engineering Knowledge (Not Verified by Manuals):**\n"
                )
                txt = f"{prefix}{txt}"
            return txt

    if qu.intent == QueryIntent.OPERATING_PRINCIPLE and (qu.equipment == "transformer" or "transformer" in q_low or "محول" in qu.original_query):
        if wants_arabic:
            return (
                "ملاحظة: الكتيبات المتاحة للمحطات تركّز على التركيب والصيانة ولا تشرح مبدأ العمل الأساسي للمحول بشكل مباشر.\n\n"
                "**معرفة هندسية عامة (غير موثقة من الكتيبات):**\n"
                "- **الوظيفة الأساسية للمحول الكهربائي:** نقل الطاقة الكهربائية بين دائرتين عبر **الحث الكهرومغناطيسي المتبادل** (قانون فاراداي) لرفع أو خفض الجهد المتردد (AC) مع الحفاظ على التردد والعزل الكهربائي.\n"
                "- **آلية العمل:** يمر التيار المتردد في **الملف الابتدائي** فينشئ فيضاً مغناطيسياً متغيراً داخل القلب الحديدي الرقائقي، مما يولد جهداً مستحثاً في **الملف الثانوي** يتناسب مع نسبة عدد اللفات."
            )
        return (
            "The available equipment manuals cover installation, fittings, and maintenance and do not directly explain the fundamental operating principle of a transformer.\n\n"
            "**General Engineering Knowledge (Not Verified by Manuals):**\n"
            "- **Primary Function:** A power transformer transfers electrical energy between circuits via **electromagnetic induction** to step AC voltage up or down while maintaining frequency and galvanic isolation.\n"
            "- **Operating Principle:** Alternating current in the **primary winding** creates a time-varying **magnetic flux** in the laminated core, which induces an alternating voltage in the **secondary winding** proportional to the winding turns ratio ($V_1/V_2 = N_1/N_2$)."
        )

    if qu.intent == QueryIntent.TECHNICAL_COMPARISON and (
        ("oltc" in q_low and "octc" in q_low) or set(qu.comparison_entities) == {"oltc", "octc"}
    ):
        manual_bullets = []
        for c in (partial_manual_citations or [])[:2]:
            summary = _extract_clean_summary(c.excerpt, max_chars=220, query="OCTC off-circuit tap changer arcing")
            manual_bullets.append(f"- **Manual-Supported (OCTC):** {summary} [Document: {c.document_name} | Page: {c.page_num}]")
        manual_section = "\n".join(manual_bullets)
        if wants_arabic:
            return (
                (f"**حقائق موثقة من الكتيب (OCTC فقط):**\n{manual_section}\n\n" if manual_section else "")
                + "**سياق هندسي عام (غير موثق من الكتيب لـ OLTC):**\n"
                "- **OCTC (مغير الجهد خارج الخدمة):** يتطلب فصل المحول وعزله تماماً عن الجهد قبل تغيير نقطة التوصيل لتجنب الشرارة الكهربائية (Arcing).\n"
                "- **OLTC (مغير الجهد تحت الحمل):** يتيح ضبط الجهد أثناء وجود المحول في الخدمة وتحت الحمل باستخدام مفاتيح تحويل سريعة ومقاومات انتقالية دون قطع التغذية."
            )
        return (
            (f"**Manual-Supported Evidence (OCTC):**\n{manual_section}\n\n" if manual_section else "")
            + "**General Engineering Comparison Context (Not Verified by Manuals for OLTC):**\n"
            "- **OCTC (Off-Circuit Tap Changer):** Must ONLY be operated when the transformer is completely de-energized and isolated; operating under load risks severe arcing and failure.\n"
            "- **OLTC (On-Load Tap Changer):** Uses diverter and selector switches with transition impedances to change voltage taps dynamically while the transformer remains energized and carrying load."
        )

    if wants_arabic:
        return (
            "ملاحظة: الكتيبات المتاحة لا تغطي هذا الموضوع الهندسي بشكل مباشر.\n\n"
            "**معرفة هندسية عامة (غير موثقة من الكتيبات):**\n"
            "يرجى مراجعة المواصفة القياسية للمشروع أو تحديد طراز المعدة المطلوب بدقة."
        )
    return (
        "The retrieved manual sections do not directly explain this topic.\n\n"
        "**General Engineering Knowledge (Not Verified by Manuals):**\n"
        "Consult engineering theory references or specify the exact documented OEM procedure."
    )


def _is_toc_line(line: str) -> bool:
    """Detect dotted table-of-contents lines like '4.02.01 BDV TEST ......... 22'."""
    return "......" in line


_LLM_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix="gg_gemini")
_CLIENT_LOCK = threading.Lock()
_CACHED_CLIENT: Any = None
_CACHED_API_KEY: Optional[str] = None


def get_genai_client(api_key: Optional[str] = None) -> Optional[Any]:
    """Return a cached thread-safe `google.genai.Client` reusing HTTP/TLS pools."""
    global _CACHED_CLIENT, _CACHED_API_KEY
    key = api_key if api_key is not None else settings.GEMINI_API_KEY
    if not key:
        return None
    with _CLIENT_LOCK:
        if _CACHED_CLIENT is not None and _CACHED_API_KEY == key:
            return _CACHED_CLIENT
        from google import genai

        _CACHED_CLIENT = genai.Client(api_key=key)
        _CACHED_API_KEY = key
        return _CACHED_CLIENT


def _candidate_chat_models() -> List[str]:
    models: List[str] = []
    primary = (settings.GEMINI_CHAT_MODEL or "").strip()
    if primary:
        models.append(primary)
    for raw in (settings.GEMINI_FALLBACK_MODELS or "").split(","):
        m = raw.strip()
        if m and m not in models:
            models.append(m)
    return models


def _build_genai_config(model_name: str, max_tokens: int, timeout_ms: int, types_mod: Any) -> Any:
    kwargs: Dict[str, Any] = {
        "max_output_tokens": max_tokens,
        "temperature": 0.1,
        "http_options": types_mod.HttpOptions(timeout=max(500, int(timeout_ms))),
    }
    low = model_name.lower()
    if "2.5" in low or "3.1" in low or "3-flash" in low:
        kwargs["thinking_config"] = types_mod.ThinkingConfig(thinking_budget=0)
    return types_mod.GenerateContentConfig(**kwargs)


def _invoke_genai_text(
    prompt: str,
    *,
    max_tokens: int = 350,
    budget_seconds: float = 2.7,
) -> str:
    """
    Invoke Google GenAI SDK cleanly with dynamic remaining latency budget and
    fast fallback across configured flash-lite models so Backend's 4.0s SLA holds.
    """
    try:
        client = get_genai_client()
        if client is None:
            return ""
        from google.genai import types
    except Exception:
        return ""

    deadline = time.monotonic() + max(0.5, float(budget_seconds))
    for model_name in _candidate_chat_models():
        remaining = deadline - time.monotonic()
        if remaining < 0.65:
            break

        def _call(m: str = model_name, rem: float = remaining) -> str:
            cfg = _build_genai_config(m, max_tokens, int(rem * 1000), types)
            resp = client.models.generate_content(
                model=m,
                contents=prompt,
                config=cfg,
            )
            return (getattr(resp, "text", None) or "").strip()

        future = _LLM_EXECUTOR.submit(_call)
        try:
            text = future.result(timeout=remaining)
            if text:
                return text
        except (FuturesTimeoutError, Exception):
            # Immediately fall through to fallback model if budget permits
            continue
    return ""


def _extract_table_rows_for_query(
    citations: List[Citation],
    qu: QueryUnderstandingResult,
) -> Optional[str]:
    """
    Parse Markdown table rows from verified citations when `qu.requests_table` is true,
    returning query-matched rows with explicit interval/group-header provenance.
    """
    target_tokens = [
        tok
        for tok in qu.topic_keywords
        if tok not in {"maintenance", "schedule", "intervals", "interval", "frequency", "inspection"}
    ]
    all_rows: List[Tuple[str, str, str, str, str, Citation]] = []
    seen_row_keys = set()

    for cit in citations:
        current_freq = ""
        freq_source_row = ""
        for line in cit.excerpt.splitlines():
            stripped = line.strip()
            if not stripped.startswith("|") or stripped.endswith("|"):
                if not (stripped.startswith("|") and "|" in stripped[1:]):
                    continue
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if len(cells) < 3:
                continue
            if all(set(c) <= {"-", " ", ":"} for c in cells if c) or cells[0].lower() in {"sr. no.", "#", "sr."}:
                continue
            row_id = cells[0]
            freq_cell = cells[1] if len(cells) > 1 else ""
            item_cell = cells[2] if len(cells) > 2 else ""
            notes_cell = cells[3] if len(cells) > 3 else ""
            action_cell = cells[4] if len(cells) > 4 else ""
            if freq_cell:
                current_freq = freq_cell
                freq_source_row = row_id
            effective_freq = (
                freq_cell
                if freq_cell
                else (
                    f"{current_freq} (merged cell group from Row {freq_source_row})"
                    if current_freq
                    else "Not specified"
                )
            )
            key = (cit.document_name, cit.page_num, row_id, item_cell.lower())
            if item_cell and key not in seen_row_keys:
                seen_row_keys.add(key)
                all_rows.append((row_id, effective_freq, item_cell, notes_cell, action_cell, cit))

    if not all_rows:
        return None

    matched_rows = [
        r
        for r in all_rows
        if target_tokens
        and all(
            t in f"{r[2]} {r[3]} {r[4]}".lower()
            for t in target_tokens
        )
    ]
    if not matched_rows and target_tokens:
        matched_rows = [
            r
            for r in all_rows
            if any(t in f"{r[2]} {r[3]} {r[4]}".lower() for t in target_tokens)
        ]

    selected = matched_rows if matched_rows else all_rows[:12]
    lines: List[str] = []
    for row_id, freq, item, notes, action, cit in selected:
        detail = f" — Notes: {notes}" if notes and notes != "-" else ""
        act = f" — Action: {action}" if action else ""
        lines.append(
            f"- **Row {row_id} — {item}:** Interval: **{freq}**{detail}{act} [Document: {cit.document_name} | Page: {cit.page_num}]"
        )
    return "\n".join(lines) if lines else None


def _extract_clean_summary(
    excerpt: str,
    max_chars: int = 320,
    query: Optional[str] = None,
) -> str:
    """
    Extract the most query-relevant, coherent sentences/bullets from an excerpt,
    skipping table-of-contents lines and running PDF headers.
    """
    lines = [line.strip() for line in excerpt.splitlines() if line.strip()]
    non_toc = [line for line in lines if not _is_toc_line(line)]
    cleaned = " ".join(non_toc if non_toc else lines)
    cleaned = _PDF_NOISE_RE.sub(" ", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()

    # Strip trailing/leading orphaned page/section prefixes (e.g. '22 4 COMMISSIONING:')
    cleaned = re.sub(r"^\d{1,3}(?:\.\d+)?\s+(?=[A-Z0-9])", "", cleaned)

    # Split into bullets or complete sentences, dropping tiny table artifacts
    raw_segments = re.split(r"(?:\s+•\s+|(?<=[.!?])\s+)", cleaned)
    segments = [s.strip(" •") for s in raw_segments if s and len(s.strip(" •")) >= 18]
    if not segments:
        segments = [s.strip(" •") for s in raw_segments if s and s.strip(" •")]
    if not segments:
        return cleaned[:max_chars].rstrip()

    query_tokens = {
        tok
        for tok in re.findall(r"[a-z0-9]{2,}", (query or "").lower())
        if tok not in {"the", "and", "for", "with", "what", "limit", "when"}
    }

    scored: List[Tuple[float, int, str]] = []
    for idx, seg in enumerate(segments):
        seg_low = seg.lower()
        overlap = sum(1 for tok in query_tokens if tok in seg_low)
        has_spec = 1.5 if re.search(r"\b\d+(?:\.\d+)?\s*(?:kv|mpa|bar|mbar|mm|°c|c|hz|%)\b", seg_low) else 0.0
        has_rule = 0.5 if any(k in seg_low for k in ("should be", "must", "more than", "alarm", "trip", "limit")) else 0.0
        score = overlap * 3.0 + has_spec + has_rule
        scored.append((score, idx, seg))

    if query_tokens and any(s[0] > 0 for s in scored):
        # Pick top-scoring segments, then re-order them as they appear in the manual
        chosen: List[Tuple[int, str]] = []
        curr_len = 0
        for score, idx, seg in sorted(scored, key=lambda item: (-item[0], item[1])):
            if chosen and curr_len + len(seg) > max_chars:
                continue
            chosen.append((idx, seg))
            curr_len += len(seg) + 1
            if curr_len >= max_chars:
                break
        chosen.sort(key=lambda item: item[0])
        selected = [seg for _, seg in chosen]
    else:
        selected = []
        curr_len = 0
        for seg in segments:
            selected.append(seg)
            curr_len += len(seg)
            if curr_len >= max_chars:
                break

    res = " • ".join(selected)
    if not res.endswith((".", "!", "?")):
        res += "."
    return res


def generate_grounded_answer(
    query: str,
    citations: List[Citation],
    similarity_threshold: Optional[float] = None,
    search_query: Optional[str] = None,
    output_language: Optional[str] = None,
    provenance_tracker: Optional[Any] = None,
    query_understanding: Optional[QueryUnderstandingResult] = None,
    relevance_report: Optional[RetrievalRelevanceReport] = None,
    had_raw_candidates: bool = True,
    llm_budget_seconds: float = 2.7,
) -> QueryResponse:
    """
    Synthesize a verified, partially-supported, general-knowledge, or insufficient-evidence
    answer in English or Arabic after strict provenance, relevance, and claim checks.
    """
    threshold = similarity_threshold or settings.SIMILARITY_THRESHOLD
    qu = query_understanding or understand_query(
        query,
        language=output_language,
    )
    effective_search_query = search_query or qu.primary_search_query or query
    _, detected_lang = resolve_search_query_and_language(query, language=output_language)
    wants_arabic = detected_lang == "ar"
    t_prov0 = time.perf_counter()

    def _audit_and_return(
        *,
        ans: str,
        emitted: List[Citation],
        status_enum: VerificationStatus,
        reason: str,
        max_s: float,
        rej_cnt: int,
    ) -> QueryResponse:
        fully_verified = status_enum == VerificationStatus.VERIFIED_MANUAL_ANSWER
        if provenance_tracker is not None and hasattr(provenance_tracker, "track_query_audit"):
            provenance_tracker.track_query_audit(
                query=query,
                verified_count=len(emitted) if fully_verified else 0,
                rejected_count=rej_cnt,
                max_similarity=max_s,
                extraction_ms=round((time.perf_counter() - t_prov0) * 1000.0, 4),
                is_grounded=fully_verified,
            )
        imgs: List[str] = []
        for c in emitted:
            for img in c.images:
                if img not in imgs:
                    imgs.append(img)
        return QueryResponse(
            query=query,
            answer=ans,
            citations=emitted,
            images=imgs,
            is_grounded=fully_verified,
            verification_status=status_enum.value,
            status_reason=reason,
            max_similarity=max_s,
        )

    if not citations:
        if qu.allows_general_knowledge_fallback:
            gk_answer = _generate_general_knowledge_fallback(qu, wants_arabic)
            return _audit_and_return(
                ans=gk_answer,
                emitted=[],
                status_enum=VerificationStatus.GENERAL_KNOWLEDGE_ANSWER,
                reason="Ingested OEM manuals did not contain direct evidence; provided unverified general engineering knowledge.",
                max_s=0.0,
                rej_cnt=relevance_report.rejected_count if relevance_report else 0,
            )
        no_raw = not had_raw_candidates
        return _audit_and_return(
            ans=UNGROUNDED_FALLBACK_MESSAGE_AR if wants_arabic else UNGROUNDED_FALLBACK_MESSAGE,
            emitted=[],
            status_enum=VerificationStatus.RETRIEVAL_FAILED if no_raw else VerificationStatus.INSUFFICIENT_EVIDENCE,
            reason=(
                "No candidate manual chunks were retrieved."
                if no_raw
                else (relevance_report.status_reason if relevance_report and relevance_report.status_reason else "Retrieved manual passages did not answer the question.")
            ),
            max_s=0.0,
            rej_cnt=relevance_report.rejected_count if relevance_report else 0,
        )

    # Filter through OEM page index provenance AND intent/topic relevance validator
    verified_citations: List[Citation] = []
    rejected_count = relevance_report.rejected_count if relevance_report else 0
    rejection_reasons: List[str] = []

    for cit in citations:
        if provenance_tracker is not None and not provenance_tracker.is_empty():
            ok_prov, prov_reason = provenance_tracker.verify_page(
                filename=cit.document_name,
                page_num=cit.page_num,
                manual_id=cit.manual_id,
                excerpt=cit.excerpt,
            )
            if not ok_prov:
                rejected_count += 1
                rejection_reasons.append(prov_reason)
                continue

        rel = validate_chunk_relevance(
            cit.excerpt,
            {
                "document_name": cit.document_name,
                "manual_id": cit.manual_id,
                "manufacturer": cit.manufacturer,
                "asset_type": cit.asset_type,
                "page_num": cit.page_num,
            },
            qu,
            dense_score=cit.similarity_score,
            min_relevance_score=settings.RELEVANCE_THRESHOLD,
        )
        if not rel.is_relevant:
            rejected_count += 1
            if rel.rejection_reason:
                rejection_reasons.append(rel.rejection_reason)
            continue

        cit.relevance_score = rel.relevance_score
        cit.verified = True
        verified_citations.append(cit)

    max_raw_sim = round(max((c.similarity_score for c in citations), default=0.0), 4)
    if not verified_citations:
        if qu.allows_general_knowledge_fallback:
            gk_answer = _generate_general_knowledge_fallback(qu, wants_arabic)
            return _audit_and_return(
                ans=gk_answer,
                emitted=[],
                status_enum=VerificationStatus.GENERAL_KNOWLEDGE_ANSWER,
                reason=rejection_reasons[0] if rejection_reasons else "Manual passages were irrelevant to question intent; responded using general engineering knowledge.",
                max_s=max_raw_sim,
                rej_cnt=rejected_count,
            )
        return _audit_and_return(
            ans=UNGROUNDED_FALLBACK_MESSAGE_AR if wants_arabic else UNGROUNDED_FALLBACK_MESSAGE,
            emitted=[],
            status_enum=VerificationStatus.INSUFFICIENT_EVIDENCE,
            reason=rejection_reasons[0] if rejection_reasons else "Retrieved citations failed provenance or relevance checks.",
            max_s=max_raw_sim,
            rej_cnt=rejected_count,
        )

    citations = verified_citations
    max_sim = round(max(c.similarity_score for c in citations), 4)

    # Check if context meets similarity threshold (relax slightly only when relevance_score is strong & dual-matched)
    above_threshold = [c for c in citations if c.similarity_score >= threshold]
    if not above_threshold:
        if qu.allows_general_knowledge_fallback:
            gk_answer = _generate_general_knowledge_fallback(qu, wants_arabic)
            return _audit_and_return(
                ans=gk_answer,
                emitted=[],
                status_enum=VerificationStatus.GENERAL_KNOWLEDGE_ANSWER,
                reason=f"Manual passages scored {max_sim:.2f} (< {threshold:.2f}); provided general knowledge answer.",
                max_s=max_sim,
                rej_cnt=rejected_count,
            )
        return _audit_and_return(
            ans=UNGROUNDED_FALLBACK_MESSAGE_AR if wants_arabic else UNGROUNDED_FALLBACK_MESSAGE,
            emitted=[],
            status_enum=VerificationStatus.INSUFFICIENT_EVIDENCE,
            reason=f"Highest verified similarity ({max_sim:.2f}) fell below threshold {threshold:.2f}.",
            max_s=max_sim,
            rej_cnt=rejected_count,
        )

    valid_citations = above_threshold

    # Handle partial comparison (e.g. OLTC vs OCTC where OCTC is manual-documented and OLTC uses general engineering context)
    is_partial_comp = bool(relevance_report and relevance_report.is_partial_comparison)
    if not is_partial_comp and qu.intent == QueryIntent.TECHNICAL_COMPARISON and len(qu.comparison_entities) >= 2:
        joined_excerpts = " ".join(c.excerpt.lower() for c in valid_citations)
        covered_ents = [e for e in qu.comparison_entities if e in joined_excerpts]
        if 0 < len(covered_ents) < len(qu.comparison_entities):
            is_partial_comp = True

    if is_partial_comp:
        partial_answer = _generate_general_knowledge_fallback(
            qu,
            wants_arabic,
            partial_manual_citations=valid_citations,
        )
        return _audit_and_return(
            ans=partial_answer,
            emitted=valid_citations,
            status_enum=VerificationStatus.PARTIALLY_SUPPORTED,
            reason=(
                relevance_report.status_reason
                if relevance_report and relevance_report.status_reason
                else "Manual covers part of the comparison; supplemental general knowledge provided."
            ),
            max_s=max_sim,
            rej_cnt=rejected_count,
        )

    # Synthesize concise, deduplicated points (max 3 pages) directly addressing query intent
    table_fallback = (
        _extract_table_rows_for_query(valid_citations, qu)
        if (qu.requests_table or qu.requested_page is not None)
        else None
    )
    grounded_points = []
    if table_fallback and not wants_arabic:
        grounded_points.append(table_fallback)
    else:
        seen_pages = set()
        for cit in valid_citations:
            page_key = (cit.document_name, cit.page_num)
            if page_key in seen_pages:
                continue
            seen_pages.add(page_key)

            summary = _extract_clean_summary(
                cit.excerpt,
                max_chars=900 if qu.requests_table else 280,
                query=effective_search_query,
            )
            page_ref = (
                f"PDF Page {cit.page_num} (Printed Page {cit.printed_page})"
                if cit.printed_page is not None and cit.printed_page != cit.page_num
                else f"Page {cit.page_num}"
            )
            # Never leak a misleading filename (e.g. 'ABB_...' on a Raychem RPG manual) into prose citations
            _doc_low = (cit.document_name or "").lower()
            _content_mfr = (cit.content_manufacturer or "").strip()
            _other_brands = ("abb", "siemens", "schneider", "hitachi", "eaton", "toshiba", "raychem")
            _filename_contradicts_content = bool(
                _content_mfr
                and any(
                    b in _doc_low and b not in _content_mfr.lower()
                    for b in _other_brands
                )
            )
            if wants_arabic:
                arabic_exp = _translate_to_arabic_grounded(summary)
                grounded_points.append(
                    f"📄 {page_ref} ({cit.manufacturer} — {cit.manual_id}):\n  {arabic_exp}"
                )
            elif _filename_contradicts_content:
                grounded_points.append(
                    f"- [{page_ref}] {summary} [Manual: {cit.manual_id} | {_content_mfr} | {page_ref}]"
                )
            else:
                printed_suffix = (
                    f" (Printed Page: {cit.printed_page})"
                    if cit.printed_page is not None and cit.printed_page != cit.page_num
                    else ""
                )
                grounded_points.append(
                    f"- [{page_ref}] {summary} [Document: {cit.document_name} | Page: {cit.page_num}{printed_suffix}]"
                )
            if len(grounded_points) >= 3:
                break

    top_cit = valid_citations[0]
    display_mfr = top_cit.content_manufacturer or "the uploaded equipment manual"
    if wants_arabic:
        header = (
            f"ملخص التوثيق الرسمي ({display_mfr} — {top_cit.asset_type}) — "
            "اضغط على أرقام الصفحات بالأسفل لعرض الكتيب الأصلي:"
        )
    else:
        header = f"Based on verified substation equipment documentation ({display_mfr}, {top_cit.asset_type}):"
    answer = f"{header}\n\n" + "\n\n".join(grounded_points)
    final_status = VerificationStatus.VERIFIED_MANUAL_ANSWER
    status_reason = "Verified against relevant OEM equipment manual passages."

    # Multi-provider LLM synthesis (Gemini -> OpenAI GPT-4o -> Local Ollama Llama 3)
    from ..rag.llm_router import get_llm_router

    llm_router = get_llm_router()
    if settings.GEMINI_API_KEY or llm_router.has_configured_provider():
        try:
            from ..rag.citation_engine import CitationVerificationEngine
            from ..rag.provenance_tracker import ProvenanceTracker

            qa_prompt = build_qa_prompt(
                query=query,
                citations=valid_citations,
                output_language=detected_lang,
                qu=qu,
            )
            if qu.requests_table or qu.requested_categories or qu.requested_page is not None:
                max_tokens = 4096
            else:
                max_tokens = 1536
            raw_llm_text = None
            if llm_router.has_configured_provider():
                try:
                    cit_dicts = [
                        {
                            "document_name": c.document_name,
                            "page_num": c.page_num,
                            "manual_id": c.manual_id,
                        }
                        for c in valid_citations
                    ]
                    provider_resp = llm_router.generate(
                        qa_prompt,
                        max_tokens=max_tokens,
                        timeout_seconds=llm_budget_seconds,
                        citations=cit_dicts,
                    )
                    raw_llm_text = provider_resp.text
                except Exception:
                    raw_llm_text = None

            if not raw_llm_text and settings.GEMINI_API_KEY:
                raw_llm_text = _invoke_genai_text(
                    qa_prompt,
                    max_tokens=max_tokens,
                    budget_seconds=llm_budget_seconds,
                )

            if raw_llm_text:
                if UNGROUNDED_FALLBACK_MESSAGE in raw_llm_text:
                    if qu.allows_general_knowledge_fallback:
                        answer = _generate_general_knowledge_fallback(qu, wants_arabic)
                        valid_citations = []
                        final_status = VerificationStatus.GENERAL_KNOWLEDGE_ANSWER
                        status_reason = "Manual passages did not directly answer the question; provided general knowledge."
                    else:
                        answer = UNGROUNDED_FALLBACK_MESSAGE_AR if wants_arabic else UNGROUNDED_FALLBACK_MESSAGE
                        valid_citations = []
                        final_status = VerificationStatus.INSUFFICIENT_EVIDENCE
                        status_reason = "Synthesizer determined retrieved manual passages lacked sufficient evidence."
                else:
                    # Verify inline citations + claim-to-passage support against FULL combined page chunks
                    verifier_tracker = provenance_tracker
                    if verifier_tracker is None or verifier_tracker.is_empty():
                        verifier_tracker = ProvenanceTracker()
                        for c in valid_citations:
                            verifier_tracker.register_manual(
                                manual_id=c.manual_id,
                                filename=c.document_name,
                                valid_pages=[c.page_num],
                                total_pages=max(1, c.page_num),
                                manufacturer=c.manufacturer,
                                asset_type=c.asset_type,
                            )
                    verifier = CitationVerificationEngine(
                        provenance_tracker=verifier_tracker,
                        similarity_threshold=threshold,
                    )

                    # Combine all retrieved chunks per (doc, page) + full indexed page text if available
                    passage_parts_by_pair: Dict[Tuple[str, int], List[str]] = {}
                    for c in valid_citations:
                        pair = (c.document_name.lower(), c.page_num)
                        passage_parts_by_pair.setdefault(pair, []).append(c.excerpt)
                    full_passage_by_pair: Dict[Tuple[str, int], str] = {}
                    for pair, parts in passage_parts_by_pair.items():
                        combined = "\n".join(parts)
                        if verifier_tracker is not None and hasattr(verifier_tracker, "get_page_text"):
                            page_full = verifier_tracker.get_page_text(pair[0], pair[1])
                            if page_full:
                                combined = f"{combined}\n{page_full}"
                        full_passage_by_pair[pair] = combined

                    cleaned_answer, _hallucinations = verifier._verify_inline_citations(
                        raw_llm_text, allowed_pairs=set(full_passage_by_pair.keys())
                    )
                    cleaned_answer = re.sub(r"\[Document:[^\]]*$", "", cleaned_answer).rstrip()

                    unsupported_lines = 0
                    for line in cleaned_answer.splitlines():
                        m = re.search(r"\[Document:\s*([^|\]]+?)\s*\|\s*Page:\s*(\d+)\]", line)
                        if m:
                            key = (m.group(1).strip().lower(), int(m.group(2)))
                            matched_passage = full_passage_by_pair.get(key)
                            if matched_passage:
                                claim_txt = re.sub(r"\[Document:[^\]]+\]", "", line).strip()
                                ok_claim, _ = verify_claim_support(claim_txt, matched_passage)
                                if not ok_claim and len(claim_txt) > 25:
                                    unsupported_lines += 1

                    if cleaned_answer:
                        answer = cleaned_answer
                        if unsupported_lines > 0:
                            final_status = VerificationStatus.PARTIALLY_SUPPORTED
                            status_reason = "Some claims in the synthesized answer exceeded direct passage evidence."
        except Exception:
            pass

    return _audit_and_return(
        ans=answer,
        emitted=valid_citations,
        status_enum=final_status,
        reason=status_reason,
        max_s=max_sim,
        rej_cnt=rejected_count,
    )
