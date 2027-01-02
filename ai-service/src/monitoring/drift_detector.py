"""
GridGuard AI - Data & Concept Drift Detector (Sprint 7, Student 3)

Stateless statistics engine evaluating a live telemetry window against the
50,000-record benchmark distribution:

  * Kolmogorov-Smirnov two-sample tests on continuous features
    (Temperature, Load %, SF6) - globally AND stratified per Asset_Type so a
    station that is 70% transformers is compared like-for-like.
  * Population Stability Index on categorical variables (Asset_Type mix, Weather).
  * Prediction drift: KS on live model `failure_probability` vs benchmark.
  * Label-based concept drift: rolling Brier score of live predictions against
    closed fault Work Orders vs. the benchmark reference Brier score.

A DriftWarning is raised when any feature p-value < threshold (default 0.01)
or PSI > threshold (default 0.20). Features with fewer than `min_samples`
observations return INSUFFICIENT_DATA instead of a misleading statistic.
"""
from __future__ import annotations

import time
from typing import Dict, List, Optional

import numpy as np

from ..config import settings
from ..schemas.drift_report import (
    BaselineSource,
    ConceptDriftResult,
    ConceptDriftStatus,
    DriftReport,
    DriftStatus,
    DriftTest,
    DriftThresholds,
    DriftWarning,
    DriftWindowRequest,
    FeatureDriftResult,
    FeatureType,
    LabeledOutcome,
)
from .distribution_comparator import (
    CANONICAL_ASSET_TYPES,
    BaselineDistribution,
    count_categories,
    ks_two_sample,
    load_baseline,
    normalize_asset_type,
    normalize_weather,
    psi_categorical,
    psi_continuous,
)

CONTINUOUS_FEATURES = ("temperature_c", "load_percent", "sf6_pressure_bar")
CATEGORICAL_FEATURES = ("asset_type", "weather_condition")
FEATURE_LABELS: Dict[str, str] = {
    "temperature_c": "Temperature",
    "load_percent": "Load %",
    "sf6_pressure_bar": "SF6 Pressure",
    "asset_type": "Asset Type Mix",
    "weather_condition": "Weather",
    "failure_probability": "Failure Probability (model output)",
}


def default_thresholds() -> DriftThresholds:
    return DriftThresholds(
        ks_pvalue_threshold=settings.DRIFT_KS_PVALUE_THRESHOLD,
        psi_threshold=settings.DRIFT_PSI_THRESHOLD,
        min_samples=settings.DRIFT_MIN_SAMPLES,
        min_labels=settings.DRIFT_MIN_LABELS,
        concept_brier_delta=settings.DRIFT_CONCEPT_BRIER_DELTA,
    )


def _round(v: Optional[float], nd: int = 5) -> Optional[float]:
    if v is None or not np.isfinite(v):
        return None
    return round(float(v), nd)


class DriftDetector:
    """Compares streaming telemetry windows against the benchmark baseline."""

    def __init__(
        self,
        baseline: Optional[BaselineDistribution] = None,
        thresholds: Optional[DriftThresholds] = None,
    ) -> None:
        self._baseline = baseline
        self.thresholds = thresholds or default_thresholds()

    @property
    def baseline(self) -> BaselineDistribution:
        if self._baseline is None:
            self._baseline = load_baseline(settings.DRIFT_BASELINE_PATH)
        return self._baseline

    # ------------------------------------------------------------------ #
    # KS statistical tests (continuous & prediction features)
    # ------------------------------------------------------------------ #
    def _ks_result(
        self,
        feature: str,
        current_values: List[float],
        thr: DriftThresholds,
        *,
        asset_type: Optional[str] = None,
        feature_type: FeatureType = FeatureType.CONTINUOUS,
    ) -> FeatureDriftResult:
        reference = self.baseline.reference_for(feature, asset_type)
        current = np.asarray(current_values, dtype=np.float64)
        current = current[np.isfinite(current)] if current.size else current
        source = (
            BaselineSource.SYNTHETIC_REFERENCE
            if feature in self.baseline.synthetic_features
            else BaselineSource.BENCHMARK_CSV
        )
        scope_txt = f" [{asset_type}]" if asset_type else ""
        label = FEATURE_LABELS.get(feature, feature)

        if reference.size == 0:
            return FeatureDriftResult(
                feature=feature,
                feature_type=feature_type,
                asset_type=asset_type,
                test=DriftTest.KS,
                status=DriftStatus.INSUFFICIENT_DATA,
                n_reference=0,
                n_current=int(current.size),
                baseline_source=source,
                message=f"No benchmark reference available for {label}{scope_txt}.",
            )
        if current.size < thr.min_samples:
            return FeatureDriftResult(
                feature=feature,
                feature_type=feature_type,
                asset_type=asset_type,
                test=DriftTest.KS,
                status=DriftStatus.INSUFFICIENT_DATA,
                n_reference=int(reference.size),
                n_current=int(current.size),
                reference_mean=_round(reference.mean(), 4),
                current_mean=_round(current.mean(), 4) if current.size else None,
                baseline_source=source,
                message=(
                    f"{label}{scope_txt}: only {current.size} live samples "
                    f"(minimum {thr.min_samples}) - not evaluated."
                ),
            )

        d_stat, p_val = ks_two_sample(reference, current)
        psi_val = psi_continuous(reference, current)
        drift = p_val < thr.ks_pvalue_threshold
        ref_mean, cur_mean = float(reference.mean()), float(current.mean())
        direction = "higher" if cur_mean > ref_mean else "lower"
        message = (
            f"{label}{scope_txt}: distribution shifted (KS D={d_stat:.3f}, p={p_val:.2e} < "
            f"{thr.ks_pvalue_threshold}); live mean {cur_mean:.2f} is {direction} than "
            f"baseline {ref_mean:.2f}."
            if drift
            else f"{label}{scope_txt}: consistent with baseline (KS D={d_stat:.3f}, p={p_val:.3f})."
        )
        if source == BaselineSource.SYNTHETIC_REFERENCE:
            message += " Baseline is a synthetic healthy reference until real station history is available."

        return FeatureDriftResult(
            feature=feature,
            feature_type=feature_type,
            asset_type=asset_type,
            test=DriftTest.KS,
            status=DriftStatus.DRIFT if drift else DriftStatus.STABLE,
            drift_detected=drift,
            n_reference=int(reference.size),
            n_current=int(current.size),
            ks_statistic=_round(d_stat),
            p_value=float(p_val),
            psi=_round(psi_val),
            reference_mean=_round(ref_mean, 4),
            current_mean=_round(cur_mean, 4),
            baseline_source=source,
            message=message,
        )

    # ------------------------------------------------------------------ #
    # PSI calculator (categorical features)
    # ------------------------------------------------------------------ #
    def _psi_result(
        self,
        feature: str,
        current_labels: List[Optional[str]],
        thr: DriftThresholds,
    ) -> FeatureDriftResult:
        categories = self.baseline.categories[feature]
        ref_counts = self.baseline.categorical_counts[feature]
        valid = [c for c in current_labels if c is not None]
        label = FEATURE_LABELS.get(feature, feature)
        n_ref = int(sum(ref_counts.values()))

        if len(valid) < thr.min_samples:
            return FeatureDriftResult(
                feature=feature,
                feature_type=FeatureType.CATEGORICAL,
                test=DriftTest.PSI,
                status=DriftStatus.INSUFFICIENT_DATA,
                n_reference=n_ref,
                n_current=len(valid),
                message=(
                    f"{label}: only {len(valid)} live samples carry this field "
                    f"(minimum {thr.min_samples}) - not evaluated."
                ),
            )

        cur_counts = count_categories(valid, categories)
        psi_val, ref_dist, cur_dist = psi_categorical(ref_counts, cur_counts, categories)
        drift = psi_val > thr.psi_threshold
        if drift:
            top_shift = max(categories, key=lambda c: abs(cur_dist[c] - ref_dist[c]))
            message = (
                f"{label}: population shift PSI={psi_val:.3f} > {thr.psi_threshold}. Largest change in "
                f"'{top_shift}' ({ref_dist[top_shift]:.0%} baseline -> {cur_dist[top_shift]:.0%} live)."
            )
        else:
            message = f"{label}: stable population (PSI={psi_val:.3f})."
        return FeatureDriftResult(
            feature=feature,
            feature_type=FeatureType.CATEGORICAL,
            test=DriftTest.PSI,
            status=DriftStatus.DRIFT if drift else DriftStatus.STABLE,
            drift_detected=drift,
            n_reference=n_ref,
            n_current=len(valid),
            psi=_round(psi_val),
            reference_distribution={k: round(v, 4) for k, v in ref_dist.items()},
            current_distribution={k: round(v, 4) for k, v in cur_dist.items()},
            message=message,
        )

    # ------------------------------------------------------------------ #
    # Label-based concept drift
    # ------------------------------------------------------------------ #
    def _concept_drift(
        self, outcomes: List[LabeledOutcome], thr: DriftThresholds
    ) -> ConceptDriftResult:
        ref_brier = float(self.baseline.reference_brier)
        n = len(outcomes)
        n_pos = sum(1 for o in outcomes if o.actual_fault)
        if n < thr.min_labels:
            return ConceptDriftResult(
                status=ConceptDriftStatus.INSUFFICIENT_LABELS,
                n_labels=n,
                n_positive=n_pos,
                reference_brier=_round(ref_brier),
                threshold_delta=thr.concept_brier_delta,
                message=(
                    f"Only {n} labeled outcomes from closed Work Orders (minimum {thr.min_labels}); "
                    "concept drift cannot be assessed reliably yet."
                ),
            )
        p = np.asarray([o.predicted_probability for o in outcomes], dtype=np.float64)
        y = np.asarray([1.0 if o.actual_fault else 0.0 for o in outcomes], dtype=np.float64)
        live_brier = float(np.mean((p - y) ** 2))
        delta = live_brier - ref_brier
        drift = delta > thr.concept_brier_delta
        return ConceptDriftResult(
            status=ConceptDriftStatus.DRIFT if drift else ConceptDriftStatus.STABLE,
            n_labels=n,
            n_positive=n_pos,
            live_brier=_round(live_brier),
            reference_brier=_round(ref_brier),
            brier_delta=_round(delta),
            threshold_delta=thr.concept_brier_delta,
            message=(
                f"Model error increased: live Brier {live_brier:.3f} vs baseline {ref_brier:.3f} "
                f"(+{delta:.3f} > {thr.concept_brier_delta}). The reading->failure relationship has changed; "
                "consider retraining."
                if drift
                else f"Model calibration stable: live Brier {live_brier:.3f} vs baseline {ref_brier:.3f}."
            ),
        )

    # ------------------------------------------------------------------ #
    # Full evaluation (drift_report_generator input)
    # ------------------------------------------------------------------ #
    def evaluate(self, request: DriftWindowRequest) -> DriftReport:
        t0 = time.perf_counter()
        thr = request.thresholds or self.thresholds
        readings = request.readings
        notes: List[str] = []

        assets = [normalize_asset_type(r.asset_type) for r in readings]
        features: List[FeatureDriftResult] = []

        for feat in CONTINUOUS_FEATURES:
            values = [getattr(r, feat) for r in readings]
            global_vals = [float(v) for v in values if v is not None]
            features.append(self._ks_result(feat, global_vals, thr))
            if feat in self.baseline.synthetic_features:
                continue  # synthetic reference is not stratified by asset type
            for asset in CANONICAL_ASSET_TYPES:
                per_asset = [
                    float(v) for a, v in zip(assets, values) if a == asset and v is not None
                ]
                if not per_asset:
                    continue
                features.append(self._ks_result(feat, per_asset, thr, asset_type=asset))

        features.append(self._psi_result("asset_type", assets, thr))
        features.append(
            self._psi_result(
                "weather_condition", [normalize_weather(r.weather_condition) for r in readings], thr
            )
        )

        pred_vals = [float(r.failure_probability) for r in readings if r.failure_probability is not None]
        prediction = self._ks_result(
            "failure_probability", pred_vals, thr, feature_type=FeatureType.PREDICTION
        )
        concept = self._concept_drift(request.labeled_outcomes, thr)

        warnings: List[DriftWarning] = []
        for res in [*features, prediction]:
            if not res.drift_detected:
                continue
            warnings.append(
                DriftWarning(
                    feature=res.feature,
                    asset_type=res.asset_type,
                    test=res.test,
                    severity="WARNING",
                    ks_statistic=res.ks_statistic,
                    p_value=res.p_value,
                    psi=res.psi,
                    message=res.message,
                )
            )
        if concept.status == ConceptDriftStatus.DRIFT:
            warnings.append(
                DriftWarning(
                    feature="concept",
                    test=DriftTest.KS,
                    severity="WARNING",
                    message=concept.message,
                )
            )

        evaluated = [f for f in [*features, prediction] if f.status != DriftStatus.INSUFFICIENT_DATA]
        if len(readings) < thr.min_samples or not evaluated:
            overall = DriftStatus.INSUFFICIENT_DATA
            notes.append(
                f"Window contains {len(readings)} readings; at least {thr.min_samples} are required."
            )
        elif warnings:
            overall = DriftStatus.DRIFT
        else:
            overall = DriftStatus.STABLE

        ks_values = [f.ks_statistic for f in evaluated if f.ks_statistic is not None]
        psi_values = [f.psi for f in evaluated if f.psi is not None and f.test == DriftTest.PSI]
        if any(f.baseline_source == BaselineSource.SYNTHETIC_REFERENCE for f in features):
            notes.append("SF6 baseline uses a synthetic healthy GIS reference N(6.05, 0.22) bar.")

        return DriftReport(
            scope_type=request.scope_type,
            scope_id=request.scope_id,
            scope_label=request.scope_label,
            window_start=request.window_start,
            window_end=request.window_end,
            status=overall,
            n_readings=len(readings),
            thresholds=thr,
            features=features,
            prediction_drift=prediction,
            concept_drift=concept,
            drift_warnings=warnings,
            drifted_features_count=len(warnings),
            max_ks_statistic=max(ks_values) if ks_values else None,
            max_psi=max(psi_values) if psi_values else None,
            evaluation_ms=round((time.perf_counter() - t0) * 1000.0, 2),
            notes=notes,
        )


_detector_instance: Optional[DriftDetector] = None


def get_drift_detector() -> DriftDetector:
    global _detector_instance
    if _detector_instance is None:
        _detector_instance = DriftDetector()
    return _detector_instance
