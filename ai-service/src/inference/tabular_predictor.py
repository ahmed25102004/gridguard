"""
GridGuard AI - Low-Latency ONNX Runtime Tabular Predictor & Batch Worker
Student 3: AI Engineer 1 (Tabular ML & Grid Diagnostics)
Lane 2: AI Service (Tabular ML)

Provides:
  1. CompiledTabularPreprocessor: pure-NumPy float32 feature vectorizer with
     pre-compiled median/mode imputer defaults (zero pandas overhead, zero 500s
     on missing sensor values).
  2. OnnxTabularPredictor: multithreaded ONNX Runtime inference session manager
     delivering sub-10ms single-asset latency and <150MB memory footprint.
  3. BatchInferenceWorker: vectorized batch inference engine processing 1,000+
     grid assets in well under 500ms.
"""

from __future__ import annotations

import json
import logging
import math
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

import numpy as np
import onnxruntime as ort
import psutil

from ..schemas.prediction_payload import (
    REQUIRED_22_ATTRIBUTES,
    AssetFeaturePayload,
    AssetRiskPrediction,
    BatchPredictionResponse,
    InferenceStatusResponse,
    ModelChoice,
    RiskLevel,
    SinglePredictionResponse,
)
from .onnx_exporter import (
    DEFAULT_ONNX_DIR,
    GBR_ONNX_FILENAME,
    LIGHTGBM_ONNX_FILENAME,
    PREPROCESSOR_SPEC_FILENAME,
    export_tabular_models_to_onnx,
)

logger = logging.getLogger(__name__)


def classify_failure_risk(probability: float) -> RiskLevel:
    """Map calibrated failure probability [0.0, 1.0] to operational risk tier."""
    if probability >= 0.75:
        return "Critical"
    if probability >= 0.50:
        return "High"
    if probability >= 0.25:
        return "Medium"
    return "Low"


def _is_missing_numeric(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, bool):
        return False
    try:
        fval = float(value)
        return math.isnan(fval) or math.isinf(fval)
    except (TypeError, ValueError):
        return True


def _normalize_categorical(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None
    text = str(value).strip()
    if not text or text.lower() == "nan":
        return None
    return text


class CompiledTabularPreprocessor:
    """
    Zero-pandas, pre-compiled NumPy float32 preprocessor extracted directly
    from the fitted scikit-learn ColumnTransformer pipeline.

    Guarantees:
      - Sub-millisecond single-record vectorization.
      - Safe median/mode imputation for missing sensor telemetry without 500 errors.
      - Exact float32 numerical alignment with training-time preprocessing.
    """

    def __init__(self, spec: Dict[str, Any]) -> None:
        self.spec = spec
        self.numerical_columns: List[str] = list(spec["numerical_columns"])
        self.categorical_columns: List[str] = list(spec["categorical_columns"])
        self.numeric_medians: Dict[str, float] = {
            k: float(v) for k, v in spec["numeric_medians"].items()
        }
        self.categorical_modes: Dict[str, str] = {
            k: str(v) for k, v in spec["categorical_modes"].items()
        }
        self.weather_weights: Dict[str, float] = {
            k: float(v) for k, v in spec["weather_weights"].items()
        }
        self.default_ambient_max: float = float(spec.get("default_ambient_max", 50.0))
        self.default_weather_fallback: float = float(spec.get("default_weather_fallback", 1.5))
        self.epsilon: float = float(spec.get("epsilon", 1e-5))

        self.n_num: int = len(self.numerical_columns)
        self.num_features: int = int(spec["num_features"])

        self._scaler_means = np.asarray(spec["scaler_means"], dtype=np.float32)
        scales = np.asarray(spec["scaler_scales"], dtype=np.float32)
        scales = np.where(np.abs(scales) < 1e-12, 1.0, scales)
        self._scaler_inv_scales = (1.0 / scales).astype(np.float32)

        # Precompute OHE category -> global column index lookup tables
        self._ohe_tables: List[Tuple[str, str, Dict[str, int]]] = []
        offset = self.n_num
        ohe_cats: Dict[str, List[str]] = spec["ohe_categories"]
        for col in self.categorical_columns:
            cats = ohe_cats[col]
            col_map = {str(cat): offset + idx for idx, cat in enumerate(cats)}
            self._ohe_tables.append((col, self.categorical_modes[col], col_map))
            offset += len(cats)

        if offset != self.num_features:
            raise ValueError(
                f"Compiled preprocessor dimension mismatch: expected {self.num_features}, got {offset}"
            )

        # Fast index lookup for numerical columns
        self._num_col_idx: Dict[str, int] = {
            col: idx for idx, col in enumerate(self.numerical_columns)
        }
        self._base_num_cols: List[Tuple[str, int, float]] = [
            (col, idx, self.numeric_medians[col])
            for idx, col in enumerate(self.numerical_columns)
            if col not in ("Load_Ratio", "Thermal_Stress", "Weather_Risk_Weight")
        ]

    @classmethod
    def from_json(cls, spec_path: str | Path) -> "CompiledTabularPreprocessor":
        with open(spec_path, "r", encoding="utf-8") as fh:
            spec = json.load(fh)
        return cls(spec)

    def _populate_row(
        self,
        matrix: np.ndarray,
        row_idx: int,
        record: Dict[str, Any],
    ) -> List[str]:
        imputed: List[str] = []

        # 1. Base numerical attributes with pre-compiled median imputation
        base_vals: Dict[str, float] = {}
        for col, col_idx, median_val in self._base_num_cols:
            raw = record.get(col)
            if _is_missing_numeric(raw):
                val = median_val
                imputed.append(col)
            else:
                val = float(raw)
            base_vals[col] = val
            matrix[row_idx, col_idx] = val

        # 2. Interaction features (Load_Ratio, Thermal_Stress, Weather_Risk_Weight)
        if "Load_Ratio" in self._num_col_idx:
            cap = base_vals.get("Capacity_kVA", self.numeric_medians.get("Capacity_kVA", 1000.0))
            load_pct = base_vals.get("Load_Percentage", self.numeric_medians.get("Load_Percentage", 50.0))
            cap_safe = cap if abs(cap) >= self.epsilon else self.epsilon
            matrix[row_idx, self._num_col_idx["Load_Ratio"]] = load_pct / cap_safe

        if "Thermal_Stress" in self._num_col_idx:
            temp = base_vals.get("Temperature", self.numeric_medians.get("Temperature", 50.0))
            ambient_safe = (
                self.default_ambient_max
                if abs(self.default_ambient_max) >= self.epsilon
                else self.epsilon
            )
            matrix[row_idx, self._num_col_idx["Thermal_Stress"]] = temp / ambient_safe

        if "Weather_Risk_Weight" in self._num_col_idx:
            raw_weather = _normalize_categorical(record.get("Weather_Condition"))
            if raw_weather is None:
                weather_weight = self.default_weather_fallback
            else:
                weather_weight = self.weather_weights.get(
                    raw_weather, self.default_weather_fallback
                )
            matrix[row_idx, self._num_col_idx["Weather_Risk_Weight"]] = weather_weight

        # 3. Categorical attributes with pre-compiled mode imputation + OHE lookup
        for col, mode_val, col_map in self._ohe_tables:
            raw_cat = _normalize_categorical(record.get(col))
            if raw_cat is None:
                cat_val = mode_val
                imputed.append(col)
            else:
                cat_val = raw_cat
            ohe_idx = col_map.get(cat_val)
            if ohe_idx is not None:
                matrix[row_idx, ohe_idx] = 1.0

        return imputed

    def transform_one(self, record: Dict[str, Any]) -> Tuple[np.ndarray, List[str]]:
        """Vectorize a single 22-attribute asset record into a (1, F) float32 array."""
        matrix = np.zeros((1, self.num_features), dtype=np.float32)
        imputed = self._populate_row(matrix, 0, record)
        matrix[0, : self.n_num] = (
            matrix[0, : self.n_num] - self._scaler_means
        ) * self._scaler_inv_scales
        return matrix, imputed

    def transform_batch(
        self, records: Sequence[Dict[str, Any]]
    ) -> Tuple[np.ndarray, List[List[str]]]:
        """Vectorize a batch of asset records into a contiguous (N, F) float32 array."""
        n = len(records)
        matrix = np.zeros((n, self.num_features), dtype=np.float32)
        imputed_all: List[List[str]] = []
        for idx, rec in enumerate(records):
            imputed_all.append(self._populate_row(matrix, idx, rec))
        matrix[:, : self.n_num] = (
            matrix[:, : self.n_num] - self._scaler_means
        ) * self._scaler_inv_scales
        return matrix, imputed_all


class OnnxTabularPredictor:
    """
    Low-latency ONNX Runtime predictor hosting optimized LightGBM and
    Gradient Boosting failure-risk models with CPU multithreading.
    """

    def __init__(
        self,
        artifact_dir: Optional[str | Path] = None,
        intra_op_num_threads: Optional[int] = None,
        inter_op_num_threads: int = 1,
        auto_export_if_missing: bool = True,
    ) -> None:
        self.artifact_dir = Path(artifact_dir) if artifact_dir else DEFAULT_ONNX_DIR
        self.intra_op_num_threads = (
            intra_op_num_threads
            if intra_op_num_threads is not None
            else max(1, min(4, os.cpu_count() or 2))
        )
        self.inter_op_num_threads = max(1, int(inter_op_num_threads))

        lgbm_path = self.artifact_dir / LIGHTGBM_ONNX_FILENAME
        gbr_path = self.artifact_dir / GBR_ONNX_FILENAME
        spec_path = self.artifact_dir / PREPROCESSOR_SPEC_FILENAME

        if auto_export_if_missing and not (
            lgbm_path.is_file() and gbr_path.is_file() and spec_path.is_file()
        ):
            logger.info("ONNX tabular artifacts missing in %s; exporting now...", self.artifact_dir)
            export_tabular_models_to_onnx(output_dir=self.artifact_dir)

        process = psutil.Process(os.getpid())
        rss_before = process.memory_info().rss

        self.preprocessor = CompiledTabularPreprocessor.from_json(spec_path)
        self._sessions: Dict[str, ort.InferenceSession] = {}
        self._input_names: Dict[str, str] = {}
        self._swap_lock = threading.RLock()

        sess_opts = ort.SessionOptions()
        sess_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        sess_opts.intra_op_num_threads = self.intra_op_num_threads
        sess_opts.inter_op_num_threads = self.inter_op_num_threads
        sess_opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        sess_opts.enable_mem_pattern = True
        sess_opts.enable_cpu_mem_arena = True

        for name, model_path in (
            ("lightgbm", lgbm_path),
            ("gradient_boosting", gbr_path),
        ):
            session = ort.InferenceSession(
                str(model_path),
                sess_options=sess_opts,
                providers=["CPUExecutionProvider"],
            )
            self._sessions[name] = session
            self._input_names[name] = session.get_inputs()[0].name

        # Warm up both sessions with a zero vector so first live call is sub-10ms
        dummy = np.zeros((1, self.preprocessor.num_features), dtype=np.float32)
        for name, session in self._sessions.items():
            session.run(None, {self._input_names[name]: dummy})

        rss_after = process.memory_info().rss
        self.session_memory_mb: float = round(
            max(0.0, (rss_after - rss_before) / (1024.0 * 1024.0)), 3
        )

    def hot_reload(self, artifact_dir: str | Path) -> None:
        """
        Atomically load and warm up new ONNX Runtime sessions off-lock, then swap
        references under `_swap_lock` so concurrent live inference calls observe
        zero downtime and no latency spikes.
        """
        new_dir = Path(artifact_dir)
        lgbm_path = new_dir / LIGHTGBM_ONNX_FILENAME
        gbr_path = new_dir / GBR_ONNX_FILENAME
        spec_path = new_dir / PREPROCESSOR_SPEC_FILENAME

        if not (lgbm_path.is_file() and gbr_path.is_file() and spec_path.is_file()):
            raise FileNotFoundError(
                f"Incomplete ONNX artifact bundle in '{new_dir}' for hot reload."
            )

        new_preprocessor = CompiledTabularPreprocessor.from_json(spec_path)
        sess_opts = ort.SessionOptions()
        sess_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        sess_opts.intra_op_num_threads = self.intra_op_num_threads
        sess_opts.inter_op_num_threads = self.inter_op_num_threads
        sess_opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        sess_opts.enable_mem_pattern = True
        sess_opts.enable_cpu_mem_arena = True

        new_sessions: Dict[str, ort.InferenceSession] = {}
        new_input_names: Dict[str, str] = {}
        for name, model_path in (
            ("lightgbm", lgbm_path),
            ("gradient_boosting", gbr_path),
        ):
            session = ort.InferenceSession(
                str(model_path),
                sess_options=sess_opts,
                providers=["CPUExecutionProvider"],
            )
            new_sessions[name] = session
            new_input_names[name] = session.get_inputs()[0].name

        dummy = np.zeros((1, new_preprocessor.num_features), dtype=np.float32)
        for name, session in new_sessions.items():
            session.run(None, {new_input_names[name]: dummy})

        with self._swap_lock:
            self.artifact_dir = new_dir
            self.preprocessor = new_preprocessor
            self._sessions = new_sessions
            self._input_names = new_input_names

        logger.info("Hot-reloaded ONNX tabular sessions atomically from %s", new_dir)

    @property
    def loaded_models(self) -> List[str]:
        return list(self._sessions.keys())

    def predict_matrix(
        self,
        X_f32: np.ndarray,
        model_name: ModelChoice = "lightgbm",
    ) -> np.ndarray:
        """Run raw float32 matrix inference through ONNX Runtime."""
        X_contig = np.ascontiguousarray(X_f32, dtype=np.float32)
        if model_name == "ensemble":
            p_lgbm = self._run_session("lightgbm", X_contig)
            p_gbr = self._run_session("gradient_boosting", X_contig)
            return 0.5 * (p_lgbm + p_gbr)

        if model_name not in self._sessions:
            raise ValueError(
                f"Unknown ONNX model '{model_name}'. Available: {list(self._sessions.keys()) + ['ensemble']}"
            )
        return self._run_session(model_name, X_contig)

    def _run_session(self, name: str, X_contig: np.ndarray) -> np.ndarray:
        with self._swap_lock:
            session = self._sessions[name]
            input_name = self._input_names[name]
        raw = session.run(None, {input_name: X_contig})[0]
        return np.asarray(raw, dtype=np.float32).reshape(-1)

    @staticmethod
    def _to_record(payload: Union[AssetFeaturePayload, Dict[str, Any]]) -> Tuple[str, Dict[str, Any]]:
        if isinstance(payload, AssetFeaturePayload):
            return payload.asset_id, payload.to_feature_dict()
        asset_id = str(payload.get("Asset_ID") or payload.get("asset_id") or "UNKNOWN")
        return asset_id, payload

    def predict_one(
        self,
        payload: Union[AssetFeaturePayload, Dict[str, Any]],
        model_name: ModelChoice = "lightgbm",
    ) -> SinglePredictionResponse:
        """Predict failure probability for a single grid asset (<10ms target)."""
        t0 = time.perf_counter()
        asset_id, record = self._to_record(payload)
        X_f32, imputed_fields = self.preprocessor.transform_one(record)
        raw_prob = float(self.predict_matrix(X_f32, model_name=model_name)[0])
        prob = round(min(1.0, max(0.0, raw_prob)), 6)
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 4)

        return SinglePredictionResponse(
            asset_id=asset_id,
            failure_probability=prob,
            risk_level=classify_failure_risk(prob),
            model_used=model_name,
            imputed_fields=imputed_fields,
            inference_latency_ms=latency_ms,
        )

    def get_status(self) -> InferenceStatusResponse:
        parity_reports = self.preprocessor.spec.get("parity_reports", {})
        parity_metrics: Dict[str, float] = {}
        parity_verified = bool(parity_reports)
        for name, report in parity_reports.items():
            parity_metrics[f"{name}_max_abs_diff"] = float(report.get("max_abs_diff", 1.0))
            if not report.get("passed", False):
                parity_verified = False

        return InferenceStatusResponse(
            status="ready",
            default_model="lightgbm",
            loaded_models=self.loaded_models,
            num_features=self.preprocessor.num_features,
            required_attribute_count=len(REQUIRED_22_ATTRIBUTES),
            intra_op_num_threads=self.intra_op_num_threads,
            inter_op_num_threads=self.inter_op_num_threads,
            session_memory_mb=self.session_memory_mb,
            parity_verified=parity_verified,
            parity_metrics=parity_metrics,
        )


class BatchInferenceWorker:
    """
    Vectorized batch inference worker capable of scoring 1,000+ grid assets
    in under 500ms via batched NumPy preprocessing and multithreaded ONNX Runtime.
    """

    def __init__(
        self,
        predictor: OnnxTabularPredictor,
        chunk_size: int = 1000,
    ) -> None:
        self.predictor = predictor
        self.chunk_size = max(1, int(chunk_size))

    def predict_batch(
        self,
        payloads: Sequence[Union[AssetFeaturePayload, Dict[str, Any]]],
        model_name: ModelChoice = "lightgbm",
    ) -> BatchPredictionResponse:
        if not payloads:
            raise ValueError("Batch prediction payload list must not be empty.")

        t0 = time.perf_counter()
        predictions: List[AssetRiskPrediction] = []
        total = len(payloads)

        for start in range(0, total, self.chunk_size):
            chunk = payloads[start : start + self.chunk_size]
            asset_ids: List[str] = []
            records: List[Dict[str, Any]] = []
            for item in chunk:
                aid, rec = self.predictor._to_record(item)
                asset_ids.append(aid)
                records.append(rec)

            X_chunk, imputed_lists = self.predictor.preprocessor.transform_batch(records)
            raw_probs = self.predictor.predict_matrix(X_chunk, model_name=model_name)

            for aid, raw_p, imp in zip(asset_ids, raw_probs.tolist(), imputed_lists):
                prob = round(min(1.0, max(0.0, float(raw_p))), 6)
                predictions.append(
                    AssetRiskPrediction(
                        asset_id=aid,
                        failure_probability=prob,
                        risk_level=classify_failure_risk(prob),
                        model_used=model_name,
                        imputed_fields=imp,
                    )
                )

        batch_latency_ms = round((time.perf_counter() - t0) * 1000.0, 4)
        per_asset_avg_ms = round(batch_latency_ms / total, 4)

        return BatchPredictionResponse(
            total_assets=total,
            model_used=model_name,
            batch_latency_ms=batch_latency_ms,
            per_asset_avg_ms=per_asset_avg_ms,
            predictions=predictions,
        )


_PREDICTOR_LOCK = threading.Lock()
_PREDICTOR_SINGLETON: Optional[OnnxTabularPredictor] = None
_BATCH_WORKER_SINGLETON: Optional[BatchInferenceWorker] = None


def get_tabular_predictor(
    artifact_dir: Optional[str | Path] = None,
) -> OnnxTabularPredictor:
    """Thread-safe lazy singleton accessor for the ONNX Runtime tabular predictor."""
    global _PREDICTOR_SINGLETON
    if _PREDICTOR_SINGLETON is None:
        with _PREDICTOR_LOCK:
            if _PREDICTOR_SINGLETON is None:
                _PREDICTOR_SINGLETON = OnnxTabularPredictor(artifact_dir=artifact_dir)
    return _PREDICTOR_SINGLETON


def get_batch_inference_worker(
    artifact_dir: Optional[str | Path] = None,
) -> BatchInferenceWorker:
    """Thread-safe lazy singleton accessor for the BatchInferenceWorker."""
    global _BATCH_WORKER_SINGLETON
    if _BATCH_WORKER_SINGLETON is None:
        with _PREDICTOR_LOCK:
            if _BATCH_WORKER_SINGLETON is None:
                predictor = get_tabular_predictor(artifact_dir=artifact_dir)
                _BATCH_WORKER_SINGLETON = BatchInferenceWorker(predictor=predictor)
    return _BATCH_WORKER_SINGLETON


def reset_tabular_predictor() -> None:
    """Reset singleton instances (used by test suites)."""
    global _PREDICTOR_SINGLETON, _BATCH_WORKER_SINGLETON
    with _PREDICTOR_LOCK:
        _PREDICTOR_SINGLETON = None
        _BATCH_WORKER_SINGLETON = None
