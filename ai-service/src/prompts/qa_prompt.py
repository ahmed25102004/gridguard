import re
from typing import Dict, List, Optional, Tuple
from ..config import settings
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
]

_PDF_NOISE_RE = re.compile(
    r"(?:Revision\s+\d+|INSTALLATION\s+AND\s+OPERATING\s+INSTRUCTIONS|861-\d+\.\d+|\b\d{1,3}/\d{2,3}\b|\bDescription\b|\bInstallation\b|➭)",
    re.IGNORECASE,
)


def _normalize_token_stream(text: str) -> str:
    return re.sub(r"[^\w\u0600-\u06FF\s.-]", " ", text.lower())


def resolve_search_query_and_language(
    query: str,
    previous_query: Optional[str] = None,
    language: Optional[str] = None,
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
        t
        for t in tokens
        if t not in _META_FILLER_TOKENS and len(t) >= 2 and not _ARABIC_CHAR_RE.search(t)
    ]

    if expanded_terms:
        base_terms = " ".join(dict.fromkeys(expanded_terms))
        if meaningful_non_filler:
            search_query = f"{' '.join(meaningful_non_filler)} {base_terms}".strip()
        elif previous_query and previous_query.strip():
            search_query = f"{previous_query.strip()} {base_terms}".strip()
        else:
            search_query = base_terms
    elif meaningful_non_filler:
        # User supplied real English technical tokens alongside Arabic/meta words
        search_query = " ".join(meaningful_non_filler)
    elif previous_query and previous_query.strip():
        # Pure conversational follow-up (e.g. 'ممكن تشرحلي بي العربي')
        search_query = previous_query.strip()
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

GROUNDED_SYSTEM_PROMPT = """You are GridGuard AI, a certified electrical substation engineering assistant specializing in technical documentation, protective relays, switchgear, and power transformers (ABB, Siemens, Schneider Electric).

CRITICAL GROUNDING RULES:
1. Answer ONLY using the facts, ratings, wiring schematics, and procedures explicitly stated in the Provided Technical Excerpts below.
2. NEVER guess, extrapolate, or assume unstated specifications. If the excerpts do not contain the exact information needed, output EXACTLY:
"{fallback_message}"
3. CITATION ENFORCEMENT: Every statement, step, or technical parameter MUST include an inline citation citing the exact document name and page number, in the format:
   [Document: <document_name> | Page: <page_num>]
4. Highlight safety warnings, trip curves, and operational voltage/current limits prominently when present.
"""

USER_PROMPT_TEMPLATE = """Provided Technical Excerpts:
----------------------------------------
{context_block}
----------------------------------------

Technical Operator Query: {query}

Provide a concise, technically grounded answer citing the source document and page number for each point. If the excerpts are insufficient, output the fallback message."""


def format_context_block(citations: List[Citation]) -> str:
    """
    Format a list of retrieved citations into a structured, labeled context block.
    """
    if not citations:
        return "No relevant technical documentation excerpts found."

    blocks = []
    for i, cit in enumerate(citations, 1):
        header = f"--- Excerpt {i} [Document: {cit.document_name} | Manufacturer: {cit.manufacturer} | Asset: {cit.asset_type} | Page: {cit.page_num} | Similarity: {cit.similarity_score:.2f}] ---"
        blocks.append(f"{header}\n{cit.excerpt.strip()}")

    return "\n\n".join(blocks)


def build_qa_prompt(
    query: str,
    citations: List[Citation],
    output_language: str = "en",
) -> str:
    """
    Construct the full prompt for grounded Q&A with system instructions and formatted context.
    """
    system_part = GROUNDED_SYSTEM_PROMPT.format(
        fallback_message=UNGROUNDED_FALLBACK_MESSAGE
    )
    if output_language == "ar":
        system_part += (
            "\n5. ARABIC EXPLANATION MODE: Explain the answer clearly in Arabic while keeping exact "
            "technical numbers, units, and `[Document: <document_name> | Page: <page_num>]` citations verbatim."
        )
    context_block = format_context_block(citations)
    user_part = USER_PROMPT_TEMPLATE.format(
        context_block=context_block,
        query=query,
    )
    return f"{system_part}\n\n{user_part}"


def _is_toc_line(line: str) -> bool:
    """Detect dotted table-of-contents lines like '4.02.01 BDV TEST ......... 22'."""
    return "......" in line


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
) -> QueryResponse:
    """
    Synthesize a grounded answer response in English or Arabic.
    If retrieved citations are empty or maximum similarity is below threshold,
    strictly enforces the ungrounded fallback message to eliminate hallucinations.
    """
    threshold = similarity_threshold or settings.SIMILARITY_THRESHOLD
    effective_search_query = search_query or query
    _, detected_lang = resolve_search_query_and_language(query, language=output_language)
    wants_arabic = detected_lang == "ar"

    if not citations:
        return QueryResponse(
            query=query,
            answer=UNGROUNDED_FALLBACK_MESSAGE_AR if wants_arabic else UNGROUNDED_FALLBACK_MESSAGE,
            citations=[],
            is_grounded=False,
            max_similarity=0.0,
        )

    max_sim = max(c.similarity_score for c in citations)

    # Check if context meets the cosine similarity confidence threshold
    if max_sim < threshold:
        return QueryResponse(
            query=query,
            answer=UNGROUNDED_FALLBACK_MESSAGE_AR if wants_arabic else UNGROUNDED_FALLBACK_MESSAGE,
            citations=citations,
            is_grounded=False,
            max_similarity=max_sim,
        )

    # Synthesize concise, deduplicated points (max 3 pages) without duplicating full excerpts
    grounded_points = []
    seen_pages = set()
    for cit in citations:
        if cit.similarity_score < threshold:
            continue
        page_key = (cit.document_name, cit.page_num)
        if page_key in seen_pages:
            continue
        seen_pages.add(page_key)

        summary = _extract_clean_summary(cit.excerpt, max_chars=280, query=effective_search_query)
        if wants_arabic:
            arabic_exp = _translate_to_arabic_grounded(summary)
            grounded_points.append(
                f"📄 صفحة {cit.page_num} ({cit.manufacturer}):\n  {arabic_exp}"
            )
        else:
            grounded_points.append(
                f"- [Page {cit.page_num}] {summary} [Document: {cit.document_name} | Page: {cit.page_num}]"
            )
        if len(grounded_points) >= 3:
            break

    if not grounded_points:
        answer = UNGROUNDED_FALLBACK_MESSAGE_AR if wants_arabic else UNGROUNDED_FALLBACK_MESSAGE
        is_grounded = False
    else:
        top_cit = citations[0]
        if wants_arabic:
            header = (
                f"ملخص التوثيق الرسمي لـ {top_cit.manufacturer} ({top_cit.asset_type}) — "
                "اضغط على أرقام الصفحات بالأسفل لعرض الكتيب الأصلي:"
            )
        else:
            header = f"Based on verified substation equipment documentation for {top_cit.manufacturer} ({top_cit.asset_type}):"
        answer = f"{header}\n\n" + "\n\n".join(grounded_points)
        is_grounded = True

        # Optional LLM synthesis when GEMINI_API_KEY is configured
        if settings.GEMINI_API_KEY:
            try:
                import google.generativeai as genai
                genai.configure(api_key=settings.GEMINI_API_KEY)
                llm = genai.GenerativeModel("gemini-3.8-flash")
                qa_prompt = build_qa_prompt(
                    query=query,
                    citations=citations,
                    output_language=detected_lang,
                )
                resp = llm.generate_content(qa_prompt, request_options={"timeout": 4})
                if resp and resp.text and resp.text.strip():
                    answer = resp.text.strip()
                    is_grounded = UNGROUNDED_FALLBACK_MESSAGE not in answer
            except Exception:
                pass

    valid_citations = [c for c in citations if c.similarity_score >= threshold]
    relevant_images: List[str] = []
    for c in valid_citations:
        for img in c.images:
            if img not in relevant_images:
                relevant_images.append(img)

    return QueryResponse(
        query=query,
        answer=answer,
        citations=valid_citations,
        images=relevant_images,
        is_grounded=is_grounded,
        max_similarity=max_sim,
    )
