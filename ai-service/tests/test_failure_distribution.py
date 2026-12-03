"""
Unit Tests for FailureDistributionEngine (Task 2/5 - Sprint 3)
GridGuard AI - AI Service (Tabular ML & Grid Diagnostics)
Student 3: AI Engineer 1 (Tabular ML & Grid Diagnostics)
"""

import sys
import os
from pathlib import Path
import pytest
import pandas as pd
import numpy as np

# Ensure ai-service root is in sys.path
ai_service_dir = Path(__file__).resolve().parent.parent
if str(ai_service_dir) not in sys.path:
    sys.path.insert(0, str(ai_service_dir))

from src.models.outage_stats import (
    FailureDistributionEngine,
    DistributionItem,
    GroupDistribution,
    FailureRateResult,
    DatasetDistributionSummary,
    UNKNOWN_CATEGORY,
    DEFAULT_BENCHMARK_PATH,
)


@pytest.fixture
def synthetic_outage_df() -> pd.DataFrame:
    """
    Creates a controlled synthetic outage dataset with known distributions:
    - 100 total failure records
    - Asset Types: 40 Transformer, 30 Switch, 20 Cable, 10 Meter
    - Manufacturers: 50 ABB, 30 Siemens, 20 Schneider
    - Severity (Failure_Risk): 50 High, 30 Medium, 20 Low
    - Outage Causes: 40 Equipment Failure, 30 Weather, 20 Tree Contact, 10 Human Error
    """
    np.random.seed(42)
    asset_types = ["Transformer"] * 40 + ["Switch"] * 30 + ["Cable"] * 20 + ["Meter"] * 10
    manufacturers = ["ABB"] * 50 + ["Siemens"] * 30 + ["Schneider"] * 20
    severities = ["High"] * 50 + ["Medium"] * 30 + ["Low"] * 20
    causes = ["Equipment Failure"] * 40 + ["Weather"] * 30 + ["Tree Contact"] * 20 + ["Human Error"] * 10

    data = {
        "Outage_ID": [f"OUT_{i:04d}" for i in range(100)],
        "Asset_ID": [f"AST_{i:04d}" for i in range(100)],
        "Asset_Type": asset_types,
        "Manufacturer": manufacturers,
        "Failure_Risk": severities,
        "Outage_Cause": causes,
    }
    return pd.DataFrame(data)


# -----------------------------------------------------------------------------
# 1. Dimension Distribution Tests (Asset_Type, Manufacturer, Severity, Cause)
# -----------------------------------------------------------------------------

def test_failure_record_counts_and_percentages_by_asset_type(synthetic_outage_df):
    """Verify failure counts and percentage calculation by Asset_Type."""
    engine = FailureDistributionEngine(synthetic_outage_df)
    dist = engine.get_dimension_distribution("asset_type")

    assert len(dist) == 4
    assert dist["Transformer"].count == 40
    assert pytest.approx(dist["Transformer"].percentage, rel=1e-4) == 40.0
    assert dist["Switch"].count == 30
    assert pytest.approx(dist["Switch"].percentage, rel=1e-4) == 30.0
    assert dist["Cable"].count == 20
    assert pytest.approx(dist["Cable"].percentage, rel=1e-4) == 20.0
    assert dist["Meter"].count == 10
    assert pytest.approx(dist["Meter"].percentage, rel=1e-4) == 10.0

    # Total percentage must equal 100.0%
    total_pct = sum(item.percentage for item in dist.values())
    assert pytest.approx(total_pct, abs=1e-2) == 100.0


def test_distribution_by_manufacturer(synthetic_outage_df):
    """Verify distribution calculation by Manufacturer."""
    engine = FailureDistributionEngine(synthetic_outage_df)
    dist = engine.get_dimension_distribution("manufacturer")

    assert dist["ABB"].count == 50
    assert pytest.approx(dist["ABB"].percentage, rel=1e-4) == 50.0
    assert dist["Siemens"].count == 30
    assert pytest.approx(dist["Siemens"].percentage, rel=1e-4) == 30.0
    assert dist["Schneider"].count == 20
    assert pytest.approx(dist["Schneider"].percentage, rel=1e-4) == 20.0

    total_pct = sum(item.percentage for item in dist.values())
    assert pytest.approx(total_pct, abs=1e-2) == 100.0


def test_failure_severity_distribution(synthetic_outage_df):
    """Verify distribution calculation by Failure Severity (Failure_Risk)."""
    engine = FailureDistributionEngine(synthetic_outage_df)
    dist = engine.get_dimension_distribution("severity")

    assert dist["High"].count == 50
    assert pytest.approx(dist["High"].percentage, rel=1e-4) == 50.0
    assert dist["Medium"].count == 30
    assert pytest.approx(dist["Medium"].percentage, rel=1e-4) == 30.0
    assert dist["Low"].count == 20
    assert pytest.approx(dist["Low"].percentage, rel=1e-4) == 20.0

    total_pct = sum(item.percentage for item in dist.values())
    assert pytest.approx(total_pct, abs=1e-2) == 100.0


def test_distribution_by_outage_cause(synthetic_outage_df):
    """Verify distribution calculation by Outage_Cause."""
    engine = FailureDistributionEngine(synthetic_outage_df)
    dist = engine.get_dimension_distribution("outage_cause")

    assert dist["Equipment Failure"].count == 40
    assert pytest.approx(dist["Equipment Failure"].percentage, rel=1e-4) == 40.0
    assert dist["Weather"].count == 30
    assert pytest.approx(dist["Weather"].percentage, rel=1e-4) == 30.0
    assert dist["Tree Contact"].count == 20
    assert pytest.approx(dist["Tree Contact"].percentage, rel=1e-4) == 20.0
    assert dist["Human Error"].count == 10
    assert pytest.approx(dist["Human Error"].percentage, rel=1e-4) == 10.0

    total_pct = sum(item.percentage for item in dist.values())
    assert pytest.approx(total_pct, abs=1e-2) == 100.0


# -----------------------------------------------------------------------------
# 2. Multi-Dimensional Grouped Distributions & Cross-Tabulations
# -----------------------------------------------------------------------------

def test_grouped_distribution_by_asset_type_cross_metrics(synthetic_outage_df):
    """Verify that grouped distribution by Asset_Type breaks down across all sub-dimensions."""
    engine = FailureDistributionEngine(synthetic_outage_df)
    grouped = engine.get_grouped_distribution("asset_type")

    assert "Transformer" in grouped
    tf_group = grouped["Transformer"]

    assert tf_group.group_dimension == "asset_type"
    assert tf_group.group_name == "Transformer"
    assert tf_group.count == 40
    assert pytest.approx(tf_group.percentage_of_total, rel=1e-4) == 40.0

    # Cross-breakdowns within Transformers
    assert len(tf_group.by_severity) > 0
    tf_sev_pct_sum = sum(item.percentage for item in tf_group.by_severity.values())
    assert pytest.approx(tf_sev_pct_sum, abs=1e-2) == 100.0

    tf_mfr_pct_sum = sum(item.percentage for item in tf_group.by_manufacturer.values())
    assert pytest.approx(tf_mfr_pct_sum, abs=1e-2) == 100.0

    tf_cause_pct_sum = sum(item.percentage for item in tf_group.by_outage_cause.values())
    assert pytest.approx(tf_cause_pct_sum, abs=1e-2) == 100.0


def test_cross_tabulate_counts_and_normalization(synthetic_outage_df):
    """Verify 2D cross-tabulation table generation with and without normalization."""
    engine = FailureDistributionEngine(synthetic_outage_df)

    # 1. Raw counts
    ct_counts = engine.cross_tabulate("asset_type", "severity", normalize=None)
    assert ct_counts.values.sum() == 100

    # 2. Row percentages (each row sums to 100%)
    ct_row_pct = engine.cross_tabulate("asset_type", "severity", normalize="index")
    for row_sum in ct_row_pct.sum(axis=1):
        assert pytest.approx(row_sum, abs=1e-2) == 100.0

    # 3. Total percentage (entire table sums to 100%)
    ct_all_pct = engine.cross_tabulate("asset_type", "severity", normalize="all")
    assert pytest.approx(ct_all_pct.values.sum(), abs=1e-2) == 100.0


# -----------------------------------------------------------------------------
# 3. Missing and Unknown Categories Handling
# -----------------------------------------------------------------------------

def test_missing_and_unknown_categories_handling():
    """Verify that null, NaN, and empty strings are mapped to 'Unknown' and tracked."""
    df_missing = pd.DataFrame({
        "Outage_ID": ["O1", "O2", "O3", "O4"],
        "Asset_ID": ["A1", "A2", "A3", "A4"],
        "Asset_Type": ["Transformer", None, "Switch", "  "],
        "Manufacturer": [np.nan, "Siemens", "ABB", "Schneider"],
        "Failure_Risk": ["High", "Low", None, "High"],
        "Outage_Cause": ["Weather", "Overload", "", np.nan],
    })

    engine = FailureDistributionEngine(df_missing)
    summary = engine.get_summary()

    # Verify missing count is tracked
    assert summary.missing_handled_count == 6  # 2 in Asset_Type, 1 in Manufacturer, 1 in Risk, 2 in Cause

    # Verify 'Unknown' category exists in output
    asset_dist = engine.get_dimension_distribution("asset_type")
    assert UNKNOWN_CATEGORY in asset_dist
    assert asset_dist[UNKNOWN_CATEGORY].count == 2
    assert asset_dist[UNKNOWN_CATEGORY].percentage == 50.0

    mfr_dist = engine.get_dimension_distribution("manufacturer")
    assert UNKNOWN_CATEGORY in mfr_dist
    assert mfr_dist[UNKNOWN_CATEGORY].count == 1


# -----------------------------------------------------------------------------
# 4. Duplicate Records Handling
# -----------------------------------------------------------------------------

def test_duplicate_records_deduplication():
    """Verify that duplicate outage records are safely dropped and reported."""
    df_with_dups = pd.DataFrame({
        "Outage_ID": ["O1", "O2", "O1", "O3", "O2"],  # O1 and O2 are duplicated
        "Asset_ID": ["A1", "A2", "A1", "A3", "A2"],
        "Asset_Type": ["Transformer", "Switch", "Transformer", "Cable", "Switch"],
        "Manufacturer": ["ABB", "Siemens", "ABB", "Schneider", "Siemens"],
        "Failure_Risk": ["High", "Low", "High", "Medium", "Low"],
        "Outage_Cause": ["Weather", "Storm", "Weather", "Overload", "Storm"],
    })

    # With deduplicate=True (default)
    engine = FailureDistributionEngine(df_with_dups, deduplicate=True)
    assert engine.duplicates_dropped == 2
    assert engine.total_records == 3

    # With deduplicate=False
    engine_no_dedup = FailureDistributionEngine(df_with_dups, deduplicate=False)
    assert engine_no_dedup.duplicates_dropped == 0
    assert engine_no_dedup.total_records == 5


# -----------------------------------------------------------------------------
# 5. Empty Dataset Handling (Zero Division Safety)
# -----------------------------------------------------------------------------

def test_empty_dataset_handling_safe_zero_division():
    """Verify empty DataFrame does not raise ZeroDivisionError or crash."""
    empty_df = pd.DataFrame(columns=[
        "Outage_ID", "Asset_ID", "Asset_Type", "Manufacturer", "Failure_Risk", "Outage_Cause"
    ])

    engine = FailureDistributionEngine(empty_df)
    assert engine.total_records == 0

    dist = engine.get_dimension_distribution("asset_type")
    assert dist == {}

    grouped = engine.get_grouped_distribution("asset_type")
    assert grouped == {}

    ct = engine.cross_tabulate("asset_type", "severity")
    assert ct.empty

    summary = engine.get_summary()
    assert summary.total_records == 0
    assert summary.by_asset_type == {}


# -----------------------------------------------------------------------------
# 6. Failure Rate Calculations (With vs Without Valid Denominator)
# -----------------------------------------------------------------------------

def test_failure_rate_calculation_with_valid_denominator(synthetic_outage_df):
    """
    Verify actual failure rate calculation (λ = Failures / Denominator)
    when caller provides explicit population or exposure hours.
    """
    engine = FailureDistributionEngine(synthetic_outage_df)

    # Example: 100 total failures across 2,000 installed assets
    res_overall = engine.calculate_failure_rate(denominator=2000, denominator_unit="installed_assets")
    assert res_overall.failure_count == 100
    assert res_overall.denominator == 2000.0
    assert pytest.approx(res_overall.failure_rate, rel=1e-4) == 0.05
    assert "0.050000 failures per installed_assets" in res_overall.rate_description

    # Example: Transformers only (40 failures) across 500 installed transformers
    res_tf = engine.calculate_failure_rate(
        group_filter={"Asset_Type": "Transformer"},
        denominator=500,
        denominator_unit="transformers",
    )
    assert res_tf.failure_count == 40
    assert res_tf.denominator == 500.0
    assert pytest.approx(res_tf.failure_rate, rel=1e-4) == 0.08

    # Batch calculation
    batch_denoms = {
        "Transformer": 500,
        "Switch": 600,
        "Cable": 400,
        "Meter": 500,
    }
    batch_res = engine.calculate_batch_failure_rates("asset_type", batch_denoms, denominator_unit="assets")
    assert len(batch_res) == 4
    assert pytest.approx(batch_res["Transformer"].failure_rate, rel=1e-4) == 40 / 500
    assert pytest.approx(batch_res["Switch"].failure_rate, rel=1e-4) == 30 / 600


def test_failure_rate_calculation_fails_without_valid_denominator(synthetic_outage_df):
    """
    Verify that calculate_failure_rate rejects invalid, zero, or negative denominators
    and provides explicit IEEE Std 493 documentation on why incident counts != failure rates.
    """
    engine = FailureDistributionEngine(synthetic_outage_df)

    # Denominator is None
    with pytest.raises(ValueError) as excinfo:
        engine.calculate_failure_rate(denominator=None)
    assert "Cannot compute equipment failure rate without a valid positive denominator" in str(excinfo.value)
    assert "IEEE Std 493" in str(excinfo.value)

    # Denominator is 0
    with pytest.raises(ValueError):
        engine.calculate_failure_rate(denominator=0)

    # Denominator is negative
    with pytest.raises(ValueError):
        engine.calculate_failure_rate(denominator=-100)


def test_exposure_denominator_inspection(synthetic_outage_df):
    """Verify check_exposure_denominator_availability identifies pure incident datasets."""
    engine = FailureDistributionEngine(synthetic_outage_df)
    has_denom, explanation = engine.check_exposure_denominator_availability()

    assert has_denom is False
    assert "No operational exposure hours or installed asset population denominator exists" in explanation
    assert "IEEE Std 493" in explanation


# -----------------------------------------------------------------------------
# 7. Immutability & Caching Performance
# -----------------------------------------------------------------------------

def test_original_dataframe_immutability(synthetic_outage_df):
    """Verify engine never mutates the input DataFrame."""
    df_copy = synthetic_outage_df.copy()
    engine = FailureDistributionEngine(synthetic_outage_df)

    # Trigger transformations
    engine.get_summary()
    engine.cross_tabulate("asset_type", "severity", normalize="index")

    pd.testing.assert_frame_equal(synthetic_outage_df, df_copy)


def test_in_memory_caching_and_precomputation(synthetic_outage_df):
    """Verify precompute_all caches all 1D, grouped, and summary calculations."""
    engine = FailureDistributionEngine(synthetic_outage_df)

    assert len(engine._cache_1d) == 0
    assert len(engine._cache_grouped) == 0
    assert engine._cached_summary is None

    engine.precompute_all()

    assert len(engine._cache_1d) >= 4
    assert len(engine._cache_grouped) >= 4
    assert engine._cached_summary is not None

    # Cached retrieval should return identical instances
    dist1 = engine.get_dimension_distribution("asset_type")
    dist2 = engine.get_dimension_distribution("asset_type")
    assert dist1 is dist2


# -----------------------------------------------------------------------------
# 8. Real Benchmark Dataset Verification (50,000 Records)
# -----------------------------------------------------------------------------

def test_benchmark_dataset_execution_if_present():
    """
    Executes FailureDistributionEngine against the 50,000 record benchmark dataset
    if it exists in the workspace.
    """
    if not DEFAULT_BENCHMARK_PATH.exists():
        pytest.skip(f"Benchmark file not present at {DEFAULT_BENCHMARK_PATH}")

    engine = FailureDistributionEngine.from_benchmark()
    summary = engine.get_summary()

    # Exact assertions on the 50,000 records
    assert summary.total_records == 50000
    assert summary.unique_outages == 50000
    assert summary.unique_assets == 50000
    assert summary.duplicates_dropped == 0
    assert summary.has_valid_exposure_denominator is False

    # 1. Asset Type counts & percentages
    by_asset = summary.by_asset_type
    assert set(by_asset.keys()) == {"Cable", "Switch", "Transformer", "Pole", "Meter"}
    assert by_asset["Cable"].count == 10169
    assert pytest.approx(by_asset["Cable"].percentage, abs=1e-2) == 20.34
    assert by_asset["Switch"].count == 10055
    assert pytest.approx(by_asset["Switch"].percentage, abs=1e-2) == 20.11
    assert by_asset["Transformer"].count == 10020
    assert pytest.approx(by_asset["Transformer"].percentage, abs=1e-2) == 20.04
    assert by_asset["Pole"].count == 9900
    assert pytest.approx(by_asset["Pole"].percentage, abs=1e-2) == 19.80
    assert by_asset["Meter"].count == 9856
    assert pytest.approx(by_asset["Meter"].percentage, abs=1e-2) == 19.71

    # 2. Manufacturer counts & percentages
    by_mfr = summary.by_manufacturer
    assert set(by_mfr.keys()) == {"Schneider", "Hitachi", "GE", "ABB", "Siemens"}
    assert by_mfr["Schneider"].count == 10113
    assert by_mfr["Hitachi"].count == 10036
    assert by_mfr["GE"].count == 10028
    assert by_mfr["ABB"].count == 10005
    assert by_mfr["Siemens"].count == 9818

    # 3. Severity (Failure_Risk) counts & percentages
    by_sev = summary.by_severity
    assert set(by_sev.keys()) == {"High", "Low", "Medium"}
    assert by_sev["High"].count == 21748
    assert pytest.approx(by_sev["High"].percentage, abs=1e-2) == 43.50
    assert by_sev["Low"].count == 14187
    assert pytest.approx(by_sev["Low"].percentage, abs=1e-2) == 28.37
    assert by_sev["Medium"].count == 14065
    assert pytest.approx(by_sev["Medium"].percentage, abs=1e-2) == 28.13

    # 4. Outage Cause counts & percentages
    by_cause = summary.by_outage_cause
    assert set(by_cause.keys()) == {
        "Tree Contact", "Overload", "Storm", "Equipment Failure", "Human Error", "Maintenance"
    }
    assert by_cause["Tree Contact"].count == 8414
    assert by_cause["Overload"].count == 8403
    assert by_cause["Storm"].count == 8401
    assert by_cause["Equipment Failure"].count == 8335
    assert by_cause["Human Error"].count == 8252
    assert by_cause["Maintenance"].count == 8195

    # 5. Precompute and verify serialization to dict
    engine.precompute_all()
    grouped_assets = engine.get_grouped_distribution("asset_type")
    assert "Transformer" in grouped_assets
    tf_dict = grouped_assets["Transformer"].to_dict()
    assert tf_dict["count"] == 10020
    assert "by_severity" in tf_dict
    assert "by_manufacturer" in tf_dict
    assert "by_outage_cause" in tf_dict
