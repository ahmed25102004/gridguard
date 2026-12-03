"""
GridGuard AI - Equipment Failure Distribution Engine & Reliability Statistics
Student 3: AI Engineer 1 (Tabular ML & Grid Diagnostics)
Lane 2: AI Service (Tabular ML)

================================================================================
ENGINEERING CONTEXT & SCIENTIFIC DISTINCTION:
In power systems reliability engineering (IEEE Std 493 / IEEE Std 1366 / NERC GADS):
1. Incident Distribution vs. Actual Failure Rate:
   - Incident Count (N) & Percentage (%): The proportion of observed failure/outage
     events occurring on a specific asset class, manufacturer, or caused by a specific
     initiating mechanism. This reflects the *composition of recorded outages*.
   - Equipment Failure Rate (λ): The number of failures per unit of operating exposure
     (e.g., failures per 1,000 asset-years, or failures per million component-hours):
         λ = (Total Failures) / (Total Operating Exposure or Total Installed Population)
   
   CRITICAL METHODOLOGICAL DISTINCTION:
   If a dataset contains only failure records (without a denominator representing
   the total installed census of operating, non-failed assets or operational hours),
   event percentages CANNOT be represented as equipment failure rates. For instance,
   if 20% of outages occurred on Cables, this does NOT mean Cables have a 20% failure
   rate; it merely signifies that Cables account for 20% of recorded incidents.
   Inventing population numbers is scientifically invalid.

2. Severity Classification:
   - In the benchmark dataset, failure severity is captured via `Failure_Risk`
     categorized into 'High', 'Medium', and 'Low'.

This engine provides deterministic, precomputed, and safe multi-dimensional
distributions across Asset Type, Manufacturer, Severity (Failure Risk), and
Outage Cause, with explicit exposure validation and zero-division safeguards.
================================================================================
"""

from typing import Dict, List, Optional, Tuple, Any, Union
from dataclasses import dataclass, asdict
from pathlib import Path
import os
import pandas as pd
import numpy as np
from scipy import stats


# Standard Default Column Names
DEFAULT_ASSET_TYPE_COL = "Asset_Type"
DEFAULT_MANUFACTURER_COL = "Manufacturer"
DEFAULT_SEVERITY_COL = "Failure_Risk"
DEFAULT_CAUSE_COL = "Outage_Cause"
DEFAULT_OUTAGE_ID_COL = "Outage_ID"
DEFAULT_ASSET_ID_COL = "Asset_ID"
DEFAULT_WEATHER_COL = "Weather_Condition"
DEFAULT_DURATION_COL = "Outage_Duration_Minutes"
DEFAULT_BASELINE_WEATHER = "Sunny"

UNKNOWN_CATEGORY = "Unknown"

# Default benchmark dataset location
DEFAULT_BENCHMARK_PATH = (
    Path(__file__).resolve().parent.parent.parent / "data" / "raw" / "Smart_Grid_Asset_Management_50000.csv"
)

# Known exposure candidate columns (used to detect if valid denominator exists in data)
EXPOSURE_CANDIDATE_COLUMNS = [
    "Operating_Hours",
    "Exposure_Hours",
    "Asset_Population",
    "Installed_Count",
    "Operating_Years",
    "Component_Hours",
    "Exposure_Years",
]


@dataclass(frozen=True)
class DistributionItem:
    """
    Single category distribution metric.
    """
    category: str
    count: int
    percentage: float  # e.g., 20.34%

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class FailureRateResult:
    """
    Calculated equipment failure rate with explicit denominator units.
    Conforms to IEEE Std 493 reliability calculation standards.
    """
    group: str
    failure_count: int
    denominator: float
    denominator_unit: str
    failure_rate: float
    rate_description: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class GroupDistribution:
    """
    Multi-dimensional distribution profile for a single category/group.
    Contains overall failure count, percentage of total dataset,
    and cross-distributions across all required dimensions.
    """
    group_dimension: str
    group_name: str
    count: int
    percentage_of_total: float
    by_severity: Dict[str, DistributionItem]
    by_manufacturer: Dict[str, DistributionItem]
    by_asset_type: Dict[str, DistributionItem]
    by_outage_cause: Dict[str, DistributionItem]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "group_dimension": self.group_dimension,
            "group_name": self.group_name,
            "count": self.count,
            "percentage_of_total": self.percentage_of_total,
            "by_severity": {k: v.to_dict() for k, v in self.by_severity.items()},
            "by_manufacturer": {k: v.to_dict() for k, v in self.by_manufacturer.items()},
            "by_asset_type": {k: v.to_dict() for k, v in self.by_asset_type.items()},
            "by_outage_cause": {k: v.to_dict() for k, v in self.by_outage_cause.items()},
        }


@dataclass(frozen=True)
class DatasetDistributionSummary:
    """
    Comprehensive failure distribution summary across the entire dataset.
    """
    total_records: int
    unique_assets: int
    unique_outages: int
    duplicates_dropped: int
    missing_handled_count: int
    has_valid_exposure_denominator: bool
    denominator_limitation_note: str
    by_asset_type: Dict[str, DistributionItem]
    by_manufacturer: Dict[str, DistributionItem]
    by_severity: Dict[str, DistributionItem]
    by_outage_cause: Dict[str, DistributionItem]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "total_records": self.total_records,
            "unique_assets": self.unique_assets,
            "unique_outages": self.unique_outages,
            "duplicates_dropped": self.duplicates_dropped,
            "missing_handled_count": self.missing_handled_count,
            "has_valid_exposure_denominator": self.has_valid_exposure_denominator,
            "denominator_limitation_note": self.denominator_limitation_note,
            "by_asset_type": {k: v.to_dict() for k, v in self.by_asset_type.items()},
            "by_manufacturer": {k: v.to_dict() for k, v in self.by_manufacturer.items()},
            "by_severity": {k: v.to_dict() for k, v in self.by_severity.items()},
            "by_outage_cause": {k: v.to_dict() for k, v in self.by_outage_cause.items()},
        }


class FailureDistributionEngine:
    """
    Engine for analyzing electrical equipment failure distributions across
    asset classes, OEM manufacturers, failure severity levels, and outage causes.

    Follows IEEE Std 493 / 1366 reliability principles.
    Immutability guaranteed: Does not mutate the input dataset.
    Thread-safe and supports in-memory precomputation for low-latency API integration.
    """

    DIMENSION_MAP = {
        "asset_type": DEFAULT_ASSET_TYPE_COL,
        "manufacturer": DEFAULT_MANUFACTURER_COL,
        "severity": DEFAULT_SEVERITY_COL,
        "outage_cause": DEFAULT_CAUSE_COL,
    }

    def __init__(
        self,
        data: Optional[Union[pd.DataFrame, str, Path]] = None,
        asset_type_col: str = DEFAULT_ASSET_TYPE_COL,
        manufacturer_col: str = DEFAULT_MANUFACTURER_COL,
        severity_col: str = DEFAULT_SEVERITY_COL,
        cause_col: str = DEFAULT_CAUSE_COL,
        outage_id_col: str = DEFAULT_OUTAGE_ID_COL,
        asset_id_col: str = DEFAULT_ASSET_ID_COL,
        deduplicate: bool = True,
        deduplicate_by: Optional[List[str]] = None,
    ):
        """
        Initialize the FailureDistributionEngine.

        Args:
            data: A pandas DataFrame or path to a CSV file. If None, tries DEFAULT_BENCHMARK_PATH.
            asset_type_col: Column name for asset type (e.g., 'Asset_Type').
            manufacturer_col: Column name for manufacturer (e.g., 'Manufacturer').
            severity_col: Column name for failure severity / risk (e.g., 'Failure_Risk').
            cause_col: Column name for outage cause (e.g., 'Outage_Cause').
            outage_id_col: Column name for unique outage ID.
            asset_id_col: Column name for unique asset ID.
            deduplicate: If True, deduplicates records based on `deduplicate_by` or `outage_id_col`.
            deduplicate_by: Explicit list of columns to check for duplicates.
        """
        self.asset_type_col = asset_type_col
        self.manufacturer_col = manufacturer_col
        self.severity_col = severity_col
        self.cause_col = cause_col
        self.outage_id_col = outage_id_col
        self.asset_id_col = asset_id_col

        self._dimension_cols = {
            "asset_type": self.asset_type_col,
            "manufacturer": self.manufacturer_col,
            "severity": self.severity_col,
            "outage_cause": self.cause_col,
        }

        # Load raw data safely
        raw_df = self._load_data(data)

        # Process and clean data without mutating original
        self._df, self.duplicates_dropped, self.missing_handled_count = self._clean_and_prepare(
            raw_df=raw_df,
            deduplicate=deduplicate,
            deduplicate_by=deduplicate_by,
        )

        # In-memory precomputed cache
        self._cache_1d: Dict[str, Dict[str, DistributionItem]] = {}
        self._cache_grouped: Dict[str, Dict[str, GroupDistribution]] = {}
        self._cache_cross_tabs: Dict[Tuple[str, str, Optional[str]], pd.DataFrame] = {}
        self._cached_summary: Optional[DatasetDistributionSummary] = None

    @classmethod
    def from_benchmark(
        cls,
        benchmark_path: Optional[Union[str, Path]] = None,
        **kwargs: Any,
    ) -> "FailureDistributionEngine":
        """Factory method to load the standard benchmark dataset."""
        path = benchmark_path or DEFAULT_BENCHMARK_PATH
        if not os.path.exists(path):
            raise FileNotFoundError(f"Benchmark dataset not found at: {path}")
        return cls(data=path, **kwargs)

    # -------------------------------------------------------------------------
    # Data Ingestion & Sanitization
    # -------------------------------------------------------------------------

    def _load_data(self, data: Optional[Union[pd.DataFrame, str, Path]]) -> pd.DataFrame:
        """Loads data from DataFrame or CSV path safely."""
        if data is None:
            if os.path.exists(DEFAULT_BENCHMARK_PATH):
                return pd.read_csv(DEFAULT_BENCHMARK_PATH)
            # Empty fallback
            return pd.DataFrame(
                columns=[
                    self.asset_type_col,
                    self.manufacturer_col,
                    self.severity_col,
                    self.cause_col,
                    self.outage_id_col,
                    self.asset_id_col,
                ]
            )

        if isinstance(data, (str, Path)):
            path_obj = Path(data)
            if not path_obj.exists():
                raise FileNotFoundError(f"Provided dataset file not found: {data}")
            return pd.read_csv(path_obj)

        if isinstance(data, pd.DataFrame):
            # Return shallow copy to protect caller's original DataFrame
            return data.copy()

        raise TypeError(f"Unsupported data source type: {type(data)}. Expected DataFrame, str, or Path.")

    def _clean_and_prepare(
        self,
        raw_df: pd.DataFrame,
        deduplicate: bool,
        deduplicate_by: Optional[List[str]],
    ) -> Tuple[pd.DataFrame, int, int]:
        """
        Cleans data: handles duplicates, missing values, and normalizes string types.
        Never mutates raw_df.
        """
        if raw_df.empty:
            return raw_df.copy(), 0, 0

        df = raw_df.copy()
        initial_len = len(df)
        duplicates_dropped = 0

        # 1. Deduplication
        if deduplicate:
            subset_cols: List[str] = []
            if deduplicate_by:
                subset_cols = [c for c in deduplicate_by if c in df.columns]
            elif self.outage_id_col in df.columns:
                subset_cols = [self.outage_id_col]

            if subset_cols:
                df = df.drop_duplicates(subset=subset_cols, keep="first")
                duplicates_dropped = initial_len - len(df)

        # 2. Missing & Unknown Values Handling
        missing_count = 0
        for dim_col in [self.asset_type_col, self.manufacturer_col, self.severity_col, self.cause_col]:
            if dim_col in df.columns:
                # Count NaNs / nulls
                null_mask = df[dim_col].isna() | (df[dim_col].astype(str).str.strip() == "")
                col_missing = int(null_mask.sum())
                if col_missing > 0:
                    missing_count += col_missing
                    df[dim_col] = df[dim_col].fillna(UNKNOWN_CATEGORY)
                    df.loc[df[dim_col].astype(str).str.strip() == "", dim_col] = UNKNOWN_CATEGORY
                # Ensure clean string representation
                df[dim_col] = df[dim_col].astype(str).str.strip()
            else:
                # If column is missing from dataset, populate with UNKNOWN_CATEGORY
                df[dim_col] = UNKNOWN_CATEGORY

        return df, duplicates_dropped, missing_count

    # -------------------------------------------------------------------------
    # Denominator & Exposure Inspection
    # -------------------------------------------------------------------------

    def check_exposure_denominator_availability(self) -> Tuple[bool, str]:
        """
        Inspects the dataset for valid asset population or operational exposure columns.

        Returns:
            Tuple of (has_valid_denominator: bool, explanation: str).
        """
        available_cols = set(self._df.columns)
        found_exposure_cols = [c for c in EXPOSURE_CANDIDATE_COLUMNS if c in available_cols]

        if found_exposure_cols:
            return (
                True,
                f"Valid exposure denominator candidate column(s) detected: {found_exposure_cols}."
            )

        # Check if Outage_ID or Asset_ID equals row count (every row is an incident)
        total_rows = len(self._df)
        has_outage_id = self.outage_id_col in available_cols
        outages_count = self._df[self.outage_id_col].nunique() if has_outage_id else 0

        note = (
            "No operational exposure hours or installed asset population denominator exists in "
            f"this dataset (Total records = {total_rows:,}, Outage IDs = {outages_count:,}). "
            "All rows represent recorded failure/outage incidents. In accordance with IEEE Std 493 "
            "and IEEE Std 1366 standards, record percentages indicate incident composition only and "
            "MUST NOT be reported as true equipment failure rates (λ). To calculate actual failure rates, "
            "an explicit external population or exposure denominator must be supplied."
        )
        return False, note

    # -------------------------------------------------------------------------
    # Core Distribution Calculations
    # -------------------------------------------------------------------------

    def _resolve_col_name(self, dimension: str) -> str:
        """Resolves alias dimension name to actual column name."""
        dim_lower = dimension.strip().lower()
        if dim_lower in self._dimension_cols:
            return self._dimension_cols[dim_lower]
        # Check direct column name
        if dimension in self._df.columns:
            return dimension
        raise ValueError(
            f"Unknown dimension: '{dimension}'. Valid dimensions are: "
            f"{list(self._dimension_cols.keys())} or columns {list(self._df.columns)}"
        )

    def get_dimension_distribution(self, dimension: str) -> Dict[str, DistributionItem]:
        """
        Calculates failure record counts and percentages for a single dimension.

        Args:
            dimension: One of 'asset_type', 'manufacturer', 'severity', 'outage_cause'
                       or an explicit column name.

        Returns:
            Dict mapping category name to DistributionItem(category, count, percentage).
        """
        dim_key = dimension.strip().lower()
        if dim_key in self._cache_1d:
            return self._cache_1d[dim_key]

        col = self._resolve_col_name(dimension)
        total_records = len(self._df)

        if total_records == 0:
            result = {}
            self._cache_1d[dim_key] = result
            return result

        counts = self._df[col].value_counts(dropna=False)
        result: Dict[str, DistributionItem] = {}

        for cat, cnt in counts.items():
            cat_str = str(cat)
            pct = round((float(cnt) / total_records) * 100.0, 4)
            result[cat_str] = DistributionItem(
                category=cat_str,
                count=int(cnt),
                percentage=pct,
            )

        self._cache_1d[dim_key] = result
        return result

    def get_grouped_distribution(self, group_by: str) -> Dict[str, GroupDistribution]:
        """
        Calculates multi-dimensional failure distributions grouped by the primary dimension.

        For each unique value in `group_by`, calculates:
          - Failure record count.
          - Percentage of total failure records.
          - Cross-distribution by severity.
          - Cross-distribution by manufacturer.
          - Cross-distribution by asset type.
          - Cross-distribution by outage cause.

        Args:
            group_by: One of 'asset_type', 'manufacturer', 'severity', 'outage_cause'.

        Returns:
            Dict mapping each group category name to a GroupDistribution instance.
        """
        group_key = group_by.strip().lower()
        if group_key in self._cache_grouped:
            return self._cache_grouped[group_key]

        primary_col = self._resolve_col_name(group_by)
        total_records = len(self._df)

        if total_records == 0:
            result = {}
            self._cache_grouped[group_key] = result
            return result

        grouped_dict: Dict[str, GroupDistribution] = {}
        unique_groups = self._df[primary_col].unique()

        # Sort for deterministic output
        unique_groups = sorted([str(g) for g in unique_groups])

        for group_val in unique_groups:
            sub_df = self._df[self._df[primary_col] == group_val]
            group_count = len(sub_df)
            group_pct = round((float(group_count) / total_records) * 100.0, 4)

            # Cross-distributions within this slice
            def _calc_sub_dist(col_name: str) -> Dict[str, DistributionItem]:
                if group_count == 0 or col_name not in sub_df.columns:
                    return {}
                c_counts = sub_df[col_name].value_counts(dropna=False)
                sub_res: Dict[str, DistributionItem] = {}
                for sub_cat, sub_cnt in c_counts.items():
                    sub_cat_str = str(sub_cat)
                    sub_pct = round((float(sub_cnt) / group_count) * 100.0, 4)
                    sub_res[sub_cat_str] = DistributionItem(
                        category=sub_cat_str,
                        count=int(sub_cnt),
                        percentage=sub_pct,
                    )
                return sub_res

            by_sev = _calc_sub_dist(self.severity_col)
            by_mfr = _calc_sub_dist(self.manufacturer_col)
            by_asset = _calc_sub_dist(self.asset_type_col)
            by_cause = _calc_sub_dist(self.cause_col)

            grouped_dict[group_val] = GroupDistribution(
                group_dimension=group_key,
                group_name=group_val,
                count=group_count,
                percentage_of_total=group_pct,
                by_severity=by_sev,
                by_manufacturer=by_mfr,
                by_asset_type=by_asset,
                by_outage_cause=by_cause,
            )

        self._cache_grouped[group_key] = grouped_dict
        return grouped_dict

    def cross_tabulate(
        self,
        dim1: str,
        dim2: str,
        normalize: Optional[str] = None,
    ) -> pd.DataFrame:
        """
        Generates a 2D contingency / cross-tabulation table between two dimensions.

        Args:
            dim1: Primary row dimension ('asset_type', 'manufacturer', 'severity', 'outage_cause').
            dim2: Column dimension ('asset_type', 'manufacturer', 'severity', 'outage_cause').
            normalize: Normalization mode:
                       - None: raw counts
                       - 'index': row percentages (sums to 100% across columns)
                       - 'columns': column percentages (sums to 100% down rows)
                       - 'all': percentage of total dataset
        """
        cache_key = (dim1.strip().lower(), dim2.strip().lower(), normalize)
        if cache_key in self._cache_cross_tabs:
            return self._cache_cross_tabs[cache_key].copy()

        col1 = self._resolve_col_name(dim1)
        col2 = self._resolve_col_name(dim2)

        if self._df.empty:
            empty_df = pd.DataFrame()
            self._cache_cross_tabs[cache_key] = empty_df
            return empty_df

        norm_arg: Any = False
        if normalize == "index":
            norm_arg = "index"
        elif normalize == "columns":
            norm_arg = "columns"
        elif normalize == "all":
            norm_arg = "all"

        ct = pd.crosstab(
            self._df[col1],
            self._df[col2],
            normalize=norm_arg,
        )

        if normalize in ["index", "columns", "all"]:
            ct = (ct * 100.0).round(4)

        self._cache_cross_tabs[cache_key] = ct
        return ct.copy()

    # -------------------------------------------------------------------------
    # Failure Rate Calculations
    # -------------------------------------------------------------------------

    def calculate_failure_rate(
        self,
        group_filter: Optional[Dict[str, str]] = None,
        denominator: Optional[float] = None,
        denominator_unit: str = "installed_assets",
    ) -> FailureRateResult:
        """
        Calculates the true equipment failure rate (λ) when a valid denominator is provided.

        Formula:
            λ = (Failure Count) / (Denominator)

        Args:
            group_filter: Optional filter dict, e.g. {'Asset_Type': 'Transformer'}.
            denominator: Total installed asset count, operating hours, or asset-years.
            denominator_unit: Descriptive unit, e.g. 'installed_assets', 'asset-years', 'operating_hours'.

        Raises:
            ValueError: If denominator is None, zero, or negative.
        """
        if denominator is None or denominator <= 0:
            has_denom, explanation = self.check_exposure_denominator_availability()
            raise ValueError(
                f"Cannot compute equipment failure rate without a valid positive denominator: {explanation}"
            )

        if group_filter:
            sub = self._df
            filter_desc_parts = []
            for k, v in group_filter.items():
                resolved_col = self._resolve_col_name(k)
                sub = sub[sub[resolved_col] == v]
                filter_desc_parts.append(f"{resolved_col}={v}")
            count = len(sub)
            group_name = ", ".join(filter_desc_parts)
        else:
            count = len(self._df)
            group_name = "Overall"

        rate = float(count) / float(denominator)
        rate_desc = f"{rate:.6f} failures per {denominator_unit}"

        return FailureRateResult(
            group=group_name,
            failure_count=count,
            denominator=float(denominator),
            denominator_unit=denominator_unit,
            failure_rate=rate,
            rate_description=rate_desc,
        )

    def calculate_batch_failure_rates(
        self,
        dimension: str,
        denominators: Dict[str, float],
        denominator_unit: str = "installed_assets",
    ) -> Dict[str, FailureRateResult]:
        """
        Calculates failure rates for all categories within a dimension given a mapping
        of category names to population/exposure denominators.

        Args:
            dimension: Dimension name (e.g. 'asset_type', 'manufacturer').
            denominators: Dict mapping category names to positive denominator floats.
            denominator_unit: Unit string.

        Returns:
            Dict mapping category name to FailureRateResult.
        """
        col = self._resolve_col_name(dimension)
        results: Dict[str, FailureRateResult] = {}

        for cat, denom in denominators.items():
            if denom <= 0:
                raise ValueError(f"Denominator for category '{cat}' must be positive, got {denom}")
            cat_count = int((self._df[col] == cat).sum())
            rate = float(cat_count) / float(denom)
            rate_desc = f"{rate:.6f} failures per {denominator_unit}"
            results[cat] = FailureRateResult(
                group=f"{col}={cat}",
                failure_count=cat_count,
                denominator=float(denom),
                denominator_unit=denominator_unit,
                failure_rate=rate,
                rate_description=rate_desc,
            )

        return results

    # -------------------------------------------------------------------------
    # Comprehensive Summary & Caching
    # -------------------------------------------------------------------------

    def get_summary(self) -> DatasetDistributionSummary:
        """
        Returns a complete, high-level summary of the dataset distributions across all
        primary dimensions, exposure status, and data cleanliness counts.
        """
        if self._cached_summary is not None:
            return self._cached_summary

        total_records = len(self._df)
        unique_assets = (
            self._df[self.asset_id_col].nunique()
            if self.asset_id_col in self._df.columns
            else total_records
        )
        unique_outages = (
            self._df[self.outage_id_col].nunique()
            if self.outage_id_col in self._df.columns
            else total_records
        )

        has_denom, denom_note = self.check_exposure_denominator_availability()

        by_asset = self.get_dimension_distribution("asset_type")
        by_mfr = self.get_dimension_distribution("manufacturer")
        by_sev = self.get_dimension_distribution("severity")
        by_cause = self.get_dimension_distribution("outage_cause")

        summary = DatasetDistributionSummary(
            total_records=total_records,
            unique_assets=unique_assets,
            unique_outages=unique_outages,
            duplicates_dropped=self.duplicates_dropped,
            missing_handled_count=self.missing_handled_count,
            has_valid_exposure_denominator=has_denom,
            denominator_limitation_note=denom_note,
            by_asset_type=by_asset,
            by_manufacturer=by_mfr,
            by_severity=by_sev,
            by_outage_cause=by_cause,
        )

        self._cached_summary = summary
        return summary

    def precompute_all(self) -> None:
        """
        Precomputes all 1D distributions, all grouped distributions, cross-tabulations,
        and summary into memory. Ensures subsequent API access responds in < 1ms.
        """
        dimensions = ["asset_type", "manufacturer", "severity", "outage_cause"]

        # Precompute 1D distributions
        for dim in dimensions:
            self.get_dimension_distribution(dim)

        # Precompute Grouped distributions
        for dim in dimensions:
            self.get_grouped_distribution(dim)

        # Precompute key cross-tabulations
        for d1 in dimensions:
            for d2 in dimensions:
                if d1 != d2:
                    self.cross_tabulate(d1, d2, normalize=None)
                    self.cross_tabulate(d1, d2, normalize="index")

        # Precompute overall summary
        self.get_summary()

    @property
    def dataframe(self) -> pd.DataFrame:
        """Returns a copy of the cleaned working DataFrame."""
        return self._df.copy()

    @property
    def total_records(self) -> int:
        """Total number of cleaned failure records in the dataset."""
        return len(self._df)


# ==============================================================================
# Weather Impact Engine & Statistical Significance Models (Sprint 3 - Task 3/5)
# ==============================================================================

@dataclass(frozen=True)
class WeatherConditionStats:
    """
    Descriptive duration and frequency metrics for a single weather condition.
    """
    weather_condition: str
    count: int
    percentage: float
    mean_duration: float
    median_duration: float
    std_duration: float
    p95_duration: float
    is_baseline: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class RelativeRiskResult:
    """
    Relative risk of equipment failure under a specific weather condition
    compared to the baseline condition (Sunny), given valid operational exposure.

    Formula:
        RR = (Failure_Rate_condition) / (Failure_Rate_baseline)
        Where:
            Failure_Rate = (Failures) / (Operating Exposure)

    Conforms to IEEE Std 493 and epidemiological relative risk methodologies.
    """
    condition: str
    baseline_condition: str
    condition_failures: int
    condition_exposure: float
    baseline_failures: int
    baseline_exposure: float
    exposure_unit: str
    condition_failure_rate: float
    baseline_failure_rate: float
    relative_risk: float
    interpretation: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class MannWhitneyResult:
    """
    Results of non-parametric Mann-Whitney U test between two weather condition groups.
    Tests whether outage duration distributions differ between conditions without
    requiring normality assumptions.
    """
    condition: str
    baseline_condition: str
    u_statistic: float
    p_value: float
    p_value_adjusted: float
    is_significant: bool
    alpha: float
    correction_method: str
    condition_n: int
    baseline_n: int
    interpretation: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class AnovaResult:
    """
    Results of One-way ANOVA testing differences in mean outage duration across
    all available weather condition groups.
    """
    f_statistic: float
    p_value: float
    is_significant: bool
    alpha: float
    groups_evaluated: List[str]
    degrees_of_freedom_between: int
    degrees_of_freedom_within: int
    interpretation: str
    assumption_notes: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class WeatherImpactSummary:
    """
    Comprehensive summary of weather impacts on grid outages.
    """
    total_records: int
    baseline_condition: str
    weather_conditions_found: List[str]
    condition_metrics: Dict[str, WeatherConditionStats]
    anova_result: Optional[AnovaResult]
    pairwise_mann_whitney: Dict[str, MannWhitneyResult]
    has_valid_exposure_data: bool
    exposure_limitation_note: str
    excluded_invalid_durations: int
    missing_weather_count: int

    def to_dict(self) -> Dict[str, Any]:
        return {
            "total_records": self.total_records,
            "baseline_condition": self.baseline_condition,
            "weather_conditions_found": self.weather_conditions_found,
            "condition_metrics": {k: v.to_dict() for k, v in self.condition_metrics.items()},
            "anova_result": self.anova_result.to_dict() if self.anova_result else None,
            "pairwise_mann_whitney": {k: v.to_dict() for k, v in self.pairwise_mann_whitney.items()},
            "has_valid_exposure_data": self.has_valid_exposure_data,
            "exposure_limitation_note": self.exposure_limitation_note,
            "excluded_invalid_durations": self.excluded_invalid_durations,
            "missing_weather_count": self.missing_weather_count,
        }


class WeatherImpactEngine:
    """
    Statistical engine analyzing relationships between atmospheric weather conditions
    and electrical grid outage records, restoration duration distributions, and relative risks.

    Key Engineering Capabilities:
    1. Multi-condition descriptive statistics (Mean, Median, Std, P95 Outage Duration).
    2. Rigorous Relative Risk analysis conditioned on verified operational exposure denominators.
    3. Inferential statistical hypothesis testing:
       - One-way ANOVA for multi-group parametric duration differences.
       - Mann-Whitney U test with Bonferroni multiple-comparison correction for non-parametric
         pairwise differences against the baseline condition.
    4. Scientific rigor: Strictly distinguishes correlation in outage duration from failure causation.
    5. In-memory precomputation for sub-millisecond FastAPI responses.
    """

    def __init__(
        self,
        data: Optional[Union[pd.DataFrame, str, Path]] = None,
        weather_col: str = DEFAULT_WEATHER_COL,
        duration_col: str = DEFAULT_DURATION_COL,
        baseline_condition: str = DEFAULT_BASELINE_WEATHER,
        significance_level: float = 0.05,
    ):
        """
        Initialize the WeatherImpactEngine.

        Args:
            data: DataFrame or CSV file path. If None, loads from DEFAULT_BENCHMARK_PATH.
            weather_col: Column name containing weather condition categories.
            duration_col: Column name containing outage duration in minutes.
            baseline_condition: Baseline weather condition for comparative analysis (default: 'Sunny').
            significance_level: Statistical significance threshold alpha (default: 0.05).
        """
        self.weather_col = weather_col
        self.duration_col = duration_col
        self.requested_baseline = baseline_condition
        self.alpha = significance_level

        raw_df = self._load_data(data)

        self._df, self.excluded_invalid_durations, self.missing_weather_count = (
            self._clean_and_prepare(raw_df)
        )

        # Establish effective baseline
        self.baseline_condition = self._determine_baseline()

        # In-memory caches for fast retrieval
        self._cache_condition_stats: Optional[Dict[str, WeatherConditionStats]] = None
        self._cache_anova: Optional[AnovaResult] = None
        self._cache_pairwise_mw: Optional[Dict[str, MannWhitneyResult]] = None
        self._cached_summary: Optional[WeatherImpactSummary] = None

    @classmethod
    def from_benchmark(
        cls,
        benchmark_path: Optional[Union[str, Path]] = None,
        **kwargs: Any,
    ) -> "WeatherImpactEngine":
        """Factory method to load the standard benchmark dataset."""
        path = benchmark_path or DEFAULT_BENCHMARK_PATH
        if not os.path.exists(path):
            raise FileNotFoundError(f"Benchmark dataset not found at: {path}")
        return cls(data=path, **kwargs)

    # -------------------------------------------------------------------------
    # Data Ingestion & Sanitization
    # -------------------------------------------------------------------------

    def _load_data(self, data: Optional[Union[pd.DataFrame, str, Path]]) -> pd.DataFrame:
        """Safely loads DataFrame without mutating the caller's dataset."""
        if data is None:
            if os.path.exists(DEFAULT_BENCHMARK_PATH):
                return pd.read_csv(DEFAULT_BENCHMARK_PATH)
            return pd.DataFrame(columns=[self.weather_col, self.duration_col])

        if isinstance(data, (str, Path)):
            path_obj = Path(data)
            if not path_obj.exists():
                raise FileNotFoundError(f"Provided dataset file not found: {data}")
            return pd.read_csv(path_obj)

        if isinstance(data, pd.DataFrame):
            return data.copy()

        raise TypeError(f"Unsupported data source type: {type(data)}. Expected DataFrame, str, or Path.")

    def _clean_and_prepare(self, raw_df: pd.DataFrame) -> Tuple[pd.DataFrame, int, int]:
        """
        Sanitizes data:
        1. Ensures weather column exists and maps null/empty values to 'Unknown'.
        2. Filters out null or negative outage durations and counts exclusions.
        """
        if raw_df.empty:
            empty_df = pd.DataFrame(columns=[self.weather_col, self.duration_col])
            return empty_df, 0, 0

        df = raw_df.copy()
        initial_len = len(df)

        # 1. Weather column sanitization
        missing_weather = 0
        if self.weather_col not in df.columns:
            df[self.weather_col] = UNKNOWN_CATEGORY
            missing_weather = initial_len
        else:
            null_mask = df[self.weather_col].isna() | (df[self.weather_col].astype(str).str.strip() == "")
            missing_weather = int(null_mask.sum())
            if missing_weather > 0:
                df[self.weather_col] = df[self.weather_col].fillna(UNKNOWN_CATEGORY)
                df.loc[df[self.weather_col].astype(str).str.strip() == "", self.weather_col] = UNKNOWN_CATEGORY
            df[self.weather_col] = df[self.weather_col].astype(str).str.strip()

        # 2. Duration column sanitization (positive numbers only)
        excluded_durations = 0
        if self.duration_col not in df.columns:
            # If duration column is missing, create safe NaN column
            df[self.duration_col] = np.nan
            excluded_durations = initial_len
            df = df.iloc[0:0]  # empty
        else:
            # Coerce to numeric
            df[self.duration_col] = pd.to_numeric(df[self.duration_col], errors="coerce")
            valid_duration_mask = df[self.duration_col].notna() & (df[self.duration_col] >= 0)
            excluded_durations = int((~valid_duration_mask).sum())
            df = df[valid_duration_mask].copy()

        return df, excluded_durations, missing_weather

    def _determine_baseline(self) -> str:
        """Determines the baseline weather condition."""
        if self._df.empty:
            return self.requested_baseline

        available = set(self._df[self.weather_col].unique())
        if self.requested_baseline in available:
            return self.requested_baseline
        if DEFAULT_BASELINE_WEATHER in available:
            return DEFAULT_BASELINE_WEATHER
        # Fallback to the most frequent category
        return str(self._df[self.weather_col].value_counts().index[0])

    # -------------------------------------------------------------------------
    # Descriptive Weather Metrics
    # -------------------------------------------------------------------------

    def get_condition_stats(
        self,
        condition: Optional[str] = None,
    ) -> Union[WeatherConditionStats, Dict[str, WeatherConditionStats]]:
        """
        Calculates descriptive statistics for weather conditions:
        - Record count (N)
        - Percentage of total records (%)
        - Mean duration (minutes)
        - Median duration (minutes)
        - Standard deviation (minutes)
        - 95th percentile duration (P95, minutes)

        Args:
            condition: Specific weather condition name. If None, returns all conditions.

        Returns:
            WeatherConditionStats for single condition, or Dict of all conditions.
        """
        if self._cache_condition_stats is None:
            self._compute_all_condition_stats()

        assert self._cache_condition_stats is not None

        if condition is not None:
            cond_key = condition.strip()
            if cond_key in self._cache_condition_stats:
                return self._cache_condition_stats[cond_key]
            # If condition not found in data
            return WeatherConditionStats(
                weather_condition=cond_key,
                count=0,
                percentage=0.0,
                mean_duration=0.0,
                median_duration=0.0,
                std_duration=0.0,
                p95_duration=0.0,
                is_baseline=(cond_key == self.baseline_condition),
            )

        return dict(self._cache_condition_stats)

    def _compute_all_condition_stats(self) -> None:
        """Computes and caches descriptive statistics for all weather conditions."""
        total_records = len(self._df)
        results: Dict[str, WeatherConditionStats] = {}

        if total_records == 0:
            self._cache_condition_stats = {}
            return

        unique_conditions = sorted([str(c) for c in self._df[self.weather_col].unique()])

        for cond in unique_conditions:
            cond_df = self._df[self._df[self.weather_col] == cond]
            durations = cond_df[self.duration_col].values
            cnt = len(durations)
            pct = round((float(cnt) / total_records) * 100.0, 4)

            if cnt == 0:
                stats_item = WeatherConditionStats(
                    weather_condition=cond,
                    count=0,
                    percentage=0.0,
                    mean_duration=0.0,
                    median_duration=0.0,
                    std_duration=0.0,
                    p95_duration=0.0,
                    is_baseline=(cond == self.baseline_condition),
                )
            else:
                mean_val = round(float(np.mean(durations)), 4)
                median_val = round(float(np.median(durations)), 4)
                std_val = round(float(np.std(durations, ddof=1)), 4) if cnt > 1 else 0.0
                p95_val = round(float(np.percentile(durations, 95)), 4)
                stats_item = WeatherConditionStats(
                    weather_condition=cond,
                    count=cnt,
                    percentage=pct,
                    mean_duration=mean_val,
                    median_duration=median_val,
                    std_duration=std_val,
                    p95_duration=p95_val,
                    is_baseline=(cond == self.baseline_condition),
                )
            results[cond] = stats_item

        self._cache_condition_stats = results

    # -------------------------------------------------------------------------
    # Relative Risk Analysis & Exposure Verification
    # -------------------------------------------------------------------------

    def check_weather_exposure_availability(self) -> Tuple[bool, str]:
        """
        Inspects dataset to determine if valid operational exposure denominators exist
        for weather conditions (e.g., weather duration hours or asset operating hours).

        Returns:
            Tuple of (has_valid_exposure: bool, limitation_explanation: str).
        """
        available_cols = set(self._df.columns)
        candidate_cols = [
            "Weather_Exposure_Hours",
            "Operating_Hours",
            "Exposure_Days",
            "Weather_Duration_Hours",
        ]
        found = [c for c in candidate_cols if c in available_cols]

        if found:
            return True, f"Valid weather exposure column(s) detected: {found}."

        total_rows = len(self._df)
        note = (
            f"No weather exposure denominator (e.g. total hours of Sunny vs. Storm weather) "
            f"exists in this dataset (Total records = {total_rows:,}). All records represent "
            f"outage events. Under IEEE Std 493 and standard reliability methodologies, "
            f"outage record-count ratios DO NOT represent Relative Risk (RR) or failure probability multipliers. "
            f"For example, if Storms account for 20% of outages but only 1% of annual operating hours, "
            f"the true relative risk is vastly higher than record percentages indicate. "
            f"True Relative Risk requires external exposure hours to be supplied."
        )
        return False, note

    def calculate_relative_risk(
        self,
        condition: str,
        condition_exposure: Optional[float] = None,
        baseline_exposure: Optional[float] = None,
        exposure_unit: str = "operating_hours",
    ) -> RelativeRiskResult:
        """
        Calculates the true Relative Risk (RR) multiplier for a weather condition
        relative to the baseline condition, given explicit operational exposure denominators.

        Formula:
            Rate_condition = (Failures_condition) / (Exposure_condition)
            Rate_baseline  = (Failures_baseline)  / (Exposure_baseline)
            Relative_Risk  = (Rate_condition) / (Rate_baseline)

        Args:
            condition: The evaluated weather condition (e.g., 'Storm', 'Rainy', 'High Wind').
            condition_exposure: Total operating exposure units during this weather condition.
            baseline_exposure: Total operating exposure units during the baseline condition.
            exposure_unit: Descriptive unit of exposure (e.g. 'operating_hours', 'asset_days').

        Raises:
            ValueError: If valid positive exposure denominators are not provided.
        """
        if (
            condition_exposure is None
            or condition_exposure <= 0
            or baseline_exposure is None
            or baseline_exposure <= 0
        ):
            has_exp, exp_note = self.check_weather_exposure_availability()
            raise ValueError(
                f"Cannot calculate valid Relative Risk without positive exposure denominators: {exp_note}"
            )

        cond_stats = self.get_condition_stats(condition)
        base_stats = self.get_condition_stats(self.baseline_condition)

        assert isinstance(cond_stats, WeatherConditionStats)
        assert isinstance(base_stats, WeatherConditionStats)

        n_cond = cond_stats.count
        n_base = base_stats.count

        if n_base == 0:
            raise ValueError(
                f"Baseline condition '{self.baseline_condition}' has 0 failure records; cannot compute Relative Risk."
            )

        rate_cond = float(n_cond) / float(condition_exposure)
        rate_base = float(n_base) / float(baseline_exposure)
        rr = rate_cond / rate_base

        interpretation = (
            f"Equipment failure rate under '{condition}' is {rr:.4f}x relative to "
            f"baseline '{self.baseline_condition}' ({rate_cond:.6f} vs {rate_base:.6f} "
            f"failures per {exposure_unit})."
        )

        return RelativeRiskResult(
            condition=condition,
            baseline_condition=self.baseline_condition,
            condition_failures=n_cond,
            condition_exposure=float(condition_exposure),
            baseline_failures=n_base,
            baseline_exposure=float(baseline_exposure),
            exposure_unit=exposure_unit,
            condition_failure_rate=rate_cond,
            baseline_failure_rate=rate_base,
            relative_risk=round(rr, 6),
            interpretation=interpretation,
        )

    def calculate_batch_relative_risks(
        self,
        exposures: Dict[str, float],
        exposure_unit: str = "operating_hours",
    ) -> Dict[str, RelativeRiskResult]:
        """
        Calculates Relative Risk multipliers for multiple weather conditions
        against the baseline condition using a mapping of condition -> exposure.

        Args:
            exposures: Dict mapping condition names to their operational exposure values.
                       Must include the baseline condition.
            exposure_unit: Unit string.

        Returns:
            Dict mapping condition names to RelativeRiskResult.
        """
        if self.baseline_condition not in exposures:
            raise ValueError(
                f"Baseline condition '{self.baseline_condition}' must be present in exposures dictionary."
            )

        base_exp = exposures[self.baseline_condition]
        results: Dict[str, RelativeRiskResult] = {}

        for cond, exp in exposures.items():
            if cond == self.baseline_condition:
                continue
            results[cond] = self.calculate_relative_risk(
                condition=cond,
                condition_exposure=exp,
                baseline_exposure=base_exp,
                exposure_unit=exposure_unit,
            )

        return results

    # -------------------------------------------------------------------------
    # Statistical Significance Testing (ANOVA & Mann-Whitney U)
    # -------------------------------------------------------------------------

    def run_anova(self) -> AnovaResult:
        """
        Performs One-way Analysis of Variance (ANOVA) to evaluate whether mean outage
        durations differ significantly across available weather condition groups.

        Requirements:
        - At least 2 groups with N >= 2 samples each.
        - Reports F-statistic, p-value, degrees of freedom, and Levene's variance check.
        - Threshold: alpha = self.alpha (0.05).
        - Explicitly documents that statistical significance does not imply causation.
        """
        if self._cache_anova is not None:
            return self._cache_anova

        if self._df.empty:
            empty_res = AnovaResult(
                f_statistic=0.0,
                p_value=1.0,
                is_significant=False,
                alpha=self.alpha,
                groups_evaluated=[],
                degrees_of_freedom_between=0,
                degrees_of_freedom_within=0,
                interpretation="Dataset is empty; ANOVA cannot be computed.",
                assumption_notes="No data available.",
            )
            self._cache_anova = empty_res
            return empty_res

        grouped_data: Dict[str, np.ndarray] = {}
        for cond, group in self._df.groupby(self.weather_col):
            durations = group[self.duration_col].dropna().values
            if len(durations) >= 2:
                grouped_data[str(cond)] = durations

        k = len(grouped_data)
        if k < 2:
            single_res = AnovaResult(
                f_statistic=0.0,
                p_value=1.0,
                is_significant=False,
                alpha=self.alpha,
                groups_evaluated=list(grouped_data.keys()),
                degrees_of_freedom_between=0,
                degrees_of_freedom_within=0,
                interpretation=f"Insufficient weather groups with N>=2 samples (found {k}).",
                assumption_notes="Requires at least 2 distinct weather condition groups.",
            )
            self._cache_anova = single_res
            return single_res

        groups_list = list(grouped_data.values())
        group_names = list(grouped_data.keys())

        # Compute ANOVA using scipy.stats.f_oneway
        f_stat, p_val = stats.f_oneway(*groups_list)

        total_n = sum(len(g) for g in groups_list)
        df_between = k - 1
        df_within = total_n - k

        # Check homoscedasticity assumption via Levene test
        try:
            w_stat, p_levene = stats.levene(*groups_list)
            levene_note = (
                f"Levene test for equal variances: W={w_stat:.4f}, p={p_levene:.4f}. "
                f"{'Variances appear homogeneous (p>=0.05).' if p_levene >= 0.05 else 'Variances differ significantly (p<0.05); consider non-parametric Mann-Whitney U results.'}"
            )
        except Exception as e:
            levene_note = f"Levene test could not be evaluated: {str(e)}"

        is_sig = bool(p_val < self.alpha)
        f_val = float(f_stat) if not np.isnan(f_stat) else 0.0
        p_val_clean = float(p_val) if not np.isnan(p_val) else 1.0

        if is_sig:
            interpretation = (
                f"Statistically significant difference in mean outage duration across weather groups "
                f"(F({df_between}, {df_within}) = {f_val:.4f}, p = {p_val_clean:.4e} < {self.alpha}). "
                f"Note: This reflects differing restoration times and DOES NOT prove weather causes failure."
            )
        else:
            interpretation = (
                f"No statistically significant difference in mean outage duration across weather groups "
                f"(F({df_between}, {df_within}) = {f_val:.4f}, p = {p_val_clean:.4f} >= {self.alpha}). "
                f"Restoration durations appear comparable across evaluated conditions."
            )

        assumption_notes = (
            f"{levene_note} Outage duration in grid operations is typically right-skewed; "
            f"interpret ANOVA in tandem with non-parametric Mann-Whitney U rank-sum tests."
        )

        result = AnovaResult(
            f_statistic=round(f_val, 4),
            p_value=round(p_val_clean, 6),
            is_significant=is_sig,
            alpha=self.alpha,
            groups_evaluated=group_names,
            degrees_of_freedom_between=df_between,
            degrees_of_freedom_within=df_within,
            interpretation=interpretation,
            assumption_notes=assumption_notes,
        )

        self._cache_anova = result
        return result

    def run_mann_whitney(
        self,
        condition: str,
        comparison_condition: Optional[str] = None,
        alpha_adjustment_m: Optional[int] = None,
    ) -> MannWhitneyResult:
        """
        Performs two-sided Mann-Whitney U test between two weather condition groups.
        Evaluates whether duration distribution (stochastic dominance / median) differs.

        Args:
            condition: Evaluated weather condition (e.g. 'Storm').
            comparison_condition: Comparison group (default: baseline_condition, e.g. 'Sunny').
            alpha_adjustment_m: Number of simultaneous pairwise tests m for Bonferroni correction.
                                If provided, p_adjusted = min(1.0, p * m).

        Returns:
            MannWhitneyResult container.
        """
        comp_cond = comparison_condition or self.baseline_condition

        cond_df = self._df[self._df[self.weather_col] == condition]
        comp_df = self._df[self._df[self.weather_col] == comp_cond]

        d1 = cond_df[self.duration_col].dropna().values
        d2 = comp_df[self.duration_col].dropna().values

        n1 = len(d1)
        n2 = len(d2)

        if n1 < 1 or n2 < 1:
            return MannWhitneyResult(
                condition=condition,
                baseline_condition=comp_cond,
                u_statistic=0.0,
                p_value=1.0,
                p_value_adjusted=1.0,
                is_significant=False,
                alpha=self.alpha,
                correction_method="none",
                condition_n=n1,
                baseline_n=n2,
                interpretation=f"Insufficient sample size for comparison ({condition}: N={n1}, {comp_cond}: N={n2}).",
            )

        # scipy.stats.mannwhitneyu
        try:
            u_stat, p_val = stats.mannwhitneyu(d1, d2, alternative="two-sided")
            u_val = float(u_stat)
            p_val_clean = float(p_val)
        except Exception:
            u_val = 0.0
            p_val_clean = 1.0

        # Multiple testing correction
        m = alpha_adjustment_m if (alpha_adjustment_m and alpha_adjustment_m > 1) else 1
        p_adj = min(1.0, p_val_clean * m)
        correction_method = f"Bonferroni (m={m})" if m > 1 else "None (unadjusted)"

        is_sig = bool(p_adj < self.alpha)

        if is_sig:
            interpretation = (
                f"Statistically significant difference in duration distribution between '{condition}' "
                f"and '{comp_cond}' (U = {u_val:.1f}, p_adj = {p_adj:.4e} < {self.alpha}). "
                f"Restoration durations differ systematically between these weather regimes."
            )
        else:
            interpretation = (
                f"No statistically significant difference in duration distribution between '{condition}' "
                f"and '{comp_cond}' (U = {u_val:.1f}, p_adj = {p_adj:.4f} >= {self.alpha}). "
                f"Duration distributions are statistically comparable."
            )

        return MannWhitneyResult(
            condition=condition,
            baseline_condition=comp_cond,
            u_statistic=round(u_val, 2),
            p_value=round(p_val_clean, 6),
            p_value_adjusted=round(p_adj, 6),
            is_significant=is_sig,
            alpha=self.alpha,
            correction_method=correction_method,
            condition_n=n1,
            baseline_n=n2,
            interpretation=interpretation,
        )

    def run_all_pairwise_mann_whitney(
        self,
        correction: str = "bonferroni",
    ) -> Dict[str, MannWhitneyResult]:
        """
        Runs Mann-Whitney U tests for all available non-baseline weather conditions
        against the baseline condition (Sunny), applying Bonferroni correction.

        Args:
            correction: Multiple comparison correction type ('bonferroni').

        Returns:
            Dict mapping condition name to MannWhitneyResult.
        """
        if self._cache_pairwise_mw is not None:
            return dict(self._cache_pairwise_mw)

        available_conditions = [
            str(c)
            for c in self._df[self.weather_col].unique()
            if str(c) != self.baseline_condition
        ]
        available_conditions.sort()

        m = len(available_conditions)
        results: Dict[str, MannWhitneyResult] = {}

        for cond in available_conditions:
            adj_m = m if correction.lower() == "bonferroni" else 1
            res = self.run_mann_whitney(
                condition=cond,
                comparison_condition=self.baseline_condition,
                alpha_adjustment_m=adj_m,
            )
            results[cond] = res

        self._cache_pairwise_mw = results
        return results

    # -------------------------------------------------------------------------
    # Comprehensive Summary & Precomputation
    # -------------------------------------------------------------------------

    def get_summary(self) -> WeatherImpactSummary:
        """
        Returns a complete high-level summary of weather impacts on outage durations,
        relative risk feasibility, and statistical significance tests.
        """
        if self._cached_summary is not None:
            return self._cached_summary

        total_records = len(self._df)
        conditions_found = sorted([str(c) for c in self._df[self.weather_col].unique()])

        cond_metrics = self.get_condition_stats()
        assert isinstance(cond_metrics, dict)

        anova_res = self.run_anova()
        pairwise_mw = self.run_all_pairwise_mann_whitney()

        has_exp, exp_note = self.check_weather_exposure_availability()

        summary = WeatherImpactSummary(
            total_records=total_records,
            baseline_condition=self.baseline_condition,
            weather_conditions_found=conditions_found,
            condition_metrics=cond_metrics,
            anova_result=anova_res,
            pairwise_mann_whitney=pairwise_mw,
            has_valid_exposure_data=has_exp,
            exposure_limitation_note=exp_note,
            excluded_invalid_durations=self.excluded_invalid_durations,
            missing_weather_count=self.missing_weather_count,
        )

        self._cached_summary = summary
        return summary

    def precompute_all(self) -> None:
        """
        Precomputes all descriptive statistics, ANOVA, pairwise Mann-Whitney U tests,
        and summary into memory for sub-millisecond API response latency.
        """
        self.get_condition_stats()
        self.run_anova()
        self.run_all_pairwise_mann_whitney()
        self.get_summary()

    @property
    def dataframe(self) -> pd.DataFrame:
        """Returns a copy of the cleaned working DataFrame."""
        return self._df.copy()

    @property
    def total_records(self) -> int:
        """Total number of valid records analyzed."""
        return len(self._df)

    @property
    def weather_conditions(self) -> List[str]:
        """List of available weather conditions in the dataset."""
        return sorted([str(c) for c in self._df[self.weather_col].unique()])

