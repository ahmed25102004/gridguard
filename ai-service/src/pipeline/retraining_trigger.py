"""
GridGuard AI - Automated ML Retraining Pipeline & 48-Hour KS Drift Trigger
Student 3: AI Engineer 1 (Tabular ML & Grid Diagnostics)
Lane 2: AI Service (Tabular ML)

Orchestrates:
  1. Drift-Triggered Execution: tracks consecutive hours where KS two-sample drift
     testing flags >= 3 drifted features; triggers automated retraining once the
     breach persists for >= 48 consecutive hours (persisted in SQLite across restarts,
     resetting cleanly if drifted features drop below threshold).
  2. Full Retraining Pipeline:
       data re-fetching -> dataset SHA-256 hashing -> feature extraction ->
       LightGBM + GBR model fitting -> validation Macro F1 / RMSE / R2 scoring ->
       Joblib + ONNX serialization -> Automated Rollback Guard (reject if Macro F1
       drops > 0.02) -> atomic promotion, ONNX hot-swap, and last-3 disk retention.
  3. Isolated Background Worker: single-worker `ThreadPoolExecutor` with bounded
     LightGBM CPU threads so live ONNX Runtime inference latency is not degraded.
"""
from __future__ import annotations

import logging
import os
import threading
import time
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

import numpy as np
import pandas as pd
from lightgbm import LGBMRegressor
from scipy.stats import ks_2samp
from sklearn.ensemble import GradientBoostingRegressor
from sklearn.metrics import f1_score, mean_absolute_error, mean_squared_error, r2_score
from sklearn.model_selection import train_test_split

from ..config import settings
from ..data.loader import load_raw_dataset, resolve_dataset_path
from ..features.feature_builder import TARGET_COL, build_feature_pipeline
from ..inference.onnx_exporter import _generate_synthetic_grid_dataset
from ..inference.tabular_predictor import classify_failure_risk, get_tabular_predictor
from .model_registry import (
    DriftBreachState,
    ModelRegistry,
    compute_dataset_hash,
)
from .version_manager import (
    DEFAULT_MAX_MACRO_F1_DROP,
    DEFAULT_MAX_PRODUCTION_VERSIONS,
    PromotionDecision,
    VersionManager,
)

logger = logging.getLogger(__name__)

DEFAULT_DRIFT_MIN_FEATURES = 3
DEFAULT_DRIFT_CONSECUTIVE_HOURS = 48.0
DEFAULT_KS_PVALUE_THRESHOLD = 0.01
DEFAULT_LGBM_WORKER_THREADS = 1

RISK_TIER_LABELS = ("Low", "Medium", "High", "Critical")

# Continuous numeric features monitored by built-in KS drift checks.
KS_MONITORED_FEATURES: Dict[str, str] = {
    "temperature_c": "Temperature",
    "load_percent": "Load_Percentage",
    "health_score": "Health_Score",
    "capacity_kva": "Capacity_kVA",
    "maintenance_cost": "Maintenance_Cost",
    "failure_probability": "Failure_Probability",
}


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_iso(ts: Optional[str]) -> Optional[datetime]:
    if not ts:
        return None
    dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def compute_risk_macro_f1(y_true_probs: np.ndarray, y_pred_probs: np.ndarray) -> float:
    """
    Compute Validation Macro F1 across the 4 operational failure-risk tiers
    (Low / Medium / High / Critical) used by GridGuard diagnostics.
    """
    y_true_cls = [classify_failure_risk(float(v)) for v in np.asarray(y_true_probs).reshape(-1)]
    y_pred_cls = [classify_failure_risk(float(v)) for v in np.asarray(y_pred_probs).reshape(-1)]
    present_labels = sorted(set(y_true_cls) | set(y_pred_cls))
    if not present_labels:
        return 0.0
    score = f1_score(
        y_true_cls,
        y_pred_cls,
        labels=present_labels,
        average="macro",
        zero_division=0,
    )
    return round(float(score), 6)


def evaluate_ks_drift_samples(
    current_samples: Dict[str, Sequence[float]],
    reference_samples: Optional[Dict[str, Sequence[float]]] = None,
    *,
    pvalue_threshold: float = DEFAULT_KS_PVALUE_THRESHOLD,
    min_samples: int = 20,
) -> Dict[str, Dict[str, Any]]:
    """
    Run two-sample Kolmogorov-Smirnov tests on each continuous feature provided
    in `current_samples` against `reference_samples` (or benchmark/synthetic reference).
    Returns per-feature KS statistics, p-values, and boolean drift flags.
    """
    ref_map: Dict[str, np.ndarray] = {}
    if reference_samples:
        for k, vals in reference_samples.items():
            arr = np.asarray(vals, dtype=np.float64)
            ref_map[k] = arr[np.isfinite(arr)]
    else:
        try:
            ref_df, _ = load_raw_dataset(validate=False)
        except FileNotFoundError:
            ref_df = _generate_synthetic_grid_dataset(n_rows=3000, random_state=42)
        for alias, col in KS_MONITORED_FEATURES.items():
            if col in ref_df.columns:
                vals = pd.to_numeric(ref_df[col], errors="coerce").dropna().to_numpy(dtype=np.float64)
                ref_map[alias] = vals
                ref_map[col] = vals

    results: Dict[str, Dict[str, Any]] = {}
    for feat, raw_vals in current_samples.items():
        curr = np.asarray(raw_vals, dtype=np.float64)
        curr = curr[np.isfinite(curr)]
        ref = ref_map.get(feat)
        if ref is None and feat in KS_MONITORED_FEATURES:
            ref = ref_map.get(KS_MONITORED_FEATURES[feat])

        if ref is None or curr.size < min_samples or ref.size < min_samples:
            results[feat] = {
                "ks_statistic": None,
                "p_value": None,
                "drifted": False,
                "sample_count": int(curr.size),
                "status": "INSUFFICIENT_DATA",
            }
            continue

        ks_res = ks_2samp(ref, curr, alternative="two-sided", mode="auto")
        p_val = float(ks_res.pvalue)
        stat = float(ks_res.statistic)
        drifted = bool(p_val < pvalue_threshold)
        results[feat] = {
            "ks_statistic": round(stat, 6),
            "p_value": round(p_val, 8),
            "drifted": drifted,
            "sample_count": int(curr.size),
            "status": "DRIFT_DETECTED" if drifted else "OK",
        }

    return results


@dataclass
class DriftEvaluationOutcome:
    """Result of evaluating a KS drift observation against the 48h trigger rule."""

    evaluated_at: str
    drifted_feature_count: int
    drifted_features: List[str]
    consecutive_hours: float
    min_features_required: int
    hours_required: float
    breach_active: bool
    triggered_retraining: bool
    job_id: Optional[str] = None
    ks_details: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    message: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class RetrainingJobState:
    """Observable status of the latest or in-progress retraining job."""

    job_id: Optional[str] = None
    status: str = "idle"  # idle | queued | running | succeeded | rejected_by_guard | failed
    stage: str = "idle"
    trigger_source: Optional[str] = None
    actor: Optional[str] = None
    reason: Optional[str] = None
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    duration_sec: Optional[float] = None
    candidate_version_id: Optional[str] = None
    promoted: Optional[bool] = None
    rejected_by_guard: Optional[bool] = None
    validation_metrics: Dict[str, Any] = field(default_factory=dict)
    decision: Optional[Dict[str, Any]] = None
    error: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class RetrainingPipelineManager:
    """
    Isolated-worker Automated ML Retraining Orchestrator with 48h KS Drift Trigger,
    Model Registry Versioning, and Macro F1 Rollback Guard.
    """

    def __init__(
        self,
        *,
        registry_dir: Optional[str | Path] = None,
        drift_min_features: int = DEFAULT_DRIFT_MIN_FEATURES,
        drift_consecutive_hours: float = DEFAULT_DRIFT_CONSECUTIVE_HOURS,
        ks_pvalue_threshold: float = DEFAULT_KS_PVALUE_THRESHOLD,
        max_macro_f1_drop: float = DEFAULT_MAX_MACRO_F1_DROP,
        max_production_versions: int = DEFAULT_MAX_PRODUCTION_VERSIONS,
        lgbm_threads: int = DEFAULT_LGBM_WORKER_THREADS,
        hot_reload_callback: Optional[Callable[[Path], None]] = None,
        default_dataset_path: Optional[str] = None,
        default_max_rows: Optional[int] = None,
    ) -> None:
        resolved_dir = (
            Path(registry_dir)
            if registry_dir is not None
            else Path(getattr(settings, "MODEL_REGISTRY_DIR", Path(settings.DATA_DIR) / "model_registry"))
        )
        self.registry = ModelRegistry(resolved_dir)
        self.version_manager = VersionManager(
            self.registry,
            max_macro_f1_drop=max_macro_f1_drop,
            max_production_versions=max_production_versions,
            hot_reload_callback=hot_reload_callback,
        )

        self.drift_min_features = max(1, int(drift_min_features))
        self.drift_consecutive_hours = float(drift_consecutive_hours)
        self.ks_pvalue_threshold = float(ks_pvalue_threshold)
        self.lgbm_threads = max(1, int(lgbm_threads))
        self.default_dataset_path = default_dataset_path
        self.default_max_rows = default_max_rows

        # Isolated single-worker thread pool so retraining never blocks FastAPI
        # event loops or starves live ONNX Runtime inference sessions.
        self._executor = ThreadPoolExecutor(
            max_workers=1,
            thread_name_prefix="gridguard-retrain-worker",
        )
        self._job_lock = threading.RLock()
        self._active_future: Optional[Future] = None
        self._job_state = RetrainingJobState()

    def shutdown(self, wait: bool = False) -> None:
        self._executor.shutdown(wait=wait)

    # ------------------------------------------------------------------ #
    # 1. Data Re-Fetching, Feature Extraction & Model Fitting
    # ------------------------------------------------------------------ #
    def _refetch_dataset(
        self,
        *,
        dataset_path: Optional[str] = None,
        dataframe: Optional[pd.DataFrame] = None,
        max_rows: Optional[int] = None,
        random_state: int = 42,
    ) -> tuple[pd.DataFrame, str]:
        """Re-fetch latest training dataset and compute its deterministic SHA-256 hash."""
        if dataframe is not None:
            df = dataframe.copy()
            if max_rows is not None and max_rows > 0 and len(df) > max_rows:
                df = df.iloc[:max_rows].copy()
            ds_hash = compute_dataset_hash(dataset=df)
            return df, ds_hash

        target_path = dataset_path or self.default_dataset_path
        try:
            resolved = resolve_dataset_path(target_path)
            df, _ = load_raw_dataset(file_path=str(resolved), validate=False)
            if max_rows is not None and max_rows > 0 and len(df) > max_rows:
                df = df.iloc[:max_rows].copy()
                ds_hash = compute_dataset_hash(dataset=df)
            else:
                ds_hash = compute_dataset_hash(file_path=resolved)
            return df, ds_hash
        except FileNotFoundError:
            logger.warning(
                "Dataset file unavailable; falling back to deterministic synthetic grid dataset."
            )
            n_rows = max_rows if (max_rows is not None and max_rows >= 300) else 3000
            df = _generate_synthetic_grid_dataset(n_rows=n_rows, random_state=random_state)
            ds_hash = compute_dataset_hash(dataset=df)
            return df, ds_hash

    def run_retraining_pipeline(
        self,
        *,
        trigger_source: str = "manual",
        actor: str = "retraining_pipeline",
        reason: str = "Scheduled or manual ML model retraining",
        dataset_path: Optional[str] = None,
        dataframe: Optional[pd.DataFrame] = None,
        max_rows: Optional[int] = None,
        random_state: int = 42,
        n_estimators: int = 80,
        export_onnx: bool = True,
        metrics_override: Optional[Dict[str, float]] = None,
    ) -> PromotionDecision:
        """
        Execute the full retraining pipeline synchronously inside the calling
        (isolated worker) thread:
          re-fetch data -> feature extraction -> model fitting -> validation Macro F1 ->
          Joblib + ONNX persistence -> Rollback Guard -> promote/reject + audit log.
        """
        t0 = time.perf_counter()
        eff_max_rows = max_rows if max_rows is not None else self.default_max_rows

        # Stage 1: Data Re-fetching & Hashing
        self._update_job_stage("fetching_data")
        df, dataset_hash = self._refetch_dataset(
            dataset_path=dataset_path,
            dataframe=dataframe,
            max_rows=eff_max_rows,
            random_state=random_state,
        )
        if TARGET_COL not in df.columns:
            raise ValueError(f"Training dataset missing required target column '{TARGET_COL}'.")

        df_clean = df.dropna(subset=[TARGET_COL]).reset_index(drop=True)
        X_all = df_clean.drop(columns=[TARGET_COL])
        y_all = pd.to_numeric(df_clean[TARGET_COL], errors="coerce").fillna(0.0).astype(float)

        X_train_df, X_val_df, y_train_s, y_val_s = train_test_split(
            X_all, y_all, test_size=0.2, random_state=random_state
        )

        # Stage 2: Feature Extraction
        self._update_job_stage("extracting_features")
        pipeline = build_feature_pipeline(
            include_health_score=True,
            include_interaction_features=True,
            robust_scaling=False,
        )
        X_train_f32 = np.ascontiguousarray(pipeline.fit_transform(X_train_df), dtype=np.float32)
        X_val_f32 = np.ascontiguousarray(pipeline.transform(X_val_df), dtype=np.float32)
        y_train = np.asarray(y_train_s, dtype=np.float32)
        y_val = np.asarray(y_val_s, dtype=np.float32)

        # Stage 3: Model Fitting (CPU threads strictly bounded to protect live inference)
        self._update_job_stage("fitting_model")
        lgbm_model = LGBMRegressor(
            n_estimators=int(n_estimators),
            max_depth=6,
            num_leaves=31,
            learning_rate=0.06,
            subsample=0.85,
            colsample_bytree=0.85,
            random_state=random_state,
            n_jobs=self.lgbm_threads,
            verbose=-1,
        )
        lgbm_model.fit(X_train_f32, y_train)

        gbr_model = GradientBoostingRegressor(
            n_estimators=min(80, int(n_estimators)),
            max_depth=4,
            learning_rate=0.08,
            subsample=0.85,
            random_state=random_state,
        )
        gbr_model.fit(X_train_f32, y_train)

        # Stage 4: Validation Metrics (Macro F1 + Regression Metrics)
        self._update_job_stage("evaluating_validation")
        val_preds = np.clip(np.asarray(lgbm_model.predict(X_val_f32), dtype=np.float64), 0.0, 1.0)
        y_val_f64 = np.asarray(y_val, dtype=np.float64)

        val_macro_f1 = compute_risk_macro_f1(y_val_f64, val_preds)
        val_rmse = round(float(np.sqrt(mean_squared_error(y_val_f64, val_preds))), 6)
        val_mae = round(float(mean_absolute_error(y_val_f64, val_preds)), 6)
        val_r2 = round(float(r2_score(y_val_f64, val_preds)), 6)

        metrics: Dict[str, Any] = {
            "macro_f1": val_macro_f1,
            "rmse": val_rmse,
            "mae": val_mae,
            "r2": val_r2,
            "num_features": int(X_train_f32.shape[1]),
            "training_duration_sec": round(time.perf_counter() - t0, 3),
        }
        if metrics_override:
            metrics.update(metrics_override)

        # Stage 5: Save Joblib + ONNX Artifacts & Register Version
        self._update_job_stage("registering_artifacts")
        version_id = self.version_manager.generate_version_id(dataset_hash)
        self.version_manager.save_candidate_artifacts(
            version_id=version_id,
            model_name="lightgbm_failure_risk",
            lgbm_model=lgbm_model,
            gbr_model=gbr_model,
            feature_pipeline=pipeline,
            dataset_hash=dataset_hash,
            training_rows=int(X_train_f32.shape[0]),
            validation_rows=int(X_val_f32.shape[0]),
            validation_metrics=metrics,
            trigger_source=trigger_source,
            X_parity_sample=X_val_f32[:300],
            export_onnx=export_onnx,
            actor=actor,
            notes=reason,
        )

        # Stage 6: Automated Rollback Guard & Atomic Promotion
        self._update_job_stage("rollback_guard_evaluation")
        decision = self.version_manager.evaluate_and_promote(
            version_id,
            actor=actor,
            reason=reason,
        )
        return decision

    # ------------------------------------------------------------------ #
    # 2. Isolated Async Worker Execution
    # ------------------------------------------------------------------ #
    def _update_job_stage(self, stage: str) -> None:
        with self._job_lock:
            self._job_state.stage = stage

    def is_running(self) -> bool:
        with self._job_lock:
            return self._active_future is not None and not self._active_future.done()

    def trigger_retraining_async(
        self,
        *,
        trigger_source: str = "manual",
        actor: str = "operator",
        reason: str = "Manual retraining trigger",
        dataset_path: Optional[str] = None,
        dataframe: Optional[pd.DataFrame] = None,
        max_rows: Optional[int] = None,
        random_state: int = 42,
        n_estimators: int = 80,
        export_onnx: bool = True,
        metrics_override: Optional[Dict[str, float]] = None,
    ) -> RetrainingJobState:
        """
        Submit retraining to the isolated background worker thread so live
        inference endpoints continue serving with zero latency degradation.
        """
        with self._job_lock:
            if self._active_future is not None and not self._active_future.done():
                raise RuntimeError(
                    f"Retraining job '{self._job_state.job_id}' is already in progress."
                )

            job_id = f"retrain-{uuid.uuid4().hex[:12]}"
            self._job_state = RetrainingJobState(
                job_id=job_id,
                status="queued",
                stage="queued",
                trigger_source=trigger_source,
                actor=actor,
                reason=reason,
                started_at=_utc_now().isoformat(timespec="microseconds"),
            )

            def _worker() -> PromotionDecision:
                t_start = time.perf_counter()
                with self._job_lock:
                    self._job_state.status = "running"
                    self._job_state.stage = "starting"
                try:
                    decision = self.run_retraining_pipeline(
                        trigger_source=trigger_source,
                        actor=actor,
                        reason=reason,
                        dataset_path=dataset_path,
                        dataframe=dataframe,
                        max_rows=max_rows,
                        random_state=random_state,
                        n_estimators=n_estimators,
                        export_onnx=export_onnx,
                        metrics_override=metrics_override,
                    )
                    ver = self.registry.get_version(decision.candidate_version_id)
                    with self._job_lock:
                        self._job_state.status = (
                            "succeeded" if decision.promoted else "rejected_by_guard"
                        )
                        self._job_state.stage = "completed"
                        self._job_state.finished_at = _utc_now().isoformat(timespec="microseconds")
                        self._job_state.duration_sec = round(time.perf_counter() - t_start, 3)
                        self._job_state.candidate_version_id = decision.candidate_version_id
                        self._job_state.promoted = decision.promoted
                        self._job_state.rejected_by_guard = decision.rejected_by_guard
                        self._job_state.validation_metrics = ver.metrics if ver else {}
                        self._job_state.decision = decision.to_dict()
                        self._job_state.error = None
                    return decision
                except Exception as exc:
                    logger.exception("Isolated retraining job %s failed", job_id)
                    with self._job_lock:
                        self._job_state.status = "failed"
                        self._job_state.stage = "failed"
                        self._job_state.finished_at = _utc_now().isoformat(timespec="microseconds")
                        self._job_state.duration_sec = round(time.perf_counter() - t_start, 3)
                        self._job_state.error = str(exc)
                    raise

            self._active_future = self._executor.submit(_worker)
            return RetrainingJobState(**asdict(self._job_state))

    def wait_for_active_job(self, timeout: Optional[float] = 120.0) -> Optional[PromotionDecision]:
        """Block until the currently active background retraining job completes (used by tests/CLI)."""
        with self._job_lock:
            fut = self._active_future
        if fut is None:
            return None
        return fut.result(timeout=timeout)

    # ------------------------------------------------------------------ #
    # 3. 48-Hour Consecutive KS Drift Trigger Evaluation
    # ------------------------------------------------------------------ #
    def evaluate_drift_and_maybe_trigger(
        self,
        *,
        drifted_features: Optional[List[str]] = None,
        current_samples: Optional[Dict[str, Sequence[float]]] = None,
        reference_samples: Optional[Dict[str, Sequence[float]]] = None,
        evaluated_at: Optional[datetime] = None,
        auto_trigger: bool = True,
        dataset_path: Optional[str] = None,
        max_rows: Optional[int] = None,
        export_onnx: bool = True,
    ) -> DriftEvaluationOutcome:
        """
        Evaluate a KS drift snapshot against the 48-hour sustained breach rule:
          - If >= 3 features are flagged as drifted by KS test (`p < 0.01`), start or
            advance the consecutive breach timer.
          - Once `consecutive_hours >= 48.0`, trigger isolated retraining automatically.
          - If drifted features fall below 3, reset the breach window cleanly.
        """
        now_dt = evaluated_at or _utc_now()
        if now_dt.tzinfo is None:
            now_dt = now_dt.replace(tzinfo=timezone.utc)
        else:
            now_dt = now_dt.astimezone(timezone.utc)
        now_iso = now_dt.isoformat(timespec="microseconds")

        ks_details: Dict[str, Dict[str, Any]] = {}
        if drifted_features is not None:
            flagged = sorted({str(f).strip() for f in drifted_features if str(f).strip()})
        elif current_samples:
            ks_details = evaluate_ks_drift_samples(
                current_samples=current_samples,
                reference_samples=reference_samples,
                pvalue_threshold=self.ks_pvalue_threshold,
            )
            flagged = sorted(
                feat for feat, info in ks_details.items() if bool(info.get("drifted"))
            )
        else:
            flagged = []

        drifted_count = len(flagged)
        state = self.registry.get_drift_state()
        triggered = False
        job_id: Optional[str] = None

        if drifted_count >= self.drift_min_features:
            first_dt = _parse_iso(state.first_breach_at)
            if first_dt is None:
                first_dt = now_dt
                state.first_breach_at = now_iso
                state.triggered_for_window = False
                consecutive_hours = 0.0
            else:
                consecutive_hours = max(
                    0.0, round((now_dt - first_dt).total_seconds() / 3600.0, 4)
                )

            state.last_evaluated_at = now_iso
            state.last_drifted_count = drifted_count
            state.drifted_features = flagged
            state.consecutive_hours = consecutive_hours

            if (
                consecutive_hours >= self.drift_consecutive_hours
                and not state.triggered_for_window
            ):
                state.triggered_for_window = True
                state.last_triggered_at = now_iso
                self.registry.save_drift_state(state)

                if auto_trigger and not self.is_running():
                    job = self.trigger_retraining_async(
                        trigger_source="drift_48h",
                        actor="drift_trigger_daemon",
                        reason=(
                            f"KS drift threshold exceeded: {drifted_count} drifted features "
                            f"({', '.join(flagged)}) sustained for {consecutive_hours:.1f}h "
                            f"(>= {self.drift_consecutive_hours:.0f}h)."
                        ),
                        dataset_path=dataset_path,
                        max_rows=max_rows,
                        export_onnx=export_onnx,
                    )
                    triggered = True
                    job_id = job.job_id
                message = (
                    f"Drift trigger fired after {consecutive_hours:.1f}h with "
                    f"{drifted_count} drifted features."
                )
            else:
                self.registry.save_drift_state(state)
                remaining = max(0.0, self.drift_consecutive_hours - consecutive_hours)
                message = (
                    f"Sustained KS drift active ({drifted_count} features, "
                    f"{consecutive_hours:.1f}h / {self.drift_consecutive_hours:.0f}h; "
                    f"{remaining:.1f}h remaining)."
                )

            return DriftEvaluationOutcome(
                evaluated_at=now_iso,
                drifted_feature_count=drifted_count,
                drifted_features=flagged,
                consecutive_hours=consecutive_hours,
                min_features_required=self.drift_min_features,
                hours_required=self.drift_consecutive_hours,
                breach_active=True,
                triggered_retraining=triggered,
                job_id=job_id,
                ks_details=ks_details,
                message=message,
            )

        # Below threshold: reset consecutive breach timer
        state.first_breach_at = None
        state.last_evaluated_at = now_iso
        state.last_drifted_count = drifted_count
        state.drifted_features = flagged
        state.consecutive_hours = 0.0
        state.triggered_for_window = False
        self.registry.save_drift_state(state)

        return DriftEvaluationOutcome(
            evaluated_at=now_iso,
            drifted_feature_count=drifted_count,
            drifted_features=flagged,
            consecutive_hours=0.0,
            min_features_required=self.drift_min_features,
            hours_required=self.drift_consecutive_hours,
            breach_active=False,
            triggered_retraining=False,
            job_id=None,
            ks_details=ks_details,
            message=(
                f"KS drift below trigger threshold ({drifted_count}/{self.drift_min_features} "
                f"drifted features); 48h breach window reset."
            ),
        )

    def evaluate_from_drift_report(
        self,
        drift_report: Any,
        *,
        evaluated_at: Optional[datetime] = None,
        auto_trigger: bool = True,
    ) -> DriftEvaluationOutcome:
        """
        Adapter accepting a Sprint 7 `DriftReport` (or dict representation) and
        forwarding its KS-drifted features into the 48-hour consecutive rule.
        """
        raw = drift_report.model_dump() if hasattr(drift_report, "model_dump") else dict(drift_report)
        feature_results = raw.get("feature_results") or []
        ks_drifted: List[str] = []
        for item in feature_results:
            test_name = str(item.get("test") or "").lower()
            st = str(item.get("status") or "").upper()
            feat = item.get("feature")
            if feat and test_name == "ks" and st == "DRIFT_DETECTED":
                ks_drifted.append(str(feat))
        return self.evaluate_drift_and_maybe_trigger(
            drifted_features=ks_drifted,
            evaluated_at=evaluated_at,
            auto_trigger=auto_trigger,
        )

    # ------------------------------------------------------------------ #
    # 4. Observable Pipeline Status Snapshot
    # ------------------------------------------------------------------ #
    def get_status(self) -> Dict[str, Any]:
        with self._job_lock:
            job_snap = self._job_state.to_dict()

        prod = self.registry.get_production_version()
        retained = self.version_manager.get_retained_production_versions()
        drift_state = self.registry.get_drift_state()
        chain = self.registry.verify_audit_chain()

        return {
            "job": job_snap,
            "is_running": self.is_running(),
            "active_production_version": prod.to_dict() if prod else None,
            "retained_production_versions": [r.version_id for r in retained],
            "retained_production_count": len(retained),
            "max_production_versions_retained": self.version_manager.max_production_versions,
            "rollback_guard_max_f1_drop": self.version_manager.max_macro_f1_drop,
            "drift_trigger_config": {
                "min_drifted_features": self.drift_min_features,
                "consecutive_hours_required": self.drift_consecutive_hours,
                "ks_pvalue_threshold": self.ks_pvalue_threshold,
            },
            "drift_breach_state": drift_state.to_dict(),
            "audit_chain": chain.to_dict(),
        }


_MANAGER_LOCK = threading.Lock()
_MANAGER_SINGLETON: Optional[RetrainingPipelineManager] = None


def _default_onnx_hot_reload(artifact_dir: Path) -> None:
    predictor = get_tabular_predictor()
    predictor.hot_reload(artifact_dir)


def get_retraining_manager() -> RetrainingPipelineManager:
    """Thread-safe singleton accessor for the Automated ML Retraining Manager."""
    global _MANAGER_SINGLETON
    if _MANAGER_SINGLETON is None:
        with _MANAGER_LOCK:
            if _MANAGER_SINGLETON is None:
                _MANAGER_SINGLETON = RetrainingPipelineManager(
                    registry_dir=settings.MODEL_REGISTRY_DIR,
                    drift_min_features=settings.RETRAINING_DRIFT_MIN_FEATURES,
                    drift_consecutive_hours=settings.RETRAINING_DRIFT_CONSECUTIVE_HOURS,
                    ks_pvalue_threshold=settings.DRIFT_KS_PVALUE_THRESHOLD,
                    max_macro_f1_drop=settings.RETRAINING_MAX_MACRO_F1_DROP,
                    max_production_versions=settings.RETRAINING_MAX_PRODUCTION_VERSIONS,
                    lgbm_threads=settings.RETRAINING_LGBM_THREADS,
                    hot_reload_callback=_default_onnx_hot_reload,
                )
    return _MANAGER_SINGLETON


def reset_retraining_manager() -> None:
    """Reset singleton retraining manager (used by automated tests)."""
    global _MANAGER_SINGLETON
    with _MANAGER_LOCK:
        if _MANAGER_SINGLETON is not None:
            _MANAGER_SINGLETON.shutdown(wait=False)
            _MANAGER_SINGLETON = None
