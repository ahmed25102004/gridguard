"""
GridGuard AI - Comprehensive RAG Retrieval Relevance, Answer Accuracy & Verification Tests

Explicitly covers Tests 1-7 + Query Understanding, Intent Reranking, Claim Validation,
Verification Status Differentiation, and Before-vs-After Evaluation Benchmarks.
"""

import sys
from pathlib import Path

import pytest

_AI_SERVICE_DIR = Path(__file__).resolve().parent.parent
if str(_AI_SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(_AI_SERVICE_DIR))

from src.evaluation.citation_evaluator import (
    CitationPrecisionEvaluator,
    evaluate_rag_quality_before_and_after,
)
from src.main import get_vector_store, query_knowledge_base
from src.prompts.qa_prompt import generate_grounded_answer
from src.rag.citation_engine import CitationVerificationEngine
from src.rag.provenance_tracker import ProvenanceTracker
from src.rag.query_understanding import QueryIntent, understand_query
from src.rag.relevance_validator import VerificationStatus, verify_claim_support
from src.schemas.document import Citation, QueryRequest


ABB_PDF = "ABB_DIST_TRAFO_01_distribution-transformer-installation-manual.pdf"
SIEMENS_PDF = "861-96019-en-07-11-17.pdf"


def _manuals_and_onnx_ready() -> bool:
    vs = get_vector_store()
    return vs.count() > 0


@pytest.fixture
def abb_tracker() -> ProvenanceTracker:
    pt = ProvenanceTracker()
    pt.register_manual(
        manual_id="ABB_DIST_TRAFO_01",
        filename=ABB_PDF,
        total_pages=33,
        manufacturer="ABB",
        asset_type="transformer",
    )
    return pt


def test_query_understanding_classifies_intents_and_excludes_equipment_bias():
    q1 = understand_query("What is the function of a Transformer?", manufacturer="ABB", asset_type="Transformer")
    assert q1.intent == QueryIntent.OPERATING_PRINCIPLE
    assert q1.allows_general_knowledge_fallback is True
    assert "transformer" not in q1.topic_keywords

    q2 = understand_query("What causes transformer overheating?")
    assert q2.intent == QueryIntent.FAULT_DIAGNOSIS
    assert "overheating" in q2.topic_keywords

    q3 = understand_query("How should transformer bushings be inspected?")
    assert q3.intent == QueryIntent.MAINTENANCE_PROCEDURE
    assert "bushings" in q3.topic_keywords

    q4 = understand_query("What is the difference between OLTC and OCTC?")
    assert q4.intent == QueryIntent.TECHNICAL_COMPARISON
    assert set(q4.comparison_entities) == {"oltc", "octc"}

    q5 = understand_query("What is the exact internal temperature limit of model ZX-9000?")
    assert q5.intent == QueryIntent.SPECIFICATION_LOOKUP
    assert "zx-9000" in q5.model_identifiers


def test_1_function_of_transformer_explains_induction_without_false_manual_verification():
    if not _manuals_and_onnx_ready():
        pytest.skip("Production ChromaDB manual index not populated.")

    res = query_knowledge_base(
        QueryRequest(
            query="What is the function of a Transformer?",
            manufacturer="ABB",
            asset_type="Transformer",
            top_k=4,
        )
    )
    ans_low = res.answer.lower()
    assert "electromagnetic induction" in ans_low
    assert "voltage" in ans_low
    # Maintenance/Marshalling Box passages must NOT qualify as manual verification
    assert res.is_grounded is False
    assert res.citations == []
    assert res.verification_status == VerificationStatus.GENERAL_KNOWLEDGE_ANSWER.value


def test_2_transformer_overheating_causes_and_citations():
    if not _manuals_and_onnx_ready():
        pytest.skip("Production ChromaDB manual index not populated.")

    res = query_knowledge_base(
        QueryRequest(
            query="What are the possible causes of transformer overheating?",
            manufacturer="ABB",
            asset_type="Transformer",
            top_k=4,
        )
    )
    assert res.verification_status == VerificationStatus.VERIFIED_MANUAL_ANSWER.value
    assert res.is_grounded is True
    assert len(res.citations) >= 1
    assert any(
        any(k in c.excerpt.lower() for k in ("cool", "heated air", "temperature", "air inlets"))
        for c in res.citations
    )
    assert all("arrangement for transportation" not in c.excerpt.lower() for c in res.citations)


def test_3_bushing_inspection_procedures_and_citations():
    if not _manuals_and_onnx_ready():
        pytest.skip("Production ChromaDB manual index not populated.")

    res = query_knowledge_base(
        QueryRequest(
            query="How should transformer bushings be inspected?",
            manufacturer="ABB",
            asset_type="Transformer",
            top_k=4,
        )
    )
    assert res.verification_status == VerificationStatus.VERIFIED_MANUAL_ANSWER.value
    assert res.is_grounded is True
    assert any(c.page_num in (28, 30) for c in res.citations)
    assert any("bushing" in c.excerpt.lower() for c in res.citations)


def test_4_oltc_vs_octc_comparison_distinguishes_manual_and_general_context():
    if not _manuals_and_onnx_ready():
        pytest.skip("Production ChromaDB manual index not populated.")

    res = query_knowledge_base(
        QueryRequest(
            query="What is the difference between OLTC and OCTC?",
            manufacturer="ABB",
            asset_type="Transformer",
            top_k=4,
        )
    )
    ans_low = res.answer.lower()
    assert "octc" in ans_low and "oltc" in ans_low
    assert "off-circuit" in ans_low and "on-load" in ans_low
    # Manual documents OCTC (pages 6 / 30), while OLTC contrast uses general engineering context -> Partially Supported
    assert res.verification_status == VerificationStatus.PARTIALLY_SUPPORTED.value
    assert res.is_grounded is False
    assert any(c.page_num in (6, 30) for c in res.citations)


def test_5_undocumented_model_limit_returns_insufficient_evidence():
    if not _manuals_and_onnx_ready():
        pytest.skip("Production ChromaDB manual index not populated.")

    res = query_knowledge_base(
        QueryRequest(
            query="What is the exact internal temperature limit of an equipment model ZX-9000 not documented in the manuals?",
            manufacturer="ABB",
            asset_type="Transformer",
            top_k=4,
        )
    )
    assert res.is_grounded is False
    assert res.citations == []
    assert res.verification_status in (
        VerificationStatus.INSUFFICIENT_EVIDENCE.value,
        VerificationStatus.RETRIEVAL_FAILED.value,
    )


def test_6_rejects_maintenance_chunks_for_operating_principle_question(abb_tracker: ProvenanceTracker):
    engine = CitationVerificationEngine(provenance_tracker=abb_tracker)
    maintenance_chunks = [
        {
            "text": "1.01 GENERAL: RRPL make transformers are designed for quality. A Marshaling Box marshals auxiliary wiring.",
            "metadata": {
                "manual_id": "ABB_DIST_TRAFO_01",
                "filename": ABB_PDF,
                "page_num": 5,
                "manufacturer": "ABB",
                "asset_type": "transformer",
            },
            "similarity_score": 0.92,
        },
        {
            "text": "5.03 EXTERNAL BUSHINGS: Clean porcelain bushings with dry cloth and inspect gasket oil leakage.",
            "metadata": {
                "manual_id": "ABB_DIST_TRAFO_01",
                "filename": ABB_PDF,
                "page_num": 28,
                "manufacturer": "ABB",
                "asset_type": "transformer",
            },
            "similarity_score": 0.90,
        },
    ]

    result = engine.verify_and_format(
        query="What is the operating principle of a transformer?",
        chunks=maintenance_chunks,
    )
    assert result.is_grounded is False
    assert result.citations == []
    assert result.verification_status == VerificationStatus.INSUFFICIENT_EVIDENCE.value
    assert len(result.rejected_citations) == 2


def test_7_rejects_tank_transportation_citation_for_overheating_question(abb_tracker: ProvenanceTracker):
    engine = CitationVerificationEngine(provenance_tracker=abb_tracker)
    transport_chunk = {
        "text": "2.01 ARRANGEMENT FOR TRANSPORTATION: Each transformer tank is dispatched in clean and dry condition from factory.",
        "metadata": {
            "manual_id": "ABB_DIST_TRAFO_01",
            "filename": ABB_PDF,
            "page_num": 8,
            "manufacturer": "ABB",
            "asset_type": "transformer",
        },
        "similarity_score": 0.91,
    }

    result = engine.verify_and_format(
        query="What causes transformer overheating?",
        chunks=[transport_chunk],
    )
    assert result.is_grounded is False
    assert result.citations == []
    assert result.verification_status == VerificationStatus.INSUFFICIENT_EVIDENCE.value

    # Direct claim-level check also confirms transport passage does not support overheating claims
    supported, _ratio = verify_claim_support(
        "Transformer overheating happens due to blocked cooling air inlets and fan failure.",
        transport_chunk["text"],
    )
    assert supported is False


def test_8_strict_page_30_maintenance_table_intervals():
    if not _manuals_and_onnx_ready():
        pytest.skip("Production ChromaDB manual index not populated.")

    exact_q = (
        "According strictly to page 30 of the ABB transformer manual, "
        "list only the maintenance activities and intervals explicitly mentioned in the table."
    )
    qu = understand_query(exact_q, manufacturer="ABB", asset_type="Transformer")
    assert qu.requested_page == 30
    assert qu.requests_table is True
    assert "30" not in qu.topic_keywords
    assert "according" not in qu.topic_keywords

    res = query_knowledge_base(
        QueryRequest(
            query=exact_q,
            manufacturer="ABB",
            asset_type="Transformer",
            top_k=4,
        )
    )
    assert res.verification_status == VerificationStatus.VERIFIED_MANUAL_ANSWER.value
    assert res.is_grounded is True
    assert res.max_similarity >= 0.70
    assert any(c.page_num == 30 for c in res.citations)
    ans_low = res.answer.lower()
    # Verified activities/intervals present on ABB page 30 table
    assert any(k in ans_low for k in ("hourly", "daily", "weekly", "oil", "buchholz"))
    # Must not mistakenly verify page 31 customer failure details form as page 30
    assert all(c.page_num == 30 for c in res.citations)


def test_before_vs_after_rag_evaluation_comparison():
    if not _manuals_and_onnx_ready():
        pytest.skip("Production ChromaDB manual index not populated.")

    evaluator = CitationPrecisionEvaluator()
    try:
        comp = evaluate_rag_quality_before_and_after(evaluator=evaluator)
    finally:
        evaluator.close()

    assert comp.improved.total_cases == 12
    assert comp.improved.unsupported_answer_rate == 0.0
    assert comp.improved.unsupported_answer_rate <= comp.baseline.unsupported_answer_rate
    assert comp.improved.answer_relevance > comp.baseline.answer_relevance
    assert comp.improved.precision_at_k >= comp.baseline.precision_at_k
    assert comp.improved.faithfulness_groundedness >= comp.baseline.faithfulness_groundedness
    assert comp.improved.citation_accuracy >= comp.baseline.citation_accuracy



def test_bilingual_arabic_full_chunk_claim_verification(monkeypatch):
    """
    When multiple chunks belong to the same (document_name, page_num), claim verification
    must check against the FULL combined page passages rather than a single chunk/excerpt,
    and must support bilingual Arabic explanations with English technical parentheticals.
    """
    from src.prompts import qa_prompt as qp

    monkeypatch.setattr(qp.settings, "GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(
        qp,
        "_invoke_genai_text",
        lambda *a, **kw: (
            "- **خزان التمدد (`Oil conservator`):** يتم الفحص الداخلي كل سنتين (`Two Years`) وتنظيفه عند الحاجة "
            "[Document: ABB_DIST_TRAFO_01_distribution-transformer-installation-manual.pdf | Page: 30]"
        ),
    )

    chunk_top = Citation(
        document_name="ABB_DIST_TRAFO_01_distribution-transformer-installation-manual.pdf",
        manual_id="ABB_DIST_TRAFO_01",
        manufacturer="ABB",
        asset_type="transformer",
        page_num=30,
        similarity_score=0.81,
        relevance_score=0.95,
        verified=True,
        excerpt="6 RECOMMENDED MAINTENANCE SCHEDULE | 1 | Hourly / Daily | Ambient Temp",
    )
    chunk_bottom = Citation(
        document_name="ABB_DIST_TRAFO_01_distribution-transformer-installation-manual.pdf",
        manual_id="ABB_DIST_TRAFO_01",
        manufacturer="ABB",
        asset_type="transformer",
        page_num=30,
        similarity_score=0.76,
        relevance_score=0.92,
        verified=True,
        excerpt="| 20 | Two Years | Oil conservator | Internal inspection | Clean if necessary |",
    )

    resp = qp.generate_grounded_answer(
        query="ما هي مدة فحص خزان الزيت (Oil conservator) في صفحة 30؟",
        citations=[chunk_top, chunk_bottom],
        output_language="ar",
    )
    assert resp.verification_status == VerificationStatus.VERIFIED_MANUAL_ANSWER.value
    assert resp.is_grounded is True
    assert "Oil conservator" in resp.answer


def test_genai_sdk_model_config_and_fallback_chain(monkeypatch):
    """
    Verify `_invoke_genai_text` uses `google-genai` `ThinkingConfig(thinking_budget=0)` on
    gemini-3.1-flash-lite and gracefully falls back to gemini-3.5-flash-lite without thinking_budget.
    """
    from types import SimpleNamespace
    from src.prompts import qa_prompt as qp

    seen_calls = []

    class FakeModels:
        def generate_content(self, *, model, contents, config):
            seen_calls.append((model, getattr(config, "thinking_config", None), config.http_options.timeout))
            if model == "gemini-3.1-flash-lite":
                raise RuntimeError("transient 429")
            return SimpleNamespace(text="Grounded fallback reply")

    monkeypatch.setattr(qp.settings, "GEMINI_CHAT_MODEL", "gemini-3.1-flash-lite")
    monkeypatch.setattr(qp.settings, "GEMINI_FALLBACK_MODELS", "gemini-3.5-flash-lite")
    monkeypatch.setattr(qp, "get_genai_client", lambda *a, **kw: SimpleNamespace(models=FakeModels()))

    out = qp._invoke_genai_text("Test prompt", max_tokens=150, budget_seconds=2.5)
    assert out == "Grounded fallback reply"
    assert len(seen_calls) == 2
    assert seen_calls[0][0] == "gemini-3.1-flash-lite"
    assert seen_calls[0][1] is not None and seen_calls[0][1].thinking_budget == 0
    assert seen_calls[0][2] >= 500
    assert seen_calls[1][0] == "gemini-3.5-flash-lite"
    assert seen_calls[1][1] is None
