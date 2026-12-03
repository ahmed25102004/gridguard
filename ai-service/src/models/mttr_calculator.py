"""
GridGuard AI - Mean Time to Repair (MTTR) Calculator & Descriptive Statistics Engine
Student 3: AI Engineer 1 (Tabular ML & Grid Diagnostics)
Lane 2: AI Service (Tabular ML)

================================================================================
ENGINEERING CONTEXT & SCIENTIFIC DISTINCTION:
In electric power grid reliability engineering (IEEE Std 1366 / IEEE Std 493):
- Outage Duration (Total Interruption Duration): The total elapsed time between
  initial fault inception and complete customer service restoration. This spans:
  1. Detection & Fault Localization Time (T_detect)
  2. Crew Dispatch & Travel Time (T_travel)
  3. Network Switching & Feeder Sectionalizing Time (T_isolate)
  4. Active Component Repair / Replacement Time (T_repair)
  5. System Re-energization & Synchronization Verification Time (T_restore)

- Mean Time to Repair (MTTR): While classical component reliability distinguishes
  pure 'wrench-time' repair (T_repair) from total interruption, modern utility
  SCADA and asset management reporting tracks total 'Outage_Duration_Minutes' as
  the definitive operational restoration MTTR metric.

This module analyzes historical outage duration distributions, computes robust
descriptive statistics (Mean, Median, Std, P25, P50, P75, P95), and groups
performance by equipment type, manufacturer, operational age, and failure cause.
================================================================================
"""

from typing import Dict, List, Optional, Tuple, Any, Union
from dataclasses import dataclass, asdict
from pathlib import Path
import os
import pandas as pd
import numpy as np


# Standard Age Category Labels
AGE_LESS_THAN_5 = "Less than 5 years"
AGE_5_TO_15 = "5–15 years"
AGE_MORE_THAN_15 = "More than 15 years"
AGE_UNKNOWN = "Unknown Age"

# Default benchmark dataset location
DEFAULT_BENCHMARK_PATH = (
    Path(__file__).resolve().parent.parent.parent / "data" / "raw" / "Smart_Grid_Asset_Management_50000.csv"
)


@dataclass(frozen=True)
class DescriptiveStats:
    """
    Immutable container for descriptive statistical metrics.
    All outputs include sample counts (N), central tendency, spread, and percentiles.
    """
    n: int
    mean: float
    std: float
    median: float
    min: float
    max: float
    p25: float
    p50: float
    p75: float
    p95: float
    excluded_invalid_count: int

    def to_dict(self) -> Dict[str, Any]:
        """Convert dataclass to Python dictionary."""
        return asdict(self)

    @classmethod
    def empty(cls, excluded_count: int = 0) -> "DescriptiveStats":
        """Returns safe empty descriptive statistics (avoids division by zero)."""
        return cls(
            n=0,
            mean=0.0,
            std=0.0,
            median=0.0,
            min=0.0,
            max=0.0,
            p25=0.0,
            p50=0.0,
            p75=0.0,
            p95=0.0,
            excluded_invalid_count=excluded_count,
        )


class MTTRCalculator:
    """
    Descriptive Statistics and MTTR Analysis Engine for Smart Grid Assets.

    Analyzes historical outage duration in minutes across benchmark records,
    providing deterministic parametric and non-parametric distribution statistics.
    Supports in-memory precomputation for sub-millisecond API response times.
    """

    DURATION_COL = "Outage_Duration_Minutes"
    ASSET_TYPE_COL = "Asset_Type"
    MANUFACTURER_COL = "Manufacturer"
    INSTALL_YEAR_COL = "Installation_Year"
    OUTAGE_CAUSE_COL = "Outage_Cause"

    def __init__(
        self,
        df: Optional[pd.DataFrame] = None,
        reference_year: int = 2026,
    ) -> None:
        """
        Initializes the MTTR Calculator.

        Args:
            df: Optional Pandas DataFrame containing smart grid records.
                If None, the calculator is initialized empty until data is loaded.
            reference_year: Configurable reference calendar year used to derive asset age.
                            Defaults to 2026.
        """
        self.reference_year = int(reference_year)
        self._raw_row_count: int = 0
        self._excluded_count: int = 0
        self._valid_df: pd.DataFrame = pd.DataFrame()

        # In-memory cached statistical results for low-latency queries
        self._cached_overall: Optional[DescriptiveStats] = None
        self._cached_by_asset_type: Optional[Dict[str, DescriptiveStats]] = None
        self._cached_by_manufacturer: Optional[Dict[str, DescriptiveStats]] = None
        self._cached_by_age_category: Optional[Dict[str, DescriptiveStats]] = None
        self._cached_by_outage_cause: Optional[Dict[str, DescriptiveStats]] = None

        if df is not None:
            self.load_dataframe(df)

    # -------------------------------------------------------------------------
    # Data Loading & Ingestion
    # -------------------------------------------------------------------------
    @classmethod
    def from_csv(
        cls,
        csv_path: Union[str, Path],
        reference_year: int = 2026,
    ) -> "MTTRCalculator":
        """
        Factory method to instantiate calculator directly from a CSV file path.
        """
        path = Path(csv_path)
        if not path.exists():
            raise FileNotFoundError(f"Dataset not found at: {path.resolve()}")
        df = pd.read_csv(path)
        return cls(df=df, reference_year=reference_year)

    @classmethod
    def load_benchmark(cls, reference_year: int = 2026) -> "MTTRCalculator":
        """
        Factory method to load standard Smart Grid Asset Management benchmark dataset.
        """
        return cls.from_csv(csv_path=DEFAULT_BENCHMARK_PATH, reference_year=reference_year)

    def load_dataframe(self, df: pd.DataFrame) -> None:
        """
        Ingests, validates, cleans, and pre-computes statistical distributions.
        Does not mutate the caller's DataFrame.
        """
        self._invalidate_cache()
        self._raw_row_count = len(df)

        if df.empty or self.DURATION_COL not in df.columns:
            self._valid_df = pd.DataFrame()
            self._excluded_count = self._raw_row_count
            return

        # Operate on a clean shallow copy to guarantee caller's df is unchanged
        clean_df = df.copy()

        # Coerce duration to numeric, turning strings or invalid symbols into NaN
        clean_df[self.DURATION_COL] = pd.to_numeric(clean_df[self.DURATION_COL], errors="coerce")

        # Exclude NaN, nulls, and negative durations (< 0)
        # Note: Zero minutes is mathematically valid (e.g. instantaneous recloser trip)
        valid_mask = clean_df[self.DURATION_COL].notna() & (clean_df[self.DURATION_COL] >= 0)
        
        self._valid_df = clean_df[valid_mask].copy()
        self._excluded_count = self._raw_row_count - len(self._valid_df)

        # Precompute and cache derived Age Category column for grouped aggregations
        if self.INSTALL_YEAR_COL in self._valid_df.columns:
            self._valid_df["Asset_Age_Years"] = self._compute_asset_age(
                self._valid_df[self.INSTALL_YEAR_COL]
            )
            self._valid_df["Asset_Age_Category"] = self._valid_df["Asset_Age_Years"].apply(
                self._categorize_age
            )

        # Precompute statistical distribution matrices into memory
        self.precompute_all()

    # -------------------------------------------------------------------------
    # Internal Helpers
    # -------------------------------------------------------------------------
    def _compute_asset_age(self, year_series: pd.Series) -> pd.Series:
        """
        Calculates age in years: reference_year - installation_year.
        Returns NaN for non-numeric or future installation years.
        """
        years = pd.to_numeric(year_series, errors="coerce")
        age = self.reference_year - years
        # Guard against illogical negative ages (installation year in future)
        age = age.apply(lambda a: a if pd.notna(a) and a >= 0 else np.nan)
        return age

    @staticmethod
    def _categorize_age(age_val: Any) -> str:
        """
        Maps numeric age into standard utility age brackets.
        Boundaries:
          - Less than 5 years: age < 5
          - 5–15 years: 5 <= age <= 15
          - More than 15 years: age > 15
        """
        if pd.isna(age_val):
            return AGE_UNKNOWN
        if age_val < 5.0:
            return AGE_LESS_THAN_5
        elif age_val <= 15.0:
            return AGE_5_TO_15
        else:
            return AGE_MORE_THAN_15

    def _invalidate_cache(self) -> None:
        """Clears all precomputed statistical caches."""
        self._cached_overall = None
        self._cached_by_asset_type = None
        self._cached_by_manufacturer = None
        self._cached_by_age_category = None
        self._cached_by_outage_cause = None

    @staticmethod
    def _calculate_series_stats(series: pd.Series, excluded_in_subset: int = 0) -> DescriptiveStats:
        """
        Core deterministic statistical calculator using NumPy and Pandas.
        Avoids division by zero when series is empty.
        """
        # Ensure only finite numeric values
        clean_vals = series.dropna().to_numpy(dtype=float)
        clean_vals = clean_vals[clean_vals >= 0]

        n = len(clean_vals)
        if n == 0:
            return DescriptiveStats.empty(excluded_count=excluded_in_subset)

        mean_val = float(np.mean(clean_vals))
        # Sample standard deviation (ddof=1) when n > 1, 0.0 otherwise
        std_val = float(np.std(clean_vals, ddof=1)) if n > 1 else 0.0
        median_val = float(np.median(clean_vals))
        min_val = float(np.min(clean_vals))
        max_val = float(np.max(clean_vals))

        # Linear interpolation percentile calculation
        p25_val = float(np.percentile(clean_vals, 25))
        p50_val = float(np.percentile(clean_vals, 50))
        p75_val = float(np.percentile(clean_vals, 75))
        p95_val = float(np.percentile(clean_vals, 95))

        return DescriptiveStats(
            n=n,
            mean=round(mean_val, 4),
            std=round(std_val, 4),
            median=round(median_val, 4),
            min=round(min_val, 4),
            max=round(max_val, 4),
            p25=round(p25_val, 4),
            p50=round(p50_val, 4),
            p75=round(p75_val, 4),
            p95=round(p95_val, 4),
            excluded_invalid_count=excluded_in_subset,
        )

    # -------------------------------------------------------------------------
    # Public Statistical Calculation APIs
    # -------------------------------------------------------------------------
    def calculate_overall(self) -> DescriptiveStats:
        """
        Returns descriptive statistics across all valid outage duration records.
        Cached in memory after initial computation.
        """
        if self._cached_overall is not None:
            return self._cached_overall

        if self._valid_df.empty:
            self._cached_overall = DescriptiveStats.empty(excluded_count=self._excluded_count)
            return self._cached_overall

        stats = self._calculate_series_stats(
            self._valid_df[self.DURATION_COL],
            excluded_in_subset=self._excluded_count,
        )
        self._cached_overall = stats
        return stats

    def calculate_grouped(self, group_col: str) -> Dict[str, DescriptiveStats]:
        """
        Generic helper to compute descriptive statistics grouped by a designated column.
        Explicitly groups missing/NaN keys under the category 'Unknown'.
        """
        if self._valid_df.empty or group_col not in self._valid_df.columns:
            return {}

        results: Dict[str, DescriptiveStats] = {}
        
        # Fill missing grouping values with 'Unknown' so they are accounted for explicitly
        grouped_series = self._valid_df[group_col].fillna("Unknown").astype(str)
        unique_groups = sorted(grouped_series.unique())

        for grp in unique_groups:
            mask = (grouped_series == grp)
            subset_durations = self._valid_df.loc[mask, self.DURATION_COL]
            results[grp] = self._calculate_series_stats(subset_durations, excluded_in_subset=0)

        return results

    def get_stats_by_asset_type(self) -> Dict[str, DescriptiveStats]:
        """Returns outage statistics grouped by equipment class (Asset_Type)."""
        if self._cached_by_asset_type is not None:
            return self._cached_by_asset_type
        self._cached_by_asset_type = self.calculate_grouped(self.ASSET_TYPE_COL)
        return self._cached_by_asset_type

    def get_stats_by_manufacturer(self) -> Dict[str, DescriptiveStats]:
        """Returns outage statistics grouped by OEM manufacturer."""
        if self._cached_by_manufacturer is not None:
            return self._cached_by_manufacturer
        self._cached_by_manufacturer = self.calculate_grouped(self.MANUFACTURER_COL)
        return self._cached_by_manufacturer

    def get_stats_by_age_category(self) -> Dict[str, DescriptiveStats]:
        """Returns outage statistics grouped by operational age bracket."""
        if self._cached_by_age_category is not None:
            return self._cached_by_age_category
        self._cached_by_age_category = self.calculate_grouped("Asset_Age_Category")
        return self._cached_by_age_category

    def get_stats_by_outage_cause(self) -> Dict[str, DescriptiveStats]:
        """Returns outage statistics grouped by grid disruption cause."""
        if self._cached_by_outage_cause is not None:
            return self._cached_by_outage_cause
        self._cached_by_outage_cause = self.calculate_grouped(self.OUTAGE_CAUSE_COL)
        return self._cached_by_outage_cause

    def precompute_all(self) -> None:
        """
        Precomputes all distribution matrices into RAM for ultra-fast, sub-50ms API responses.
        """
        self.calculate_overall()
        self.get_stats_by_asset_type()
        self.get_stats_by_manufacturer()
        self.get_stats_by_age_category()
        self.get_stats_by_outage_cause()

    # -------------------------------------------------------------------------
    # Properties & Metadata
    # -------------------------------------------------------------------------
    @property
    def total_records(self) -> int:
        """Total input records ingested."""
        return self._raw_row_count

    @property
    def valid_records_count(self) -> int:
        """Count of verified valid non-negative records analyzed."""
        return len(self._valid_df)

    @property
    def excluded_records_count(self) -> int:
        """Count of records excluded due to null, negative, or invalid durations."""
        return self._excluded_count

    def get_summary_report(self) -> Dict[str, Any]:
        """
        Generates a comprehensive summary payload containing overall stats
        and grouped distributions across all dimensions.
        """
        return {
            "metadata": {
                "total_rows_ingested": self.total_records,
                "valid_records_analyzed": self.valid_records_count,
                "excluded_invalid_count": self.excluded_records_count,
                "reference_year": self.reference_year,
                "scientific_distinction": (
                    "Outage_Duration_Minutes reflects overall interruption duration "
                    "(detection, dispatch, isolation, repair, and re-energization) "
                    "rather than isolated wrench-time active repair duration."
                ),
            },
            "overall_mttr": self.calculate_overall().to_dict(),
            "by_asset_type": {k: v.to_dict() for k, v in self.get_stats_by_asset_type().items()},
            "by_manufacturer": {k: v.to_dict() for k, v in self.get_stats_by_manufacturer().items()},
            "by_age_category": {k: v.to_dict() for k, v in self.get_stats_by_age_category().items()},
            "by_outage_cause": {k: v.to_dict() for k, v in self.get_stats_by_outage_cause().items()},
        }
