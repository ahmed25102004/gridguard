"""
GridGuard AI - Models Package
Student 3: AI Engineer 1 (Tabular ML & Grid Diagnostics)
"""

try:
    from .baseline_regressors import (
        build_baseline_ridge,
        build_baseline_random_forest,
        build_full_regression_pipeline,
        train_baseline_suite,
        load_model_artifacts,
        DEFAULT_ARTIFACTS_DIR,
    )
except ImportError:
    build_baseline_ridge = None
    build_baseline_random_forest = None
    build_full_regression_pipeline = None
    train_baseline_suite = None
    load_model_artifacts = None
    DEFAULT_ARTIFACTS_DIR = None

from .anomaly_detector import (
    ANOMALY_FEATURES,
    AnomalyDetectionResult,
    AnomalyType,
    CalibrationReport,
    DEFAULT_MODEL_ARTIFACT_PATH,
    IsolationForestAnomalyDetector,
    TelemetryPoint,
    generate_normal_telemetry,
    generate_synthetic_fault_dataset,
    get_anomaly_detector,
)
from .mttr_calculator import (
    MTTRCalculator,
    DescriptiveStats,
    AGE_LESS_THAN_5,
    AGE_5_TO_15,
    AGE_MORE_THAN_15,
    AGE_UNKNOWN,
)

from .outage_stats import (
    FailureDistributionEngine,
    DistributionItem,
    GroupDistribution,
    FailureRateResult,
    DatasetDistributionSummary,
    WeatherImpactEngine,
    WeatherConditionStats,
    RelativeRiskResult,
    MannWhitneyResult,
    AnovaResult,
    WeatherImpactSummary,
    DEFAULT_ASSET_TYPE_COL,
    DEFAULT_MANUFACTURER_COL,
    DEFAULT_SEVERITY_COL,
    DEFAULT_CAUSE_COL,
    DEFAULT_WEATHER_COL,
    DEFAULT_DURATION_COL,
    DEFAULT_BASELINE_WEATHER,
    UNKNOWN_CATEGORY,
)

__all__ = [
    "build_baseline_ridge",
    "build_baseline_random_forest",
    "build_full_regression_pipeline",
    "train_baseline_suite",
    "load_model_artifacts",
    "DEFAULT_ARTIFACTS_DIR",
    "MTTRCalculator",
    "DescriptiveStats",
    "AGE_LESS_THAN_5",
    "AGE_5_TO_15",
    "AGE_MORE_THAN_15",
    "AGE_UNKNOWN",
    "FailureDistributionEngine",
    "DistributionItem",
    "GroupDistribution",
    "FailureRateResult",
    "DatasetDistributionSummary",
    "WeatherImpactEngine",
    "WeatherConditionStats",
    "RelativeRiskResult",
    "MannWhitneyResult",
    "AnovaResult",
    "WeatherImpactSummary",
    "DEFAULT_ASSET_TYPE_COL",
    "DEFAULT_MANUFACTURER_COL",
    "DEFAULT_SEVERITY_COL",
    "DEFAULT_CAUSE_COL",
    "DEFAULT_WEATHER_COL",
    "DEFAULT_DURATION_COL",
    "DEFAULT_BASELINE_WEATHER",
    "UNKNOWN_CATEGORY",
    "ANOMALY_FEATURES",
    "AnomalyDetectionResult",
    "AnomalyType",
    "CalibrationReport",
    "DEFAULT_MODEL_ARTIFACT_PATH",
    "IsolationForestAnomalyDetector",
    "TelemetryPoint",
    "generate_normal_telemetry",
    "generate_synthetic_fault_dataset",
    "get_anomaly_detector",
]
