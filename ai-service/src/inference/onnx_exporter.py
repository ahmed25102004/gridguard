"""
GridGuard AI - Tabular ML ONNX Exporter & Numerical Parity Verifier
Student 3: AI Engineer 1 (Tabular ML & Grid Diagnostics)
Lane 2: AI Service (Tabular ML)

Trains LightGBM and Scikit-learn Gradient Boosting failure-risk regressors on the
50,000-record Smart Grid Asset Management dataset, exports both models to optimized
ONNX graphs, serializes a pre-compiled NumPy preprocessor specification, and verifies
strict numerical parity (< 1e-5 max absolute difference) against ONNX Runtime.
"""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import onnx
import onnxruntime as ort
import pandas as pd
from lightgbm import LGBMRegressor
from onnxmltools import convert_lightgbm
from onnxmltools.convert.common.data_types import FloatTensorType as OnnxMlFloatTensorType
from skl2onnx import convert_sklearn
from skl2onnx.common.data_types import FloatTensorType as SklFloatTensorType
from sklearn.ensemble import GradientBoostingRegressor
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.pipeline import Pipeline

from ..features.feature_builder import (
    TARGET_COL,
    build_feature_pipeline,
    get_feature_column_specs,
    prepare_training_data,
)
from ..features.transformers import DEFAULT_WEATHER_WEIGHTS

logger = logging.getLogger(__name__)

# Default artifact directory: ai-service/data/artifacts/onnx
_AI_SERVICE_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ONNX_DIR = _AI_SERVICE_ROOT / "data" / "artifacts" / "onnx"

LIGHTGBM_ONNX_FILENAME = "lightgbm_failure_risk.onnx"
GBR_ONNX_FILENAME = "gbr_failure_risk.onnx"
PREPROCESSOR_SPEC_FILENAME = "compiled_preprocessor.json"

DEFAULT_PARITY_TOLERANCE = 1e-5


@dataclass
class ParityReport:
    """Numerical parity verification result between native estimator and ONNX Runtime."""

    model_name: str
    sample_count: int
    max_abs_diff: float
    mean_abs_diff: float
    tolerance: float
    passed: bool


@dataclass
class OnnxExportResult:
    """Summary of exported ONNX artifacts, evaluation metrics, and parity verification."""

    output_dir: str
    lightgbm_onnx_path: str
    gbr_onnx_path: str
    preprocessor_spec_path: str
    num_features: int
    training_rows: int
    test_rows: int
    export_duration_sec: float
    parity_reports: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    evaluation_metrics: Dict[str, Dict[str, float]] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _generate_synthetic_grid_dataset(n_rows: int = 3000, random_state: int = 42) -> pd.DataFrame:
    """Deterministic synthetic fallback dataset if raw CSV is unavailable in CI."""
    rng = np.random.default_rng(random_state)
    asset_types = ["Transformer", "Circuit Breaker", "Feeder", "Switchgear", "Busbar"]
    manufacturers = ["ABB", "Siemens", "GE", "Schneider Electric", "Hitachi"]
    weathers = list(DEFAULT_WEATHER_WEIGHTS.keys())
    regions = ["North", "South", "East", "West", "Central"]
    cities = ["Cairo", "Alexandria", "Giza", "Aswan", "Mansoura"]
    risk_tiers = ["Low", "Medium", "High", "Critical"]

    capacity = rng.uniform(500.0, 50000.0, size=n_rows)
    temperature = rng.uniform(25.0, 105.0, size=n_rows)
    load_pct = rng.uniform(15.0, 115.0, size=n_rows)
    maint_cost = rng.uniform(500.0, 25000.0, size=n_rows)
    install_year = rng.integers(1985, 2025, size=n_rows)
    health_score = np.clip(
        100.0 - 0.45 * (temperature - 25.0) - 0.35 * (load_pct - 20.0) + rng.normal(0, 4.0, n_rows),
        5.0,
        100.0,
    )
    failure_prob = np.clip(
        0.05
        + 0.005 * (temperature - 30.0)
        + 0.004 * (load_pct - 30.0)
        + 0.004 * (100.0 - health_score)
        + rng.normal(0, 0.03, n_rows),
        0.0,
        1.0,
    )

    return pd.DataFrame(
        {
            "Asset_ID": [f"SYNTH_{i:05d}" for i in range(n_rows)],
            "Asset_Type": rng.choice(asset_types, size=n_rows),
            "Installation_Year": install_year,
            "Manufacturer": rng.choice(manufacturers, size=n_rows),
            "Capacity_kVA": capacity,
            "Health_Score": health_score,
            "Failure_Risk": rng.choice(risk_tiers, size=n_rows),
            "Temperature": temperature,
            "Load_Percentage": load_pct,
            "Weather_Condition": rng.choice(weathers, size=n_rows),
            "Region": rng.choice(regions, size=n_rows),
            "City": rng.choice(cities, size=n_rows),
            "Maintenance_Cost": maint_cost,
            "Last_Maintenance": "2024-06-15",
            "Outage_ID": None,
            "Outage_Date": None,
            "Outage_Duration_Minutes": 0.0,
            "Outage_Cause": None,
            "Customers_Affected": 0,
            TARGET_COL: failure_prob,
            "Maintenance_Required": (failure_prob > 0.5).astype(int),
            "Predicted_Outage": (failure_prob > 0.65).astype(int),
        }
    )


def extract_compiled_preprocessor_spec(
    fitted_pipeline: Pipeline,
    include_health_score: bool = True,
    include_interaction_features: bool = True,
) -> Dict[str, Any]:
    """
    Extract raw NumPy-ready imputer defaults, StandardScaler parameters, and
    OneHotEncoder category tables from a fitted scikit-learn feature pipeline.
    This eliminates pandas DataFrame overhead during low-latency inference.
    """
    col_specs = get_feature_column_specs(
        include_health_score=include_health_score,
        include_interaction_features=include_interaction_features,
    )
    preprocessor = fitted_pipeline.named_steps["preprocessor"]

    num_pipe = preprocessor.named_transformers_["num"]
    cat_pipe = preprocessor.named_transformers_["cat"]

    num_imputer = num_pipe.named_steps["imputer"]
    num_scaler = num_pipe.named_steps["scaler"]
    cat_imputer = cat_pipe.named_steps["imputer"]
    cat_ohe = cat_pipe.named_steps["ohe"]

    numerical_cols: List[str] = list(col_specs["numerical"])
    categorical_cols: List[str] = list(col_specs["categorical"])

    numeric_medians = {
        col: float(val) for col, val in zip(numerical_cols, num_imputer.statistics_)
    }
    scaler_means = [float(v) for v in num_scaler.mean_]
    scaler_scales = [
        float(v) if abs(float(v)) > 1e-12 else 1.0 for v in num_scaler.scale_
    ]

    categorical_modes = {
        col: str(val) for col, val in zip(categorical_cols, cat_imputer.statistics_)
    }
    ohe_categories = {
        col: [str(cat) for cat in cats.tolist()]
        for col, cats in zip(categorical_cols, cat_ohe.categories_)
    }

    total_ohe_dims = sum(len(v) for v in ohe_categories.values())
    num_features = len(numerical_cols) + total_ohe_dims

    return {
        "schema_version": "1.0.0",
        "numerical_columns": numerical_cols,
        "categorical_columns": categorical_cols,
        "numeric_medians": numeric_medians,
        "scaler_means": scaler_means,
        "scaler_scales": scaler_scales,
        "categorical_modes": categorical_modes,
        "ohe_categories": ohe_categories,
        "weather_weights": dict(DEFAULT_WEATHER_WEIGHTS),
        "default_ambient_max": 50.0,
        "default_weather_fallback": 1.5,
        "epsilon": 1e-5,
        "num_features": int(num_features),
    }


def verify_onnx_parity(
    native_model: Any,
    onnx_path: str | Path,
    X_sample: np.ndarray,
    model_name: str = "model",
    tolerance: float = DEFAULT_PARITY_TOLERANCE,
) -> ParityReport:
    """
    Compare native LightGBM / Scikit-learn predictions against ONNX Runtime
    predictions on identical float32 feature matrices.
    """
    X_f32 = np.ascontiguousarray(X_sample, dtype=np.float32)

    native_preds = np.asarray(native_model.predict(X_f32), dtype=np.float64).reshape(-1)

    sess_opts = ort.SessionOptions()
    sess_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    sess_opts.intra_op_num_threads = max(1, min(4, os.cpu_count() or 2))
    sess_opts.inter_op_num_threads = 1

    session = ort.InferenceSession(
        str(onnx_path),
        sess_options=sess_opts,
        providers=["CPUExecutionProvider"],
    )
    input_name = session.get_inputs()[0].name
    ort_out = session.run(None, {input_name: X_f32})[0]
    onnx_preds = np.asarray(ort_out, dtype=np.float64).reshape(-1)

    diffs = np.abs(native_preds - onnx_preds)
    max_diff = float(np.max(diffs)) if diffs.size else 0.0
    mean_diff = float(np.mean(diffs)) if diffs.size else 0.0
    passed = bool(max_diff < tolerance)

    return ParityReport(
        model_name=model_name,
        sample_count=int(X_f32.shape[0]),
        max_abs_diff=max_diff,
        mean_abs_diff=mean_diff,
        tolerance=float(tolerance),
        passed=passed,
    )


def _evaluate_regressor(y_true: np.ndarray, y_pred: np.ndarray) -> Dict[str, float]:
    y_true_arr = np.asarray(y_true, dtype=np.float64)
    y_pred_arr = np.asarray(y_pred, dtype=np.float64)
    return {
        "r2": round(float(r2_score(y_true_arr, y_pred_arr)), 6),
        "mae": round(float(mean_absolute_error(y_true_arr, y_pred_arr)), 6),
        "rmse": round(float(np.sqrt(mean_squared_error(y_true_arr, y_pred_arr))), 6),
    }


def export_tabular_models_to_onnx(
    output_dir: Optional[str | Path] = None,
    dataset_path: Optional[str] = None,
    max_rows: Optional[int] = None,
    parity_sample_size: int = 500,
    parity_tolerance: float = DEFAULT_PARITY_TOLERANCE,
    random_state: int = 42,
) -> Tuple[OnnxExportResult, Dict[str, Any], np.ndarray]:
    """
    Train LightGBM and Scikit-learn Gradient Boosting regressors, export both
    to ONNX format, serialize compiled preprocessor metadata, and assert
    numerical parity (< 1e-5) against ONNX Runtime.

    Returns:
        (export_result, native_models_dict, X_test_f32_sample)
    """
    t0 = time.perf_counter()
    target_dir = Path(output_dir) if output_dir else DEFAULT_ONNX_DIR
    target_dir.mkdir(parents=True, exist_ok=True)

    # 1. Load dataset with deterministic synthetic fallback
    try:
        X_train_df, X_test_df, y_train_s, y_test_s = prepare_training_data(
            file_path=dataset_path,
            test_size=0.2,
            random_state=random_state,
        )
    except FileNotFoundError:
        logger.warning("Raw CSV dataset not found; using deterministic synthetic grid dataset.")
        synth_df = _generate_synthetic_grid_dataset(n_rows=3000, random_state=random_state)
        split_idx = int(len(synth_df) * 0.8)
        X_all = synth_df.drop(columns=[TARGET_COL])
        y_all = synth_df[TARGET_COL].astype(float)
        X_train_df, X_test_df = X_all.iloc[:split_idx], X_all.iloc[split_idx:]
        y_train_s, y_test_s = y_all.iloc[:split_idx], y_all.iloc[split_idx:]

    if max_rows is not None and max_rows > 0:
        train_cap = max(200, int(max_rows * 0.8))
        test_cap = max(50, int(max_rows * 0.2))
        X_train_df = X_train_df.iloc[:train_cap]
        y_train_s = y_train_s.iloc[:train_cap]
        X_test_df = X_test_df.iloc[:test_cap]
        y_test_s = y_test_s.iloc[:test_cap]

    # 2. Fit leakage-free preprocessing pipeline & cast to contiguous float32
    pipeline = build_feature_pipeline(
        include_health_score=True,
        include_interaction_features=True,
        robust_scaling=False,
    )
    X_train_f32 = np.ascontiguousarray(pipeline.fit_transform(X_train_df), dtype=np.float32)
    X_test_f32 = np.ascontiguousarray(pipeline.transform(X_test_df), dtype=np.float32)
    y_train = np.asarray(y_train_s, dtype=np.float32)
    y_test = np.asarray(y_test_s, dtype=np.float32)

    n_features = int(X_train_f32.shape[1])

    # 3. Train LightGBM Regressor (float32-aligned for exact ONNX tree split parity)
    lgbm_model = LGBMRegressor(
        n_estimators=120,
        max_depth=6,
        num_leaves=31,
        learning_rate=0.06,
        subsample=0.85,
        colsample_bytree=0.85,
        random_state=random_state,
        n_jobs=max(1, min(4, os.cpu_count() or 2)),
        verbose=-1,
    )
    lgbm_model.fit(X_train_f32, y_train)

    # 4. Train Scikit-learn Gradient Boosting Regressor
    gbr_model = GradientBoostingRegressor(
        n_estimators=100,
        max_depth=4,
        learning_rate=0.08,
        subsample=0.85,
        random_state=random_state,
    )
    gbr_model.fit(X_train_f32, y_train)

    # 5. Export LightGBM -> ONNX via onnxmltools
    lgbm_onnx_path = target_dir / LIGHTGBM_ONNX_FILENAME
    lgbm_onnx = convert_lightgbm(
        lgbm_model,
        name="gridguard_lightgbm_failure_risk",
        initial_types=[("float_input", OnnxMlFloatTensorType([None, n_features]))],
        target_opset=15,
    )
    onnx.checker.check_model(lgbm_onnx)
    onnx.save_model(lgbm_onnx, str(lgbm_onnx_path))

    # 6. Export Gradient Boosting -> ONNX via skl2onnx
    gbr_onnx_path = target_dir / GBR_ONNX_FILENAME
    gbr_onnx = convert_sklearn(
        gbr_model,
        name="gridguard_gbr_failure_risk",
        initial_types=[("float_input", SklFloatTensorType([None, n_features]))],
        target_opset={"": 15, "ai.onnx.ml": 3},
    )
    onnx.checker.check_model(gbr_onnx)
    onnx.save_model(gbr_onnx, str(gbr_onnx_path))

    # 7. Verify strict numerical parity (< 1e-5)
    n_parity = min(parity_sample_size, X_test_f32.shape[0])
    X_parity = X_test_f32[:n_parity]

    lgbm_parity = verify_onnx_parity(
        native_model=lgbm_model,
        onnx_path=lgbm_onnx_path,
        X_sample=X_parity,
        model_name="lightgbm",
        tolerance=parity_tolerance,
    )
    gbr_parity = verify_onnx_parity(
        native_model=gbr_model,
        onnx_path=gbr_onnx_path,
        X_sample=X_parity,
        model_name="gradient_boosting",
        tolerance=parity_tolerance,
    )

    if not lgbm_parity.passed:
        raise ValueError(
            f"LightGBM ONNX parity check failed: max_abs_diff={lgbm_parity.max_abs_diff:.2e} >= {parity_tolerance:.2e}"
        )
    if not gbr_parity.passed:
        raise ValueError(
            f"GradientBoosting ONNX parity check failed: max_abs_diff={gbr_parity.max_abs_diff:.2e} >= {parity_tolerance:.2e}"
        )

    # 8. Evaluate regression metrics on held-out test set
    eval_metrics = {
        "lightgbm": _evaluate_regressor(y_test, lgbm_model.predict(X_test_f32)),
        "gradient_boosting": _evaluate_regressor(y_test, gbr_model.predict(X_test_f32)),
    }

    # 9. Persist pre-compiled preprocessor spec + parity metadata
    spec = extract_compiled_preprocessor_spec(pipeline)
    spec["parity_reports"] = {
        "lightgbm": asdict(lgbm_parity),
        "gradient_boosting": asdict(gbr_parity),
    }
    spec["evaluation_metrics"] = eval_metrics

    spec_path = target_dir / PREPROCESSOR_SPEC_FILENAME
    with open(spec_path, "w", encoding="utf-8") as fh:
        json.dump(spec, fh, indent=2)

    elapsed = round(time.perf_counter() - t0, 3)
    result = OnnxExportResult(
        output_dir=str(target_dir),
        lightgbm_onnx_path=str(lgbm_onnx_path),
        gbr_onnx_path=str(gbr_onnx_path),
        preprocessor_spec_path=str(spec_path),
        num_features=n_features,
        training_rows=int(X_train_f32.shape[0]),
        test_rows=int(X_test_f32.shape[0]),
        export_duration_sec=elapsed,
        parity_reports=spec["parity_reports"],
        evaluation_metrics=eval_metrics,
    )

    logger.info(
        "Exported ONNX tabular models in %.2fs | features=%d | LGBM diff=%.2e | GBR diff=%.2e",
        elapsed,
        n_features,
        lgbm_parity.max_abs_diff,
        gbr_parity.max_abs_diff,
    )

    native_models = {
        "lightgbm": lgbm_model,
        "gradient_boosting": gbr_model,
        "pipeline": pipeline,
    }
    return result, native_models, X_parity


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    export_res, _, _ = export_tabular_models_to_onnx()
    print(json.dumps(export_res.to_dict(), indent=2))
