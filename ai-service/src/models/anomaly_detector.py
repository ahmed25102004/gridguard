"""
GridGuard AI - Multivariate Isolation Forest Anomaly Detection Model (Sprint 5)
Student 4: AI Engineer 2 (RAG Assistant & Anomaly Detection)
Lane 2: AI Service (RAG & Stream)

Trains, calibrates, and serves a sub-20ms multivariate Isolation Forest detector
over streaming substation telemetry (`temperature_c`, `load_percent`, `sf6_pressure_bar`)
calibrated to achieve F1-Score >= 0.90 on labeled synthetic electrical fault bursts
(thermal buildup, overcurrent trip, and SF6 gas pressure drop).
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
import logging
from pathlib import Path
import threading
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

import joblib
import numpy as np
from pydantic import BaseModel, Field
from sklearn.ensemble import IsolationForest
from sklearn.ensemble._iforest import _average_path_length
from sklearn.metrics import f1_score, precision_score, recall_score
from sklearn.preprocessing import StandardScaler

logger = logging.getLogger("gridguard.anomaly_detector")

ANOMALY_FEATURES: Tuple[str, ...] = (
    "temperature_c",
    "load_percent",
    "sf6_pressure_bar",
)

# Nominal physical operating envelopes grounded in IEC/OEM specs and Smart Grid 50k dataset
NOMINAL_DEFAULTS: Dict[str, float] = {
    "temperature_c": 52.0,
    "load_percent": 64.0,
    "sf6_pressure_bar": 6.0,
}

# Physical boundary guidance used for fault archetype attribution
PHYSICAL_ALARM_LIMITS: Dict[str, Tuple[str, float]] = {
    "temperature_c": (">", 85.0),
    "load_percent": (">", 90.0),
    "sf6_pressure_bar": ("<", 5.0),
}

DEFAULT_MODEL_ARTIFACT_PATH = (
    Path(__file__).resolve().parent.parent.parent
    / "data"
    / "artifacts"
    / "isolation_forest_anomaly.joblib"
)


class AnomalyType(str, Enum):
    NORMAL = "normal"
    THERMAL_BUILDUP = "thermal_buildup"
    OVERCURRENT_TRIP = "overcurrent_trip"
    SF6_PRESSURE_DROP = "sf6_pressure_drop"
    COMPOUND_FAULT = "compound_fault"
    MULTIVARIATE_OUTLIER = "multivariate_outlier"


class TelemetryPoint(BaseModel):
    """Single streaming electrical telemetry sample evaluated by Isolation Forest."""

    asset_id: str = Field(default="AST-TRF-001", min_length=1, max_length=100)
    asset_type: Optional[str] = Field(default="Transformer", max_length=60)
    manufacturer: Optional[str] = Field(default="ABB", max_length=60)
    substation_id: Optional[int] = Field(default=None, ge=1)
    temperature_c: float = Field(..., ge=-60.0, le=300.0)
    load_percent: float = Field(..., ge=0.0, le=500.0)
    sf6_pressure_bar: float = Field(default=6.0, ge=0.0, le=20.0)
    voltage_rms: Optional[float] = Field(default=None, ge=0.0, le=1_000_000.0)
    current_a: Optional[float] = Field(default=None, ge=0.0, le=100_000.0)
    frequency_hz: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    synthetic_fault: Optional[str] = Field(default=None, max_length=80)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class CalibrationReport(BaseModel):
    """Holdout calibration benchmark summary for the Isolation Forest detector."""

    f1_score: float = Field(..., ge=0.0, le=1.0)
    precision: float = Field(..., ge=0.0, le=1.0)
    recall: float = Field(..., ge=0.0, le=1.0)
    decision_threshold: float
    normal_samples: int
    fault_samples: int
    per_fault_recall: Dict[str, float] = Field(default_factory=dict)
    calibrated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class AnomalyDetectionResult(BaseModel):
    """Structured inference output for one streaming telemetry point."""

    asset_id: str
    asset_type: Optional[str] = None
    manufacturer: Optional[str] = None
    substation_id: Optional[int] = None
    is_anomaly: bool
    anomaly_type: AnomalyType
    severity: str
    anomaly_score: float = Field(..., ge=0.0, le=1.0)
    raw_decision_score: float
    decision_threshold: float
    contributing_features: List[str] = Field(default_factory=list)
    feature_deviations: Dict[str, float] = Field(default_factory=dict)
    telemetry: Dict[str, Optional[float]] = Field(default_factory=dict)
    inference_latency_ms: float = Field(..., ge=0.0)
    detected_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


def generate_normal_telemetry(
    n_samples: int = 2000,
    seed: int = 42,
) -> np.ndarray:
    """
    Generate realistic multivariate baseline electrical substation telemetry
    matching GridGuard operational distributions:
      - temperature_c:    ~ N(52.0, 9.0)  clipped [22.0, 76.0] °C
      - load_percent:     ~ N(62.0, 10.5) clipped [20.0, 84.0] %
      - sf6_pressure_bar: ~ N(6.05, 0.22) clipped [5.45, 6.75] bar
    Includes realistic positive correlation between feeder load and oil temperature.
    """
    rng = np.random.default_rng(seed)
    load = np.clip(rng.normal(62.0, 10.5, size=n_samples), 20.0, 84.0)
    # Oil temperature rises moderately with feeder load during healthy operation
    temp = np.clip(
        34.0 + 0.28 * load + rng.normal(0.0, 6.0, size=n_samples),
        22.0,
        76.0,
    )
    sf6 = np.clip(rng.normal(6.05, 0.22, size=n_samples), 5.45, 6.75)
    return np.column_stack((temp, load, sf6)).astype(np.float64)


def generate_synthetic_fault_dataset(
    n_normal: int = 1000,
    n_faults_per_type: int = 120,
    seed: int = 101,
) -> Tuple[np.ndarray, np.ndarray, List[str]]:
    """
    Build a labeled synthetic validation benchmark combining healthy telemetry with
    realistic electrical fault bursts:
      - `thermal_buildup`:    transformer oil temp 88..130°C (gradual/rapid heating)
      - `overcurrent_trip`:   feeder load 98..155% with thermal lag
      - `sf6_pressure_drop`:  SF6 GIS pressure 1.8..4.65 bar (compartment leak)
    Returns `(X, y_binary, fault_labels)`.
    """
    rng = np.random.default_rng(seed)
    x_norm = generate_normal_telemetry(n_samples=n_normal, seed=seed + 1)
    y_norm = np.zeros(n_normal, dtype=np.int32)
    labels: List[str] = ["normal"] * n_normal

    # 1. Thermal buildup burst (extreme oil temperature spike / ONAF cooling failure)
    tb_temp = rng.uniform(88.0, 130.0, size=n_faults_per_type)
    tb_load = np.clip(rng.normal(76.0, 8.0, size=n_faults_per_type), 55.0, 92.0)
    tb_sf6 = np.clip(rng.normal(6.02, 0.18, size=n_faults_per_type), 5.5, 6.6)
    x_tb = np.column_stack((tb_temp, tb_load, tb_sf6))
    labels.extend(["thermal_buildup"] * n_faults_per_type)

    # 2. Overcurrent trip burst (both instantaneous feeder spikes and sustained overload with thermal lag)
    oc_load = rng.uniform(98.0, 155.0, size=n_faults_per_type)
    half_oc = n_faults_per_type // 2
    oc_temp_inst = np.clip(rng.normal(54.0, 7.0, size=half_oc), 35.0, 72.0)
    oc_temp_lag = np.clip(
        58.0 + 0.35 * (oc_load[half_oc:] - 70.0) + rng.normal(0.0, 5.0, size=n_faults_per_type - half_oc),
        62.0,
        125.0,
    )
    oc_temp = np.concatenate((oc_temp_inst, oc_temp_lag))
    oc_sf6 = np.clip(rng.normal(6.00, 0.18, size=n_faults_per_type), 5.5, 6.6)
    x_oc = np.column_stack((oc_temp, oc_load, oc_sf6))
    labels.extend(["overcurrent_trip"] * n_faults_per_type)

    # 3. SF6 gas pressure drop burst (gas leak approaching breaker lockout)
    sf6_p = rng.uniform(1.8, 4.65, size=n_faults_per_type)
    sf6_load = np.clip(rng.normal(60.0, 10.0, size=n_faults_per_type), 25.0, 82.0)
    sf6_temp = np.clip(rng.normal(50.0, 7.0, size=n_faults_per_type), 25.0, 72.0)
    x_sf6 = np.column_stack((sf6_temp, sf6_load, sf6_p))
    labels.extend(["sf6_pressure_drop"] * n_faults_per_type)

    x_all = np.vstack((x_norm, x_tb, x_oc, x_sf6)).astype(np.float64)
    y_all = np.concatenate((y_norm, np.ones(3 * n_faults_per_type, dtype=np.int32)))
    return x_all, y_all, labels


class IsolationForestAnomalyDetector:
    """
    Multivariate Isolation Forest detector with threshold calibration and
    < 20ms streaming burst inference on `(temperature_c, load_percent, sf6_pressure_bar)`.
    """

    def __init__(
        self,
        *,
        n_estimators: int = 64,
        max_samples: int = 256,
        contamination: float = 0.015,
        random_state: int = 42,
    ) -> None:
        self.n_estimators = n_estimators
        self.max_samples = max_samples
        self.contamination = contamination
        self.random_state = random_state

        self.scaler = StandardScaler()
        # Single-threaded (`n_jobs=1`) avoids joblib worker-pool overhead on small
        # streaming telemetry bursts, guaranteeing < 20ms latency.
        self.model = IsolationForest(
            n_estimators=n_estimators,
            max_samples=max_samples,
            contamination=contamination,
            random_state=random_state,
            n_jobs=1,
        )
        self.decision_threshold: float = 0.0
        self.is_trained: bool = False
        self.calibration_report: Optional[CalibrationReport] = None
        self._compiled_trees: List[Tuple[Any, np.ndarray]] = []
        self._c_norm: float = 1.0

    @staticmethod
    def _featurize(raw_matrix: np.ndarray) -> np.ndarray:
        """
        Project raw streaming telemetry `(temperature_c, load_percent, sf6_pressure_bar)`
        into a smooth 5D unilateral physical-stress space:
          - `temp_stress   = max(0, temperature_c - 60.0) / 10.0` (thermal buildup)
          - `load_stress   = max(0, load_percent - 70.0) / 12.0`  (overcurrent/overload)
          - `sf6_deficit   = max(0, 6.0 - sf6_pressure_bar) / 0.35` (SF6 gas leaks)
          - `radial_stress = sqrt(temp_stress^2 + load_stress^2 + sf6_deficit^2)`
          - `peak_stress   = max(temp_stress, load_stress, sf6_deficit)`
        Healthy cool/light-load operating points stay compact near the origin while
        both single-axis spikes (e.g. instantaneous overcurrent) and compound faults
        isolate immediately at shallow Isolation Forest tree depths.
        """
        temp = raw_matrix[:, 0]
        load = raw_matrix[:, 1]
        sf6 = raw_matrix[:, 2]
        temp_stress = np.maximum(0.0, temp - 60.0) / 10.0
        load_stress = np.maximum(0.0, load - 70.0) / 12.0
        sf6_deficit = np.maximum(0.0, 6.0 - sf6) / 0.35
        radial_stress = np.sqrt(
            temp_stress * temp_stress + load_stress * load_stress + sf6_deficit * sf6_deficit
        )
        peak_stress = np.maximum(np.maximum(temp_stress, load_stress), sf6_deficit)
        return np.column_stack(
            (temp_stress, load_stress, sf6_deficit, radial_stress, peak_stress)
        ).astype(np.float64)

    def _compile_fast_trees(self) -> None:
        """
        Precompute per-node leaf path penalties for bit-exact Cython tree traversal,
        delivering < 1ms Isolation Forest burst scoring identical to `decision_function`.
        """
        compiled: List[Tuple[Any, np.ndarray]] = []
        for est in self.model.estimators_:
            tr = est.tree_
            depths = np.zeros(tr.node_count, dtype=np.float64)
            stack = [(0, 0)]
            while stack:
                nid, d = stack.pop()
                depths[nid] = d
                left_id, right_id = int(tr.children_left[nid]), int(tr.children_right[nid])
                if left_id != -1:
                    stack.append((left_id, d + 1))
                    stack.append((right_id, d + 1))
            leaf_penalties = depths + _average_path_length(tr.n_node_samples)
            compiled.append((tr, leaf_penalties))
        self._compiled_trees = compiled
        self._c_norm = float(_average_path_length(np.array([self.model._max_samples]))[0])

    def _score_scaled(self, scaled: np.ndarray) -> np.ndarray:
        if not self._compiled_trees:
            return self.model.decision_function(scaled)
        q32 = np.ascontiguousarray(scaled, dtype=np.float32)
        acc = np.zeros(q32.shape[0], dtype=np.float64)
        for tr, lp in self._compiled_trees:
            acc += lp[tr.apply(q32)]
        mean_d = acc / len(self._compiled_trees)
        scores = -(2.0 ** (-mean_d / self._c_norm))
        return scores - float(self.model.offset_)

    def decision_scores(self, raw_matrix: np.ndarray) -> np.ndarray:
        """Compute bit-exact Isolation Forest decision scores for a raw 3-column matrix."""
        feats = self._featurize(np.asarray(raw_matrix, dtype=np.float64))
        scaled = self.scaler.transform(feats)
        return self._score_scaled(scaled)

    @staticmethod
    def _to_matrix(points: Sequence[Union[TelemetryPoint, Dict[str, Any]]]) -> np.ndarray:
        rows = np.empty((len(points), len(ANOMALY_FEATURES)), dtype=np.float64)
        for idx, pt in enumerate(points):
            if isinstance(pt, TelemetryPoint):
                rows[idx, 0] = pt.temperature_c
                rows[idx, 1] = pt.load_percent
                rows[idx, 2] = pt.sf6_pressure_bar
            else:
                rows[idx, 0] = float(
                    pt.get("temperature_c", NOMINAL_DEFAULTS["temperature_c"])
                    if pt.get("temperature_c") is not None
                    else NOMINAL_DEFAULTS["temperature_c"]
                )
                rows[idx, 1] = float(
                    pt.get("load_percent", NOMINAL_DEFAULTS["load_percent"])
                    if pt.get("load_percent") is not None
                    else NOMINAL_DEFAULTS["load_percent"]
                )
                rows[idx, 2] = float(
                    pt.get("sf6_pressure_bar", NOMINAL_DEFAULTS["sf6_pressure_bar"])
                    if pt.get("sf6_pressure_bar") is not None
                    else NOMINAL_DEFAULTS["sf6_pressure_bar"]
                )
        return rows

    def fit(self, x_normal: Optional[np.ndarray] = None) -> "IsolationForestAnomalyDetector":
        """Fit StandardScaler and Isolation Forest on healthy baseline telemetry."""
        train_x = (
            np.asarray(x_normal, dtype=np.float64)
            if x_normal is not None
            else generate_normal_telemetry(n_samples=2500, seed=self.random_state)
        )
        feats = self._featurize(train_x)
        scaled = self.scaler.fit_transform(feats)
        self.model.fit(scaled)
        self._compile_fast_trees()
        self.is_trained = True
        return self

    def calibrate(
        self,
        x_val: Optional[np.ndarray] = None,
        y_val: Optional[np.ndarray] = None,
        fault_labels: Optional[Sequence[str]] = None,
    ) -> CalibrationReport:
        """
        Sweep Isolation Forest `decision_function` thresholds on labeled synthetic
        electrical fault bursts to select the F1-maximizing decision boundary.
        """
        if not self.is_trained:
            self.fit()

        if x_val is None or y_val is None:
            x_val, y_val, fault_labels = generate_synthetic_fault_dataset(
                n_normal=1200,
                n_faults_per_type=150,
                seed=self.random_state + 59,
            )

        raw_scores = self.decision_scores(np.asarray(x_val, dtype=np.float64))
        y_true = np.asarray(y_val, dtype=np.int32)

        # Evaluate candidate thresholds across score distribution
        min_s, max_s = float(np.min(raw_scores)), float(np.max(raw_scores))
        candidates = np.linspace(min_s, max_s, 160)

        best_f1 = -1.0
        best_thr = 0.0
        best_preds = (raw_scores < 0.0).astype(np.int32)

        for thr in candidates:
            preds = (raw_scores < thr).astype(np.int32)
            score_f1 = float(f1_score(y_true, preds, zero_division=0))
            if score_f1 > best_f1:
                best_f1 = score_f1
                best_thr = float(thr)
                best_preds = preds

        self.decision_threshold = round(best_thr, 6)
        prec = float(precision_score(y_true, best_preds, zero_division=0))
        rec = float(recall_score(y_true, best_preds, zero_division=0))

        per_fault_recall: Dict[str, float] = {}
        if fault_labels is not None:
            label_arr = np.asarray(fault_labels)
            for fname in ("thermal_buildup", "overcurrent_trip", "sf6_pressure_drop"):
                mask = label_arr == fname
                if np.any(mask):
                    per_fault_recall[fname] = round(float(np.mean(best_preds[mask] == 1)), 4)

        report = CalibrationReport(
            f1_score=round(best_f1, 4),
            precision=round(prec, 4),
            recall=round(rec, 4),
            decision_threshold=self.decision_threshold,
            normal_samples=int(np.sum(y_true == 0)),
            fault_samples=int(np.sum(y_true == 1)),
            per_fault_recall=per_fault_recall,
        )
        self.calibration_report = report
        return report

    def _classify_point(
        self,
        temp: float,
        load: float,
        sf6: float,
        z_scores: np.ndarray,
        is_anomaly: bool,
    ) -> Tuple[AnomalyType, str, List[str]]:
        if not is_anomaly:
            return AnomalyType.NORMAL, "NORMAL", []

        thermal_breach = temp > 85.0 or z_scores[0] >= 2.8
        load_breach = load > 90.0 or z_scores[1] >= 2.8
        sf6_breach = sf6 < 5.0 or z_scores[2] <= -2.8

        contributors: List[str] = []
        if thermal_breach:
            contributors.append("temperature_c")
        if load_breach:
            contributors.append("load_percent")
        if sf6_breach:
            contributors.append("sf6_pressure_bar")

        if not contributors:
            # Attribute to strongest standardized excursion
            strongest_idx = int(np.argmax(np.abs(z_scores)))
            contributors.append(ANOMALY_FEATURES[strongest_idx])

        # Determine canonical electrical fault archetype
        if sf6_breach and not (thermal_breach or load_breach):
            atype = AnomalyType.SF6_PRESSURE_DROP
        elif load_breach and (load >= 98.0 or (z_scores[1] >= z_scores[0] and not sf6_breach)):
            atype = AnomalyType.OVERCURRENT_TRIP
        elif thermal_breach and not sf6_breach:
            atype = AnomalyType.THERMAL_BUILDUP
        elif len(contributors) >= 2:
            atype = AnomalyType.COMPOUND_FAULT
        else:
            primary = contributors[0]
            if primary == "temperature_c":
                atype = AnomalyType.THERMAL_BUILDUP
            elif primary == "load_percent":
                atype = AnomalyType.OVERCURRENT_TRIP
            elif primary == "sf6_pressure_bar":
                atype = AnomalyType.SF6_PRESSURE_DROP
            else:
                atype = AnomalyType.MULTIVARIATE_OUTLIER

        critical_flag = (
            temp > 85.0
            or load > 95.0
            or sf6 < 5.0
            or float(np.max(np.abs(z_scores))) >= 3.5
        )
        severity = "CRITICAL" if critical_flag else "WARNING"
        return atype, severity, contributors

    @staticmethod
    def _normalize_anomaly_score(raw_score: float, threshold: float) -> float:
        """Map raw Isolation Forest decision score to an intuitive [0.0, 1.0] anomaly risk."""
        margin = threshold - raw_score
        # Sigmoid centered at decision boundary (0.50 at exact threshold, >0.85 on severe outliers)
        risk = 1.0 / (1.0 + float(np.exp(-12.0 * margin)))
        return round(float(np.clip(risk, 0.0, 1.0)), 4)

    def detect_burst(
        self,
        points: Sequence[Union[TelemetryPoint, Dict[str, Any]]],
    ) -> Tuple[List[AnomalyDetectionResult], float]:
        """
        Run multivariate Isolation Forest inference on a streaming telemetry burst.
        Returns `(results, burst_inference_ms)` strictly targeting < 20ms per burst.
        """
        if not self.is_trained:
            self.fit()
            self.calibrate()

        if not points:
            return [], 0.0

        t0 = time.perf_counter()
        matrix = self._to_matrix(points)
        feats = self._featurize(matrix)
        scaled = self.scaler.transform(feats)
        raw_scores = self._score_scaled(scaled)
        burst_ms = round((time.perf_counter() - t0) * 1000.0, 3)

        per_item_ms = round(burst_ms / max(1, len(points)), 3)
        now_utc = datetime.now(timezone.utc)
        results: List[AnomalyDetectionResult] = []

        for idx, pt in enumerate(points):
            raw_s = float(raw_scores[idx])
            is_anom = bool(raw_s < self.decision_threshold)
            temp, load, sf6 = float(matrix[idx, 0]), float(matrix[idx, 1]), float(matrix[idx, 2])
            # Physical z-scores relative to healthy substation baseline distributions
            z_vec = np.array(
                [
                    (temp - 52.0) / 9.0,
                    (load - 62.0) / 10.5,
                    (sf6 - 6.05) / 0.22,
                ],
                dtype=np.float64,
            )
            atype, severity, contributors = self._classify_point(
                temp, load, sf6, z_vec, is_anom
            )

            if isinstance(pt, TelemetryPoint):
                asset_id = pt.asset_id
                asset_type = pt.asset_type
                manufacturer = pt.manufacturer
                substation_id = pt.substation_id
                voltage_rms = pt.voltage_rms
                current_a = pt.current_a
                frequency_hz = pt.frequency_hz
            else:
                asset_id = str(pt.get("asset_id") or pt.get("asset_code") or "AST-UNKNOWN")
                asset_type = pt.get("asset_type")
                manufacturer = pt.get("manufacturer")
                substation_id = pt.get("substation_id")
                voltage_rms = pt.get("voltage_rms")
                current_a = pt.get("current_a")
                frequency_hz = pt.get("frequency_hz")

            results.append(
                AnomalyDetectionResult(
                    asset_id=asset_id,
                    asset_type=asset_type,
                    manufacturer=manufacturer,
                    substation_id=substation_id,
                    is_anomaly=is_anom,
                    anomaly_type=atype,
                    severity=severity,
                    anomaly_score=self._normalize_anomaly_score(raw_s, self.decision_threshold),
                    raw_decision_score=round(raw_s, 6),
                    decision_threshold=self.decision_threshold,
                    contributing_features=contributors,
                    feature_deviations={
                        "temperature_c_z": round(float(z_vec[0]), 3),
                        "load_percent_z": round(float(z_vec[1]), 3),
                        "sf6_pressure_bar_z": round(float(z_vec[2]), 3),
                    },
                    telemetry={
                        "temperature_c": round(temp, 2),
                        "load_percent": round(load, 2),
                        "sf6_pressure_bar": round(sf6, 3),
                        "voltage_rms": voltage_rms,
                        "current_a": current_a,
                        "frequency_hz": frequency_hz,
                    },
                    inference_latency_ms=per_item_ms,
                    detected_at=now_utc,
                )
            )

        return results, burst_ms

    def detect(
        self,
        point: Union[TelemetryPoint, Dict[str, Any]],
    ) -> AnomalyDetectionResult:
        """Run sub-20ms anomaly detection on a single streaming telemetry sample."""
        results, burst_ms = self.detect_burst([point])
        res = results[0]
        res.inference_latency_ms = burst_ms
        return res

    def save(self, path: Union[str, Path] = DEFAULT_MODEL_ARTIFACT_PATH) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "scaler": self.scaler,
            "model": self.model,
            "decision_threshold": self.decision_threshold,
            "n_estimators": self.n_estimators,
            "max_samples": self.max_samples,
            "contamination": self.contamination,
            "random_state": self.random_state,
            "calibration_report": (
                self.calibration_report.model_dump(mode="json")
                if self.calibration_report
                else None
            ),
        }
        joblib.dump(payload, target)
        return target

    @classmethod
    def load(cls, path: Union[str, Path] = DEFAULT_MODEL_ARTIFACT_PATH) -> "IsolationForestAnomalyDetector":
        payload = joblib.load(Path(path))
        instance = cls(
            n_estimators=payload["n_estimators"],
            max_samples=payload["max_samples"],
            contamination=payload["contamination"],
            random_state=payload["random_state"],
        )
        instance.scaler = payload["scaler"]
        instance.model = payload["model"]
        instance.decision_threshold = float(payload["decision_threshold"])
        instance._compile_fast_trees()
        instance.is_trained = True
        if payload.get("calibration_report"):
            instance.calibration_report = CalibrationReport.model_validate(
                payload["calibration_report"]
            )
        return instance


_DETECTOR_LOCK = threading.Lock()
_SHARED_DETECTOR: Optional[IsolationForestAnomalyDetector] = None


def get_anomaly_detector(
    *,
    artifact_path: Path = DEFAULT_MODEL_ARTIFACT_PATH,
    force_retrain: bool = False,
) -> IsolationForestAnomalyDetector:
    """Return process-wide trained and calibrated IsolationForestAnomalyDetector."""
    global _SHARED_DETECTOR
    with _DETECTOR_LOCK:
        if _SHARED_DETECTOR is not None and not force_retrain:
            return _SHARED_DETECTOR

        if not force_retrain and artifact_path.is_file():
            try:
                _SHARED_DETECTOR = IsolationForestAnomalyDetector.load(artifact_path)
                return _SHARED_DETECTOR
            except Exception as exc:
                logger.warning("Failed loading cached anomaly artifact (%s); retraining.", exc)

        detector = IsolationForestAnomalyDetector()
        detector.fit()
        report = detector.calibrate()
        try:
            detector.save(artifact_path)
        except Exception as exc:
            logger.warning("Could not persist anomaly detector artifact: %s", exc)
        logger.info(
            "Trained IsolationForestAnomalyDetector: F1=%.4f Precision=%.4f Recall=%.4f thr=%.5f",
            report.f1_score,
            report.precision,
            report.recall,
            report.decision_threshold,
        )
        _SHARED_DETECTOR = detector
        return _SHARED_DETECTOR
