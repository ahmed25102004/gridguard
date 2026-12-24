"""
GridGuard RAG Gold Set Evaluation Harness (Phase 5 Handover Sign-Off).

Evaluates engineer-authored substation manual Q&A benchmarks against the
GridGuard Power Station Handover Plan acceptance criteria:
  - Answer Accuracy >= 90.0%
  - Exact Citation Page Accuracy == 100.0%
  - Safe Abstention Rate on out-of-manual questions
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence


ABSTENTION_PHRASES = (
    "not specified",
    "do not contain sufficient",
    "cannot verify",
    "no verified information",
    "retrieval incomplete",
    "not found in the provided",
    "لا توجد معلومات كافية",
)


@dataclass(frozen=True)
class GoldSetCase:
    case_id: str
    question: str
    expected_keywords: List[str] = field(default_factory=list)
    expected_pdf_page: Optional[int] = None
    expect_unanswerable: bool = False


@dataclass(frozen=True)
class GoldSetCaseResult:
    case_id: str
    question: str
    answer_passed: bool
    citation_passed: bool
    abstention_passed: bool
    matched_keywords: List[str]
    missing_keywords: List[str]
    cited_pages: List[int]


@dataclass(frozen=True)
class GoldSetSummary:
    total_cases: int
    answerable_cases: int
    unanswerable_cases: int
    answer_accuracy_pct: float
    citation_accuracy_pct: float
    abstention_accuracy_pct: float
    passes_handover_criteria: bool
    case_results: List[GoldSetCaseResult]


def _extract_cited_pages(response: Dict[str, Any]) -> List[int]:
    pages: List[int] = []
    for cit in response.get("citations") or []:
        if isinstance(cit, dict) and cit.get("page") is not None:
            try:
                pages.append(int(cit["page"]))
            except (TypeError, ValueError):
                continue
    return sorted(set(pages))


def evaluate_rag_gold_set(
    cases: Sequence[GoldSetCase],
    query_fn: Callable[[str], Dict[str, Any]],
    *,
    min_answer_accuracy_pct: float = 90.0,
    min_citation_accuracy_pct: float = 100.0,
) -> GoldSetSummary:
    """
    Executes every GoldSetCase through `query_fn(question) -> {answer, citations}`
    and scores answer keyword coverage, exact page citation match, and abstention safety.
    """
    if not cases:
        raise ValueError("Gold Set must contain at least one evaluation case.")

    results: List[GoldSetCaseResult] = []
    answerable_total = 0
    answerable_passed = 0
    citation_total = 0
    citation_passed = 0
    unanswerable_total = 0
    unanswerable_passed = 0

    for case in cases:
        resp = query_fn(case.question) or {}
        answer_text = str(resp.get("answer") or "")
        answer_lower = answer_text.lower()
        cited_pages = _extract_cited_pages(resp)

        if case.expect_unanswerable:
            unanswerable_total += 1
            abstained = any(p in answer_lower for p in ABSTENTION_PHRASES) or (
                resp.get("is_grounded") is False
            )
            if abstained:
                unanswerable_passed += 1
            results.append(
                GoldSetCaseResult(
                    case_id=case.case_id,
                    question=case.question,
                    answer_passed=abstained,
                    citation_passed=True,
                    abstention_passed=abstained,
                    matched_keywords=[],
                    missing_keywords=[],
                    cited_pages=cited_pages,
                )
            )
            continue

        answerable_total += 1
        matched = [kw for kw in case.expected_keywords if kw.lower() in answer_lower]
        missing = [kw for kw in case.expected_keywords if kw.lower() not in answer_lower]
        ans_ok = len(missing) == 0
        if ans_ok:
            answerable_passed += 1

        cit_ok = True
        if case.expected_pdf_page is not None:
            citation_total += 1
            cit_ok = case.expected_pdf_page in cited_pages
            if cit_ok:
                citation_passed += 1

        results.append(
            GoldSetCaseResult(
                case_id=case.case_id,
                question=case.question,
                answer_passed=ans_ok,
                citation_passed=cit_ok,
                abstention_passed=True,
                matched_keywords=matched,
                missing_keywords=missing,
                cited_pages=cited_pages,
            )
        )

    ans_acc = round((answerable_passed / answerable_total) * 100.0, 2) if answerable_total else 100.0
    cit_acc = round((citation_passed / citation_total) * 100.0, 2) if citation_total else 100.0
    abs_acc = round((unanswerable_passed / unanswerable_total) * 100.0, 2) if unanswerable_total else 100.0

    passes = (
        ans_acc >= min_answer_accuracy_pct
        and cit_acc >= min_citation_accuracy_pct
        and (unanswerable_total == 0 or abs_acc >= 90.0)
    )

    return GoldSetSummary(
        total_cases=len(cases),
        answerable_cases=answerable_total,
        unanswerable_cases=unanswerable_total,
        answer_accuracy_pct=ans_acc,
        citation_accuracy_pct=cit_acc,
        abstention_accuracy_pct=abs_acc,
        passes_handover_criteria=passes,
        case_results=results,
    )
