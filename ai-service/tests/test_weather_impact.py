"""
Unit Tests for WeatherImpactEngine (Sprint 3 - Task 3/5)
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
    WeatherImpactEngine,
    WeatherConditionStats,
    RelativeRiskResult,
    MannWhitneyResult,
    AnovaResult,
    WeatherImpactSummary,
    UNKNOWN_CATEGORY,
    DEFAULT_BENCHMARK_PATH,
)


@pytest.fixture
def synthetic_weather_df() -> pd.DataFrame:
    """
    Creates a controlled synthetic weather outage dataset with known properties:
    - Conditions: Sunny (baseline), Storm, Rainy, High Wind
    - Sunny: 50 records, durations sampled from normal(mean=60, std=10)
    - Storm: 30 records, durations sampled from normal(mean=180, std=25) (substantially longer!)
    - Rainy: 20 records, durations sampled from normal(mean=90, std=15)
    - Total: 100 records
    """
    np.random.seed(42)

    sunny_durations = np.random.normal(loc=60.0, scale=10.0, size=50).clip(min=10.0)
    storm_durations = np.random.normal(loc=180.0, scale=25.0, size=30).clip(min=50.0)
    rainy_durations = np.random.normal(loc=90.0, scale=15.0, size=20).clip(min=20.0)

    weather_list = ["Sunny"] * 50 + ["Storm"] * 30 + ["Rainy"] * 20
    durations = np.concatenate([sunny_durations, storm_durations, rainy_durations])

    df = pd.DataFrame({
        "Outage_ID": [f"OUT_W_{i:04d}" for i in range(100)],
        "Weather_Condition": weather_list,
        "Outage_Duration_Minutes": durations,
    })
    return df


# -----------------------------------------------------------------------------
# 1. Weather Condition Grouping, Counts, and Percentages
# -----------------------------------------------------------------------------

def test_weather_condition_grouping_and_counts(synthetic_weather_df):
    """Verify grouping, record counts, and percentage calculations across conditions."""
    engine = WeatherImpactEngine(synthetic_weather_df, baseline_condition="Sunny")
    stats_dict = engine.get_condition_stats()

    assert len(stats_dict) == 3
    assert set(stats_dict.keys()) == {"Sunny", "Storm", "Rainy"}

    # Counts
    assert stats_dict["Sunny"].count == 50
    assert stats_dict["Storm"].count == 30
    assert stats_dict["Rainy"].count == 20

    # Percentages
    assert pytest.approx(stats_dict["Sunny"].percentage, rel=1e-4) == 50.0
    assert pytest.approx(stats_dict["Storm"].percentage, rel=1e-4) == 30.0
    assert pytest.approx(stats_dict["Rainy"].percentage, rel=1e-4) == 20.0

    # Total percentage must equal 100.0%
    total_pct = sum(s.percentage for s in stats_dict.values())
    assert pytest.approx(total_pct, abs=1e-2) == 100.0

    # Baseline identification
    assert stats_dict["Sunny"].is_baseline is True
    assert stats_dict["Storm"].is_baseline is False
    assert stats_dict["Rainy"].is_baseline is False


# -----------------------------------------------------------------------------
# 2. Mean, Median, Std, and P95 Outage Duration
# -----------------------------------------------------------------------------

def test_duration_metrics_mean_median_std_p95(synthetic_weather_df):
    """Verify that mean, median, std, and p95 calculations match ground truth."""
    engine = WeatherImpactEngine(synthetic_weather_df, baseline_condition="Sunny")
    sunny_stats = engine.get_condition_stats("Sunny")

    assert isinstance(sunny_stats, WeatherConditionStats)
    # Sunny ground truth
    sunny_raw = synthetic_weather_df[synthetic_weather_df["Weather_Condition"] == "Sunny"]["Outage_Duration_Minutes"]

    expected_mean = float(sunny_raw.mean())
    expected_median = float(sunny_raw.median())
    expected_std = float(sunny_raw.std(ddof=1))
    expected_p95 = float(np.percentile(sunny_raw, 95))

    assert pytest.approx(sunny_stats.mean_duration, rel=1e-4) == expected_mean
    assert pytest.approx(sunny_stats.median_duration, rel=1e-4) == expected_median
    assert pytest.approx(sunny_stats.std_duration, rel=1e-4) == expected_std
    assert pytest.approx(sunny_stats.p95_duration, rel=1e-4) == expected_p95

    # Storm durations should be significantly higher than Sunny
    storm_stats = engine.get_condition_stats("Storm")
    assert storm_stats.mean_duration > sunny_stats.mean_duration + 50.0
    assert storm_stats.median_duration > sunny_stats.median_duration + 50.0


# -----------------------------------------------------------------------------
# 3. One-Way ANOVA Hypothesis Testing
# -----------------------------------------------------------------------------

def test_one_way_anova_testing(synthetic_weather_df):
    """Verify ANOVA correctly detects significant differences among groups with distinct means."""
    engine = WeatherImpactEngine(synthetic_weather_df, baseline_condition="Sunny")
    anova_res = engine.run_anova()

    assert isinstance(anova_res, AnovaResult)
    assert anova_res.f_statistic > 10.0  # Means are 60, 180, 90 -> highly significant
    assert anova_res.p_value < 0.001
    assert anova_res.is_significant is True
    assert set(anova_res.groups_evaluated) == {"Sunny", "Storm", "Rainy"}
    assert anova_res.degrees_of_freedom_between == 2  # k - 1 = 3 - 1
    assert anova_res.degrees_of_freedom_within == 97  # N - k = 100 - 3
    assert "DOES NOT prove weather causes failure" in anova_res.interpretation


def test_anova_with_identical_means():
    """Verify ANOVA correctly reports no significance when groups have identical distributions."""
    np.random.seed(123)
    df_identical = pd.DataFrame({
        "Weather_Condition": ["Sunny"] * 40 + ["Storm"] * 40 + ["Rainy"] * 40,
        "Outage_Duration_Minutes": np.random.normal(loc=100.0, scale=10.0, size=120),
    })
    engine = WeatherImpactEngine(df_identical, baseline_condition="Sunny")
    anova_res = engine.run_anova()

    assert anova_res.is_significant is False
    assert anova_res.p_value >= 0.05
    assert "No statistically significant difference" in anova_res.interpretation


# -----------------------------------------------------------------------------
# 4. Mann-Whitney U Two-Group Hypothesis Testing
# -----------------------------------------------------------------------------

def test_mann_whitney_u_testing_and_correction(synthetic_weather_df):
    """Verify Mann-Whitney U pairwise test against baseline and Bonferroni correction."""
    engine = WeatherImpactEngine(synthetic_weather_df, baseline_condition="Sunny")

    # Storm vs. Sunny (clearly different)
    mw_storm = engine.run_mann_whitney("Storm", comparison_condition="Sunny")
    assert isinstance(mw_storm, MannWhitneyResult)
    assert mw_storm.condition == "Storm"
    assert mw_storm.baseline_condition == "Sunny"
    assert mw_storm.u_statistic > 0
    assert mw_storm.p_value < 0.001
    assert mw_storm.is_significant is True
    assert mw_storm.condition_n == 30
    assert mw_storm.baseline_n == 50

    # Batch pairwise with Bonferroni correction
    all_mw = engine.run_all_pairwise_mann_whitney(correction="bonferroni")
    assert set(all_mw.keys()) == {"Storm", "Rainy"}
    assert "Bonferroni (m=2)" in all_mw["Storm"].correction_method
    assert all_mw["Storm"].p_value_adjusted >= all_mw["Storm"].p_value


# -----------------------------------------------------------------------------
# 5. Missing and Unknown Weather Conditions
# -----------------------------------------------------------------------------

def test_missing_weather_conditions_handling():
    """Verify that null, NaN, and whitespace weather strings map to 'Unknown' and are tracked."""
    df_missing = pd.DataFrame({
        "Outage_ID": ["W1", "W2", "W3", "W4", "W5"],
        "Weather_Condition": ["Sunny", None, "Storm", "   ", np.nan],
        "Outage_Duration_Minutes": [60.0, 120.0, 180.0, 90.0, 45.0],
    })

    engine = WeatherImpactEngine(df_missing, baseline_condition="Sunny")
    summary = engine.get_summary()

    assert summary.missing_weather_count == 3  # None, whitespace, np.nan
    stats = engine.get_condition_stats()
    assert UNKNOWN_CATEGORY in stats
    assert stats[UNKNOWN_CATEGORY].count == 3


def test_invalid_and_negative_durations_exclusion():
    """Verify negative or NaN durations are excluded safely."""
    df_invalid = pd.DataFrame({
        "Weather_Condition": ["Sunny", "Sunny", "Storm", "Storm"],
        "Outage_Duration_Minutes": [60.0, -20.0, np.nan, 150.0],
    })
    engine = WeatherImpactEngine(df_invalid, baseline_condition="Sunny")
    assert engine.excluded_invalid_durations == 2
    assert engine.total_records == 2

    sunny_stats = engine.get_condition_stats("Sunny")
    assert sunny_stats.count == 1
    assert sunny_stats.mean_duration == 60.0


# -----------------------------------------------------------------------------
# 6. Empty Groups and Empty Dataset Handling (Zero Division Safety)
# -----------------------------------------------------------------------------

def test_empty_dataset_handling_safe_zero_division():
    """Verify empty DataFrame does not raise ZeroDivisionError or crash."""
    empty_df = pd.DataFrame(columns=["Weather_Condition", "Outage_Duration_Minutes"])
    engine = WeatherImpactEngine(empty_df, baseline_condition="Sunny")

    assert engine.total_records == 0

    stats = engine.get_condition_stats()
    assert stats == {}

    single_stat = engine.get_condition_stats("Sunny")
    assert single_stat.count == 0
    assert single_stat.mean_duration == 0.0

    anova_res = engine.run_anova()
    assert anova_res.is_significant is False
    assert anova_res.f_statistic == 0.0

    mw_res = engine.run_mann_whitney("Storm", "Sunny")
    assert mw_res.is_significant is False
    assert mw_res.u_statistic == 0.0

    summary = engine.get_summary()
    assert summary.total_records == 0


# -----------------------------------------------------------------------------
# 7. Relative Risk Calculations (With vs Without Valid Exposure Denominators)
# -----------------------------------------------------------------------------

def test_relative_risk_calculation_with_valid_exposures(synthetic_weather_df):
    """
    Verify Relative Risk calculation when caller provides explicit operational exposure hours:
    RR = (Failures_cond / Exposure_cond) / (Failures_base / Exposure_base)
    """
    engine = WeatherImpactEngine(synthetic_weather_df, baseline_condition="Sunny")

    # Example exposure hours:
    # Sunny: 50 failures over 5,000 hours -> Rate = 50 / 5,000 = 0.01 failures/hr
    # Storm: 30 failures over 500 hours   -> Rate = 30 / 500   = 0.06 failures/hr
    # True Relative Risk = 0.06 / 0.01 = 6.0x higher risk during storms!
    res_storm = engine.calculate_relative_risk(
        condition="Storm",
        condition_exposure=500.0,
        baseline_exposure=5000.0,
        exposure_unit="operating_hours",
    )

    assert isinstance(res_storm, RelativeRiskResult)
    assert res_storm.condition == "Storm"
    assert res_storm.baseline_condition == "Sunny"
    assert res_storm.condition_failures == 30
    assert res_storm.baseline_failures == 50
    assert pytest.approx(res_storm.condition_failure_rate, rel=1e-4) == 0.06
    assert pytest.approx(res_storm.baseline_failure_rate, rel=1e-4) == 0.01
    assert pytest.approx(res_storm.relative_risk, rel=1e-4) == 6.0
    assert "6.0000x relative to baseline 'Sunny'" in res_storm.interpretation

    # Batch Relative Risk
    exposures = {
        "Sunny": 5000.0,
        "Storm": 500.0,
        "Rainy": 1000.0,
    }
    batch_rr = engine.calculate_batch_relative_risks(exposures, exposure_unit="operating_hours")
    assert len(batch_rr) == 2
    assert "Storm" in batch_rr
    assert "Rainy" in batch_rr
    # Rainy: 20 failures / 1,000 hrs = 0.02 failures/hr -> RR = 0.02 / 0.01 = 2.0x
    assert pytest.approx(batch_rr["Rainy"].relative_risk, rel=1e-4) == 2.0


def test_relative_risk_fails_safely_without_valid_exposures(synthetic_weather_df):
    """
    Verify calculate_relative_risk refuses to calculate RR without positive exposure denominators,
    explicitly citing IEEE Std 493 and preventing the fallacy of treating record count ratios as risk.
    """
    engine = WeatherImpactEngine(synthetic_weather_df, baseline_condition="Sunny")

    # None exposures
    with pytest.raises(ValueError) as excinfo:
        engine.calculate_relative_risk("Storm", condition_exposure=None, baseline_exposure=None)
    assert "Cannot calculate valid Relative Risk without positive exposure denominators" in str(excinfo.value)
    assert "IEEE Std 493" in str(excinfo.value)

    # Zero or negative exposure
    with pytest.raises(ValueError):
        engine.calculate_relative_risk("Storm", condition_exposure=0, baseline_exposure=5000)

    with pytest.raises(ValueError):
        engine.calculate_relative_risk("Storm", condition_exposure=500, baseline_exposure=-100)


def test_exposure_denominator_inspection(synthetic_weather_df):
    """Verify check_weather_exposure_availability identifies pure incident datasets."""
    engine = WeatherImpactEngine(synthetic_weather_df, baseline_condition="Sunny")
    has_exp, explanation = engine.check_weather_exposure_availability()

    assert has_exp is False
    assert "No weather exposure denominator" in explanation
    assert "IEEE Std 493" in explanation


# -----------------------------------------------------------------------------
# 8. Immutability, Caching, and Precomputation
# -----------------------------------------------------------------------------

def test_original_dataframe_immutability(synthetic_weather_df):
    """Verify engine never mutates the input DataFrame."""
    df_copy = synthetic_weather_df.copy()
    engine = WeatherImpactEngine(synthetic_weather_df, baseline_condition="Sunny")

    # Trigger computations
    engine.get_summary()
    engine.run_anova()
    engine.run_all_pairwise_mann_whitney()

    pd.testing.assert_frame_equal(synthetic_weather_df, df_copy)


def test_in_memory_caching_performance(synthetic_weather_df):
    """Verify precompute_all pre-populates all caches for sub-millisecond retrieval."""
    engine = WeatherImpactEngine(synthetic_weather_df, baseline_condition="Sunny")

    assert engine._cache_condition_stats is None
    assert engine._cache_anova is None
    assert engine._cache_pairwise_mw is None
    assert engine._cached_summary is None

    engine.precompute_all()

    assert engine._cache_condition_stats is not None
    assert engine._cache_anova is not None
    assert engine._cache_pairwise_mw is not None
    assert engine._cached_summary is not None


# -----------------------------------------------------------------------------
# 9. Benchmark Dataset Execution (50,000 Records)
# -----------------------------------------------------------------------------

def test_benchmark_dataset_execution_if_present():
    """
    Executes WeatherImpactEngine against the 50,000 record benchmark dataset
    if it exists in the workspace.
    """
    if not DEFAULT_BENCHMARK_PATH.exists():
        pytest.skip(f"Benchmark file not present at {DEFAULT_BENCHMARK_PATH}")

    engine = WeatherImpactEngine.from_benchmark()
    summary = engine.get_summary()

    # Exact assertions on 50,000 records
    assert summary.total_records == 50000
    assert summary.baseline_condition == "Sunny"
    assert set(summary.weather_conditions_found) == {"Cloudy", "Heatwave", "Rainy", "Storm", "Sunny"}
    assert summary.excluded_invalid_durations == 0
    assert summary.missing_weather_count == 0
    assert summary.has_valid_exposure_data is False

    # 1. Condition counts & metrics
    metrics = summary.condition_metrics
    assert metrics["Cloudy"].count == 10145
    assert pytest.approx(metrics["Cloudy"].percentage, abs=1e-2) == 20.29
    assert pytest.approx(metrics["Cloudy"].mean_duration, abs=1e-2) == 152.72
    assert metrics["Cloudy"].median_duration == 153.0
    assert metrics["Cloudy"].p95_duration == 286.0

    assert metrics["Heatwave"].count == 9878
    assert pytest.approx(metrics["Heatwave"].percentage, abs=1e-2) == 19.76
    assert pytest.approx(metrics["Heatwave"].mean_duration, abs=1e-2) == 153.29
    assert metrics["Heatwave"].median_duration == 154.0
    assert metrics["Heatwave"].p95_duration == 287.0

    assert metrics["Rainy"].count == 9887
    assert pytest.approx(metrics["Rainy"].percentage, abs=1e-2) == 19.77
    assert pytest.approx(metrics["Rainy"].mean_duration, abs=1e-2) == 152.07
    assert metrics["Rainy"].median_duration == 150.0
    assert metrics["Rainy"].p95_duration == 286.0

    assert metrics["Storm"].count == 10065
    assert pytest.approx(metrics["Storm"].percentage, abs=1e-2) == 20.13
    assert pytest.approx(metrics["Storm"].mean_duration, abs=1e-2) == 151.32
    assert metrics["Storm"].median_duration == 151.0
    assert metrics["Storm"].p95_duration == 286.0

    assert metrics["Sunny"].count == 10025
    assert pytest.approx(metrics["Sunny"].percentage, abs=1e-2) == 20.05
    assert pytest.approx(metrics["Sunny"].mean_duration, abs=1e-2) == 151.09
    assert metrics["Sunny"].median_duration == 151.0
    assert metrics["Sunny"].p95_duration == 285.0
    assert metrics["Sunny"].is_baseline is True

    # 2. ANOVA result on benchmark data
    anova = summary.anova_result
    assert anova is not None
    assert pytest.approx(anova.f_statistic, abs=1e-2) == 1.16
    assert pytest.approx(anova.p_value, abs=1e-2) == 0.33
    assert anova.is_significant is False  # Restoration duration is uniform across weather conditions

    # 3. Pairwise Mann-Whitney U on benchmark data
    mw = summary.pairwise_mann_whitney
    assert "Storm" in mw
    assert mw["Storm"].is_significant is False
    assert mw["Storm"].p_value > 0.05
    assert mw["Storm"].correction_method == "Bonferroni (m=4)"
