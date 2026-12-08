"""
GridGuard AI - Evaluation Package
Student 3: AI Engineer 1 (Tabular ML & Grid Diagnostics)
Student 4: AI Engineer 2 (RAG Assistant & Citation Verification)
"""

from .metrics import (
    calculate_regression_metrics,
    evaluate_model_holdout,
    cross_validate_pipeline,
    format_metrics_comparison_table,
)
from .citation_evaluator import (
    BenchmarkQueryItem,
    CitationPrecisionEvaluator,
    EvaluationReport,
    QueryEvaluationDetail,
    load_ground_truth_suite,
)

__all__ = [
    "calculate_regression_metrics",
    "evaluate_model_holdout",
    "cross_validate_pipeline",
    "format_metrics_comparison_table",
    "BenchmarkQueryItem",
    "CitationPrecisionEvaluator",
    "EvaluationReport",
    "QueryEvaluationDetail",
    "load_ground_truth_suite",
]
