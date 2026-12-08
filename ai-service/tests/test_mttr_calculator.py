"""
Unit Tests for MTTR Calculator & Descriptive Statistics Engine
Student 3: AI Engineer 1 (Tabular ML & Grid Diagnostics)
Lane 2: AI Service (Tabular ML)
"""

import sys
from pathlib import Path
import pytest
import pandas as pd
import numpy as np

# Ensure ai-service root is in sys.path
AI_SERVICE_DIR = Path(__file__).resolve().parent.parent
if str(AI_SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(AI_SERVICE_DIR))

from src.models.mttr_calculator import (
    MTTRCalculator,
    DescriptiveStats,
    AGE_LESS_THAN_5,
    AGE_5_TO_15,
    AGE_MORE_THAN_15,
    AGE_UNKNOWN,
)


@pytest.fixture
def synthetic_sample_df() -> pd.DataFrame:
    """
    Deterministic synthetic dataset with known values for exact mathematical checks.
    Values: [10, 20, 30, 40, 50, 60, 70, 80, 90, 100]
    """
    return pd.DataFrame({
        "Asset_ID": [f"AST-{i:03d}" for i in range(1, 11)],
        "Asset_Type": ["Transformer", "Transformer", "Switch", "Switch", "Cable", 
                       "Cable", "Meter", "Meter", "Pole", "Pole"],
        "Manufacturer": ["ABB", "Siemens", "ABB", "Siemens", "GE", 
                         "GE", "Schneider", "Hitachi", "Schneider", "ABB"],
        "Installation_Year": [2024, 2022, 2018, 2015, 2011, 2010, 2005, 2000, 1995, 2025],
        "Outage_Duration_Minutes": [10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0, 90.0, 100.0],
        "Outage_Cause": ["Weather", "Weather", "Overload", "Overload", "Equipment Failure",
                         "Equipment Failure", "Tree Contact", "Tree Contact", "Human Error", "Storm"],
    })


# -----------------------------------------------------------------------------
# 1. Core Mathematical Statistics Checks
# -----------------------------------------------------------------------------
def test_mean_median_std_calculations(synthetic_sample_df):
    """Verify mean, median, std, min, and max match analytical expectations."""
    calc = MTTRCalculator(synthetic_sample_df, reference_year=2026)
    stats = calc.calculate_overall()

    durations = [10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0, 90.0, 100.0]
    expected_mean = float(np.mean(durations))
    expected_median = float(np.median(durations))
    expected_std = float(np.std(durations, ddof=1))
    expected_min = 10.0
    expected_max = 100.0

    assert stats.n == 10
    assert stats.mean == pytest.approx(expected_mean, rel=1e-4)
    assert stats.median == pytest.approx(expected_median, rel=1e-4)
    assert stats.std == pytest.approx(expected_std, rel=1e-4)
    assert stats.min == pytest.approx(expected_min, rel=1e-4)
    assert stats.max == pytest.approx(expected_max, rel=1e-4)
    assert stats.excluded_invalid_count == 0


def test_percentile_calculations(synthetic_sample_df):
    """Verify P25, P50, P75, and P95 percentiles."""
    calc = MTTRCalculator(synthetic_sample_df, reference_year=2026)
    stats = calc.calculate_overall()

    durations = [10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0, 90.0, 100.0]
    expected_p25 = float(np.percentile(durations, 25))
    expected_p50 = float(np.percentile(durations, 50))
    expected_p75 = float(np.percentile(durations, 75))
    expected_p95 = float(np.percentile(durations, 95))

    assert stats.p25 == pytest.approx(expected_p25, rel=1e-4)
    assert stats.p50 == pytest.approx(expected_p50, rel=1e-4)
    assert stats.p75 == pytest.approx(expected_p75, rel=1e-4)
    assert stats.p95 == pytest.approx(expected_p95, rel=1e-4)
    assert stats.p50 == stats.median  # P50 must strictly equal median


# -----------------------------------------------------------------------------
# 2. Grouped Statistical Analysis
# -----------------------------------------------------------------------------
def test_grouped_by_asset_type(synthetic_sample_df):
    """Verify statistics grouped by Asset_Type."""
    calc = MTTRCalculator(synthetic_sample_df, reference_year=2026)
    by_type = calc.get_stats_by_asset_type()

    assert "Transformer" in by_type
    assert "Switch" in by_type
    assert "Cable" in by_type
    assert "Meter" in by_type
    assert "Pole" in by_type

    # Transformer durations: 10, 20 -> Mean = 15.0, N = 2
    xfmr_stats = by_type["Transformer"]
    assert xfmr_stats.n == 2
    assert xfmr_stats.mean == pytest.approx(15.0, rel=1e-4)
    assert xfmr_stats.min == 10.0
    assert xfmr_stats.max == 20.0


def test_grouped_by_manufacturer(synthetic_sample_df):
    """Verify statistics grouped by Manufacturer."""
    calc = MTTRCalculator(synthetic_sample_df, reference_year=2026)
    by_manuf = calc.get_stats_by_manufacturer()

    # ABB durations in synthetic: 10, 30, 100 -> N = 3, Mean = 46.6667
    assert "ABB" in by_manuf
    abb_stats = by_manuf["ABB"]
    assert abb_stats.n == 3
    assert abb_stats.mean == pytest.approx((10 + 30 + 100) / 3.0, rel=1e-4)


def test_grouped_by_outage_cause(synthetic_sample_df):
    """Verify statistics grouped by Outage_Cause."""
    calc = MTTRCalculator(synthetic_sample_df, reference_year=2026)
    by_cause = calc.get_stats_by_outage_cause()

    assert "Weather" in by_cause
    assert "Overload" in by_cause
    assert "Equipment Failure" in by_cause

    weather_stats = by_cause["Weather"]
    assert weather_stats.n == 2
    assert weather_stats.mean == pytest.approx(15.0, rel=1e-4)


def test_grouped_by_age_category(synthetic_sample_df):
    """
    Verify asset age category grouping with reference_year=2026:
    - 2025 (age 1): Less than 5 years
    - 2024 (age 2): Less than 5 years
    - 2022 (age 4): Less than 5 years
    - 2018 (age 8): 5–15 years
    - 2015 (age 11): 5–15 years
    - 2011 (age 15): 5–15 years
    - 2010 (age 16): More than 15 years
    - 2005 (age 21): More than 15 years
    - 2000 (age 26): More than 15 years
    - 1995 (age 31): More than 15 years
    """
    calc = MTTRCalculator(synthetic_sample_df, reference_year=2026)
    by_age = calc.get_stats_by_age_category()

    assert AGE_LESS_THAN_5 in by_age
    assert AGE_5_TO_15 in by_age
    assert AGE_MORE_THAN_15 in by_age

    # Less than 5 years: indices for 2025 (dur 100), 2024 (dur 10), 2022 (dur 20) -> N = 3
    young_stats = by_age[AGE_LESS_THAN_5]
    assert young_stats.n == 3
    assert young_stats.mean == pytest.approx((10 + 20 + 100) / 3.0, rel=1e-4)

    # 5–15 years: 2018 (30), 2015 (40), 2011 (50) -> N = 3
    mid_stats = by_age[AGE_5_TO_15]
    assert mid_stats.n == 3
    assert mid_stats.mean == pytest.approx((30 + 40 + 50) / 3.0, rel=1e-4)

    # More than 15 years: 2010 (60), 2005 (70), 2000 (80), 1995 (90) -> N = 4
    old_stats = by_age[AGE_MORE_THAN_15]
    assert old_stats.n == 4
    assert old_stats.mean == pytest.approx((60 + 70 + 80 + 90) / 4.0, rel=1e-4)


# -----------------------------------------------------------------------------
# 3. Edge Cases: Missing Values & Invalid Durations
# -----------------------------------------------------------------------------
def test_missing_and_null_durations_handling():
    """Verify that null, NaN, and string durations are safely excluded and tallied."""
    dirty_df = pd.DataFrame({
        "Asset_ID": ["A1", "A2", "A3", "A4", "A5"],
        "Outage_Duration_Minutes": [100.0, np.nan, None, "corrupt", 200.0],
    })
    calc = MTTRCalculator(dirty_df, reference_year=2026)
    stats = calc.calculate_overall()

    assert calc.total_records == 5
    assert calc.valid_records_count == 2
    assert calc.excluded_records_count == 3
    assert stats.n == 2
    assert stats.mean == 150.0
    assert stats.min == 100.0
    assert stats.max == 200.0


def test_negative_durations_exclusion():
    """Verify negative durations are rejected and reported in excluded_invalid_count."""
    df_with_negatives = pd.DataFrame({
        "Asset_ID": ["A1", "A2", "A3"],
        "Outage_Duration_Minutes": [60.0, -45.0, -1.0],
    })
    calc = MTTRCalculator(df_with_negatives, reference_year=2026)
    stats = calc.calculate_overall()

    assert calc.total_records == 3
    assert calc.valid_records_count == 1
    assert calc.excluded_records_count == 2
    assert stats.n == 1
    assert stats.mean == 60.0


def test_missing_values_in_grouping_columns():
    """Verify that missing grouping keys are categorized explicitly as 'Unknown'."""
    df_missing_groups = pd.DataFrame({
        "Asset_ID": ["A1", "A2", "A3"],
        "Manufacturer": ["ABB", None, np.nan],
        "Outage_Duration_Minutes": [50.0, 75.0, 100.0],
    })
    calc = MTTRCalculator(df_missing_groups, reference_year=2026)
    by_manuf = calc.get_stats_by_manufacturer()

    assert "ABB" in by_manuf
    assert "Unknown" in by_manuf
    assert by_manuf["ABB"].n == 1
    assert by_manuf["Unknown"].n == 2
    assert by_manuf["Unknown"].mean == pytest.approx(87.5, rel=1e-4)


# -----------------------------------------------------------------------------
# 4. Empty Datasets & Zero-Division Safety
# -----------------------------------------------------------------------------
def test_empty_dataframe_safety():
    """Verify safe return of empty stats without division-by-zero errors."""
    empty_df = pd.DataFrame()
    calc = MTTRCalculator(empty_df, reference_year=2026)
    stats = calc.calculate_overall()

    assert stats.n == 0
    assert stats.mean == 0.0
    assert stats.std == 0.0
    assert stats.median == 0.0
    assert stats.p95 == 0.0
    assert calc.get_stats_by_asset_type() == {}
    assert calc.get_stats_by_manufacturer() == {}


def test_all_invalid_dataframe_safety():
    """Verify calculator handles dataset where 100% of rows are invalid/negative."""
    all_invalid_df = pd.DataFrame({
        "Outage_Duration_Minutes": [-10, -20, np.nan, "text"],
    })
    calc = MTTRCalculator(all_invalid_df, reference_year=2026)
    stats = calc.calculate_overall()

    assert stats.n == 0
    assert stats.mean == 0.0
    assert calc.excluded_records_count == 4


# -----------------------------------------------------------------------------
# 5. Asset Age Category Boundaries
# -----------------------------------------------------------------------------
def test_asset_age_boundaries_exact():
    """
    Test exact boundary conditions for age categorizer:
    reference_year = 2026
    - Age 0 (2026) -> Less than 5 years
    - Age 4 (2022) -> Less than 5 years
    - Age 4.9 -> Less than 5 years
    - Age 5 (2021) -> 5–15 years (exact lower boundary)
    - Age 15 (2011) -> 5–15 years (exact upper boundary)
    - Age 16 (2010) -> More than 15 years
    - Year in future (2030) -> Unknown Age (negative age guarded)
    - NaN year -> Unknown Age
    """
    boundary_df = pd.DataFrame({
        "Installation_Year": [2026, 2022, 2021, 2016, 2011, 2010, 2030, np.nan],
        "Outage_Duration_Minutes": [10, 20, 30, 40, 50, 60, 70, 80],
    })
    calc = MTTRCalculator(boundary_df, reference_year=2026)
    by_age = calc.get_stats_by_age_category()

    assert by_age[AGE_LESS_THAN_5].n == 2   # 2026 (age 0), 2022 (age 4)
    assert by_age[AGE_5_TO_15].n == 3       # 2021 (age 5), 2016 (age 10), 2011 (age 15)
    assert by_age[AGE_MORE_THAN_15].n == 1  # 2010 (age 16)
    assert by_age[AGE_UNKNOWN].n == 2       # 2030 (future), NaN (missing)


def test_configurable_reference_year():
    """Verify changing reference_year changes age calculation deterministically."""
    df = pd.DataFrame({
        "Installation_Year": [2010],
        "Outage_Duration_Minutes": [120],
    })
    # With ref_year=2026, age = 16 -> More than 15 years
    calc_2026 = MTTRCalculator(df, reference_year=2026)
    assert AGE_MORE_THAN_15 in calc_2026.get_stats_by_age_category()

    # With ref_year=2020, age = 10 -> 5–15 years
    calc_2020 = MTTRCalculator(df, reference_year=2020)
    assert AGE_5_TO_15 in calc_2020.get_stats_by_age_category()

    # With ref_year=2012, age = 2 -> Less than 5 years
    calc_2012 = MTTRCalculator(df, reference_year=2012)
    assert AGE_LESS_THAN_5 in calc_2012.get_stats_by_age_category()


# -----------------------------------------------------------------------------
# 6. Immutability & In-Memory Precomputation Performance
# -----------------------------------------------------------------------------
def test_original_dataframe_is_not_mutated(synthetic_sample_df):
    """Ensure calculator does not modify the caller's DataFrame in-place."""
    original_cols = list(synthetic_sample_df.columns)
    original_shape = synthetic_sample_df.shape

    calc = MTTRCalculator(synthetic_sample_df, reference_year=2026)
    _ = calc.get_summary_report()

    assert list(synthetic_sample_df.columns) == original_cols
    assert synthetic_sample_df.shape == original_shape


def test_in_memory_caching_performance(synthetic_sample_df):
    """Verify precomputed stats are cached in RAM and repeated calls return identical instances."""
    calc = MTTRCalculator(synthetic_sample_df, reference_year=2026)
    stats1 = calc.calculate_overall()
    stats2 = calc.calculate_overall()
    assert stats1 is stats2  # Identity check: cached in RAM

    by_type1 = calc.get_stats_by_asset_type()
    by_type2 = calc.get_stats_by_asset_type()
    assert by_type1 is by_type2


# -----------------------------------------------------------------------------
# 7. Benchmark Dataset Integration (If CSV exists on disk)
# -----------------------------------------------------------------------------
def test_benchmark_dataset_execution_if_present():
    """Verify real benchmark dataset load and execution if file is present."""
    benchmark_file = Path("ai-service/data/raw/Smart_Grid_Asset_Management_50000.csv")
    if not benchmark_file.exists():
        pytest.skip("Benchmark CSV not found in local workspace")

    calc = MTTRCalculator.from_csv(benchmark_file, reference_year=2026)
    assert calc.total_records == 50000
    assert calc.valid_records_count == 50000
    assert calc.excluded_records_count == 0

    stats = calc.calculate_overall()
    assert stats.n == 50000
    assert 150.0 < stats.mean < 155.0
    assert stats.median == 152.0
    assert stats.min == 5.0
    assert stats.max == 300.0
    assert 280.0 < stats.p95 < 290.0

    # Ensure all groups are populated
    assert len(calc.get_stats_by_asset_type()) == 5
    assert len(calc.get_stats_by_manufacturer()) == 5
    assert len(calc.get_stats_by_age_category()) == 3
    assert len(calc.get_stats_by_outage_cause()) == 6
