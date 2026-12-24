"""
GridGuard Chronological ML Backtest Harness (Zero-Leakage Protocol).

Evaluates anomaly detection / failure prediction strictly on a station's real
time-ordered telemetry + fault log dataset:
  1. Chronological train/test split (NO random shuffle across time).
  2. Automatically strips leakage columns (`Health_Score`, `Failure_Risk`, etc.).
  3. Reports Precision, Recall, Mean Lead Time (hours before fault), and
     False Alarms per Asset per Week against an agreed False-Alarm Budget.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence

import numpy as np
from sklearn.ensemble import IsolationForest

LEAKY_COLUMNS = frozenset(
    {
        "health_score",
        "failure_risk",
        "failure_probability",
        "failure_label",
        "fault_label",
        "synthetic_fault",
        "target",
    }
)

DEFAULT_SENSOR_FEATURES = (
    "voltage_rms",
    "current_a",
    "power_w",
    "temperature_c",
    "load_percent",
    "frequency_hz",
    "power_factor",
    "sf6_pressure_bar",
)


@dataclass(frozen=True)
class BacktestReport:
    total_records: int
    train_records: int
    test_records: int
    stripped_leaky_columns: List[str]
    features_used: List[str]
    true_positives: int
    false_positives: int
    false_negatives: int
    precision: float
    recall: float
    mean_lead_time_hours: Optional[float]
    false_alarms_per_asset_per_week: float
    false_alarm_budget: float
    passes_budget: bool
    calibration_status: str


def run_chronological_backtest(
    records: Sequence[Dict[str, Any]],
    *,
    train_ratio: float = 0.7,
    lead_window_hours: float = 24.0,
    false_alarm_budget_per_asset_week: float = 2.0,
    contamination: float = 0.05,
    random_state: int = 42,
) -> BacktestReport:
    """
    Runs a strict chronological IsolationForest backtest on historical station
    records. Each record must have `recorded_at` (ISO str or datetime),
    `asset_code`, numeric sensor readings, and optional boolean `is_fault`.
    """
    if len(records) < 20:
        raise ValueError("Chronological backtest requires at least 20 time-ordered records.")

    # Parse timestamps and sort strictly ascending (chronological)
    def _parse_ts(val: Any) -> datetime:
        if isinstance(val, datetime):
            return val
        raw = str(val).strip()
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        return datetime.fromisoformat(raw)

    ordered = sorted(records, key=lambda r: _parse_ts(r["recorded_at"]))

    # Detect and strip leaky columns
    all_keys = {k for r in ordered for k in r.keys()}
    stripped = sorted(k for k in all_keys if k.lower() in LEAKY_COLUMNS)

    # Select non-leaky numeric sensor features that actually appear in the dataset
    features_used = [
        f
        for f in DEFAULT_SENSOR_FEATURES
        if any(r.get(f) is not None for r in ordered)
    ]
    if not features_used:
        raise ValueError("No valid non-leaky sensor columns found for backtest.")

    split_idx = max(10, int(len(ordered) * train_ratio))
    train_rows = ordered[:split_idx]
    test_rows = ordered[split_idx:]

    def _to_matrix(rows: Sequence[Dict[str, Any]], medians: Optional[np.ndarray] = None) -> tuple[np.ndarray, np.ndarray]:
        mat = np.full((len(rows), len(features_used)), np.nan, dtype=float)
        for i, row in enumerate(rows):
            for j, feat in enumerate(features_used):
                val = row.get(feat)
                if val is not None:
                    mat[i, j] = float(val)
        if medians is None:
            medians = np.nanmedian(mat, axis=0)
            medians = np.where(np.isnan(medians), 0.0, medians)
        inds = np.where(np.isnan(mat))
        mat[inds] = np.take(medians, inds[1])
        return mat, medians

    # Fit ONLY on healthy/historical training period (zero future leakage)
    healthy_train = [r for r in train_rows if not bool(r.get("is_fault", False))]
    if len(healthy_train) < 10:
        healthy_train = list(train_rows)

    X_train, train_medians = _to_matrix(healthy_train)
    X_test, _ = _to_matrix(test_rows, medians=train_medians)

    model = IsolationForest(
        n_estimators=100,
        contamination=min(0.49, max(0.01, contamination)),
        random_state=random_state,
    )
    model.fit(X_train)
    preds = model.predict(X_test)  # -1 = anomaly alarm, 1 = normal

    # Map real fault timestamps per asset in test window
    faults_by_asset: Dict[str, List[datetime]] = {}
    for row in test_rows:
        if bool(row.get("is_fault", False)):
            asset = str(row.get("asset_code", "UNKNOWN"))
            faults_by_asset.setdefault(asset, []).append(_parse_ts(row["recorded_at"]))

    matched_faults: set[tuple[str, datetime]] = set()
    lead_times: List[float] = []
    tp = 0
    fp = 0

    for row, pred in zip(test_rows, preds):
        if pred != -1:
            continue
        asset = str(row.get("asset_code", "UNKNOWN"))
        alarm_ts = _parse_ts(row["recorded_at"])

        # Alarm counts as TP if a real fault happens on that asset within [0, lead_window_hours]
        hit = False
        for fault_ts in faults_by_asset.get(asset, []):
            delta_h = (fault_ts - alarm_ts).total_seconds() / 3600.0
            if 0.0 <= delta_h <= lead_window_hours:
                hit = True
                if (asset, fault_ts) not in matched_faults:
                    matched_faults.add((asset, fault_ts))
                    lead_times.append(delta_h)
                break
        if hit:
            tp += 1
        else:
            fp += 1

    total_real_faults = sum(len(v) for v in faults_by_asset.values())
    fn = max(0, total_real_faults - len(matched_faults))

    precision = round(tp / (tp + fp), 4) if (tp + fp) > 0 else 0.0
    recall = round(len(matched_faults) / total_real_faults, 4) if total_real_faults > 0 else 0.0
    mean_lead = round(sum(lead_times) / len(lead_times), 2) if lead_times else None

    # Compute false alarms / asset / week over test horizon
    test_start = _parse_ts(test_rows[0]["recorded_at"])
    test_end = _parse_ts(test_rows[-1]["recorded_at"])
    test_weeks = max(1.0 / 7.0, (test_end - test_start).total_seconds() / (7.0 * 86400.0))
    unique_assets = max(1, len({str(r.get("asset_code", "UNKNOWN")) for r in test_rows}))
    fa_per_asset_week = round(fp / (unique_assets * test_weeks), 3)
    passes = fa_per_asset_week <= false_alarm_budget_per_asset_week

    if total_real_faults < 3:
        cal_status = "INSUFFICIENT_FAULT_HISTORY (Anomaly Baseline Only)"
    elif passes and recall >= 0.6:
        cal_status = "CALIBRATED_READY"
    else:
        cal_status = "NEEDS_THRESHOLD_TUNING"

    return BacktestReport(
        total_records=len(ordered),
        train_records=len(train_rows),
        test_records=len(test_rows),
        stripped_leaky_columns=stripped,
        features_used=features_used,
        true_positives=tp,
        false_positives=fp,
        false_negatives=fn,
        precision=precision,
        recall=recall,
        mean_lead_time_hours=mean_lead,
        false_alarms_per_asset_per_week=fa_per_asset_week,
        false_alarm_budget=false_alarm_budget_per_asset_week,
        passes_budget=passes,
        calibration_status=cal_status,
    )
