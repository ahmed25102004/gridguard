"""
GridGuard AI - Citation Verification Engine & 50-Query Benchmark Test Suite (Sprint 4)
Student 4: AI Engineer 2 (RAG Assistant & Anomaly Detection)
Lane 2: AI Service (RAG & Stream)
"""

import sys
from pathlib import Path

import pytest

_AI_SERVICE_DIR = Path(__file__).resolve().parent.parent
if str(_AI_SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(_AI_SERVICE_DIR))

from src.config import Settings, settings
from src.embeddings.embedder import OnnxMiniLMEmbedder
from src.evaluation.citation_evaluator import (
    CitationPrecisionEvaluator,
    load_ground_truth_suite,
)
from src.prompts.qa_prompt import generate_grounded_answer
from src.rag.citation_engine import (
    DEFAULT_SIMILARITY_THRESHOLD,
    POLITE_UNGROUNDED_REFUSAL,
    POLITE_UNGROUNDED_REFUSAL_AR,
    CitationVerificationEngine,
    compute_confidence_score,
)
from src.rag.provenance_tracker import ProvenanceTracker
from src.schemas.document import Citation


ABB_PDF = "ABB_DIST_TRAFO_01_distribution-transformer-installation-manual.pdf"
SIEMENS_PDF = "861-96019-en-07-11-17.pdf"
SCHNEIDER_PDF = "SM6_Medium_Voltage_Switchboard_Manual.pdf"


@pytest.fixture
def tracker() -> ProvenanceTracker:
    pt = ProvenanceTracker()
    pt.register_manual(
        manual_id="ABB_DIST_TRAFO_01",
        filename=ABB_PDF,
        total_pages=33,
        manufacturer="ABB",
        asset_type="transformer",
    )
    pt.register_manual(
        manual_id="SIEMENS_8DA10_GIS_01",
        filename=SIEMENS_PDF,
        total_pages=214,
        manufacturer="Siemens",
        asset_type="switchgear",
    )
    pt.register_manual(
        manual_id="SCHNEIDER-SM6-MV-01",
        filename=SCHNEIDER_PDF,
        valid_pages=[4, 12, 19, 26, 33, 41, 48, 54, 61, 69],
        total_pages=69,
        manufacturer="Schneider Electric",
        asset_type="switchboard",
    )
    return pt


@pytest.fixture
def engine(tracker: ProvenanceTracker) -> CitationVerificationEngine:
    return CitationVerificationEngine(
        provenance_tracker=tracker,
        similarity_threshold=DEFAULT_SIMILARITY_THRESHOLD,
    )


def test_default_threshold_is_0_70(engine: CitationVerificationEngine):
    assert engine.similarity_threshold == pytest.approx(0.70)
    assert Settings(_env_file=None).SIMILARITY_THRESHOLD == pytest.approx(0.70)
    assert settings.SIMILARITY_THRESHOLD == pytest.approx(0.70)
    assert settings.GEMINI_CHAT_MODEL == "gemini-3.5-flash-lite"
    assert settings.USE_HYBRID_SEARCH is True


def test_provenance_tracker_verifies_excerpt_matches_page_text():
    pt = ProvenanceTracker(verify_excerpt_in_page=True)
    pt.register_manual(
        manual_id="ABB_DIST_TRAFO_01",
        filename=ABB_PDF,
        valid_pages=[17, 23],
        total_pages=33,
        manufacturer="ABB",
        asset_type="transformer",
        page_texts={
            17: "The buchholz (gas / liquid operated) relay is connected in the pipe work between transformer tank and conservator.",
            23: "BDV value of oil should be more than 50kV at 2.5mm gap.",
        },
    )
    ok_real, _ = pt.verify_page(
        filename=ABB_PDF,
        page_num=17,
        manual_id="ABB_DIST_TRAFO_01",
        excerpt="The buchholz (gas / liquid operated) relay is connected in the pipe work",
    )
    ok_fake_excerpt, reason = pt.verify_page(
        filename=ABB_PDF,
        page_num=17,
        manual_id="ABB_DIST_TRAFO_01",
        excerpt="Completely fabricated nuclear reactor coolant pressure specification",
    )
    assert ok_real is True
    assert ok_fake_excerpt is False
    assert "mismatch" in reason.lower()


def test_valid_provenance_and_compact_citation_schema(engine: CitationVerificationEngine):
    chunks = [
        {
            "text": "The buchholz relay is connected in the pipe work between transformer tank and conservator.",
            "metadata": {
                "manual_id": "ABB_DIST_TRAFO_01",
                "filename": ABB_PDF,
                "page_num": 17,
                "manufacturer": "ABB",
                "asset_type": "transformer",
            },
            "similarity_score": 0.86,
        }
    ]
    res = engine.verify_and_format(
        query="Where is the Buchholz relay installed?",
        chunks=chunks,
    )
    assert res.is_grounded is True
    assert res.citation_precision == 1.0
    assert len(res.citations) == 1
    assert len(res.compact_citations) == 1

    # Strict `[filename, page_num, excerpt_snippet]` schema check
    filename, page_num, snippet = res.compact_citations[0]
    assert filename == ABB_PDF
    assert page_num == 17
    assert "buchholz relay" in snippet.lower()
    assert f"[Document: {ABB_PDF} | Page: 17]" in res.answer


def test_rejects_fabricated_document_names(engine: CitationVerificationEngine):
    fake_chunk = {
        "text": "Set SF6 trip pressure to 0.99 MPa.",
        "metadata": {
            "manual_id": "FAKE_MANUAL_999",
            "filename": "Fabricated_Switchgear_Manual.pdf",
            "page_num": 5,
            "manufacturer": "Unknown",
            "asset_type": "switchgear",
        },
        "similarity_score": 0.97,
    }
    res = engine.verify_and_format(query="SF6 trip limit", chunks=[fake_chunk])
    assert res.is_grounded is False
    assert res.citations == []
    assert res.compact_citations == []
    assert res.answer == POLITE_UNGROUNDED_REFUSAL
    assert len(res.rejected_citations) == 1


@pytest.mark.parametrize("bad_page", [0, -3, 34, 999, 17.5, "abc", None])
def test_rejects_invalid_or_nonexistent_page_numbers(
    engine: CitationVerificationEngine, bad_page
):
    bad_chunk = {
        "text": "Some technical text.",
        "metadata": {
            "manual_id": "ABB_DIST_TRAFO_01",
            "filename": ABB_PDF,
            "page_num": bad_page,
            "manufacturer": "ABB",
            "asset_type": "transformer",
        },
        "similarity_score": 0.92,
    }
    res = engine.verify_and_format(query="Transformer maintenance", chunks=[bad_chunk])
    assert res.is_grounded is False
    assert res.citations == []
    assert len(res.rejected_citations) == 1


def test_scrubs_hallucinated_inline_citations_from_generated_answer(
    engine: CitationVerificationEngine,
):
    valid_chunk = {
        "text": "Do not install, commission or operate switchgear with too low SF6 gas pressures.",
        "metadata": {
            "manual_id": "SIEMENS_8DA10_GIS_01",
            "filename": SIEMENS_PDF,
            "page_num": 60,
            "manufacturer": "Siemens",
            "asset_type": "switchgear",
        },
        "similarity_score": 0.89,
    }

    def hallucinating_llm(_query, _cits):
        return (
            f"Check SF6 pressure gauges [Document: {SIEMENS_PDF} | Page: 60]. "
            f"Do not energize below lockout [Document: {SIEMENS_PDF} | Page: 999]. "
            "Replace seal kit [Fake_Manual.pdf, Page 12]."
        )

    res = engine.verify_and_format(
        query="SF6 gas pressure lockout check",
        chunks=[valid_chunk],
        answer_generator=hallucinating_llm,
    )
    assert res.is_grounded is True
    assert f"[Document: {SIEMENS_PDF} | Page: 60]" in res.answer
    assert "Page: 999" not in res.answer
    assert "Fake_Manual.pdf" not in res.answer
    assert len(res.rejected_citations) == 2


def test_fallback_handler_triggers_below_0_70_threshold(
    engine: CitationVerificationEngine,
):
    borderline_low = {
        "text": "Check transformer tank earthing conductor.",
        "metadata": {
            "manual_id": "ABB_DIST_TRAFO_01",
            "filename": ABB_PDF,
            "page_num": 20,
            "manufacturer": "ABB",
            "asset_type": "transformer",
        },
        "similarity_score": 0.6999,
    }
    res_en = engine.verify_and_format(query="Unrelated pizza oven temperature", chunks=[borderline_low])
    assert res_en.is_grounded is False
    assert res_en.citations == []
    assert res_en.answer == POLITE_UNGROUNDED_REFUSAL

    res_ar = engine.verify_and_format(
        query="سؤال غير موجود",
        chunks=[borderline_low],
        language="ar",
    )
    assert res_ar.is_grounded is False
    assert res_ar.answer == POLITE_UNGROUNDED_REFUSAL_AR

    exact_threshold = dict(borderline_low, similarity_score=0.70)
    res_pass = engine.verify_and_format(query="Transformer tank earthing", chunks=[exact_threshold])
    assert res_pass.is_grounded is True
    assert len(res_pass.citations) == 1


def test_qa_prompt_filters_through_provenance_tracker(tracker: ProvenanceTracker):
    fake = Citation(
        document_name="Invented_Manual.pdf",
        manual_id="FAKE-01",
        manufacturer="Unknown",
        asset_type="transformer",
        page_num=50,
        similarity_score=0.95,
        excerpt="Fake excerpt",
        images=[],
    )
    real = Citation(
        document_name=ABB_PDF,
        manual_id="ABB_DIST_TRAFO_01",
        manufacturer="ABB",
        asset_type="transformer",
        page_num=23,
        similarity_score=0.88,
        excerpt="BDV value of oil should be more than 50kV.",
        images=[],
    )
    out = generate_grounded_answer(
        query="BDV oil breakdown limit",
        citations=[fake, real],
        similarity_threshold=0.70,
        provenance_tracker=tracker,
    )
    assert out.is_grounded is True
    assert len(out.citations) == 1
    assert out.citations[0].document_name == ABB_PDF
    assert out.citations[0].page_num == 23


def test_extraction_overhead_stays_under_50ms(engine: CitationVerificationEngine):
    sample_chunks = [
        {
            "text": "Main busbar SF6 gas filling pressure is indicated on the rating plate.",
            "metadata": {
                "manual_id": "SIEMENS_8DA10_GIS_01",
                "filename": SIEMENS_PDF,
                "page_num": 97,
                "manufacturer": "Siemens",
                "asset_type": "switchgear",
            },
            "similarity_score": 0.85,
        },
        {
            "text": "The buchholz relay is fitted between tank and conservator.",
            "metadata": {
                "manual_id": "ABB_DIST_TRAFO_01",
                "filename": ABB_PDF,
                "page_num": 17,
                "manufacturer": "ABB",
                "asset_type": "transformer",
            },
            "similarity_score": 0.82,
        },
    ]

    overheads = []
    for _ in range(30):
        res = engine.verify_and_format(query="SF6 rating plate gas filling", chunks=sample_chunks)
        overheads.append(res.extraction_overhead_ms)

    assert max(overheads) < 50.0


def test_confidence_score_monotonic_and_provenance_gated():
    c_high = compute_confidence_score(
        query="SF6 pressure manometer check",
        excerpt="Check SF6 gas pressure manometer indications carefully.",
        similarity_score=0.90,
        provenance_verified=True,
    )
    c_low = compute_confidence_score(
        query="SF6 pressure manometer check",
        excerpt="General ambient packing note.",
        similarity_score=0.55,
        provenance_verified=True,
    )
    c_unverified = compute_confidence_score(
        query="SF6 pressure manometer check",
        excerpt="Check SF6 gas pressure manometer indications carefully.",
        similarity_score=0.99,
        provenance_verified=False,
    )
    assert c_high > c_low > 0.0
    assert c_unverified == 0.0


def test_benchmark_suite_contains_50_oem_queries():
    suite = load_ground_truth_suite()
    assert len(suite) == 50
    oems = {item.manufacturer for item in suite}
    assert {"ABB", "Siemens", "Schneider Electric"}.issubset(oems)


def _onnx_ready() -> bool:
    try:
        OnnxMiniLMEmbedder()
        return True
    except Exception:
        return False


def test_50_query_citation_benchmark_100_percent_precision_and_sla():
    abb_path = _AI_SERVICE_DIR / "data" / "manuals" / "ABB" / ABB_PDF
    sie_path = _AI_SERVICE_DIR / "data" / "manuals" / "Siemens" / SIEMENS_PDF
    if not (abb_path.exists() and sie_path.exists()):
        pytest.skip("Shipped ABB/Siemens PDF manuals not available on disk.")
    if not _onnx_ready():
        pytest.skip("Offline ONNX MiniLM embedder unavailable.")

    evaluator = CitationPrecisionEvaluator()
    try:
        report = evaluator.evaluate()
    finally:
        evaluator.close()

    assert report.total_queries == 50
    assert report.hallucinated_citations_count == 0
    assert report.citation_precision == 1.0
    assert report.valid_answer_citation_rate == 1.0
    assert report.fallback_guardrail_passed is True
    assert report.p95_extraction_overhead_ms <= 50.0
    assert report.p95_vector_search_ms < 200.0
