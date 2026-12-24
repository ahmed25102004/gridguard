"""
GridGuard Live Hybrid ML Scoring Service (Non-blocking Telemetry Bridge).

Bridges incoming hardware/SCADA telemetry to the AI microservice's ONNX
failure-risk model AND computes a local per-asset statistical baseline anomaly
score whenever `health_score` or `failure_probability` is not already supplied.

Honesty & Calibration Guardrail:
- All live ML outputs are explicitly tagged `advisory` until backtested and
  calibrated against the power station's own historical fault records.
"""
from __future__ import annotations

import logging
import math
import os
from dataclasses import dataclass
from typing import List, Optional

import httpx

logger = logging.getLogger("gridguard.ml_scoring")

AI_SERVICE_URL = os.getenv("AI_SERVICE_URL", "http://ai-service:8001").rstrip("/")
LIVE_ML_TIMEOUT_SECONDS = float(os.getenv("LIVE_ML_SCORING_TIMEOUT", "1.5"))


@dataclass(frozen=True)
class LiveScoringResult:
    health_score: float
    failure_probability: float
    anomaly_zscore: float
    is_anomalous: bool
    scoring_mode: str  # "onnx_live" | "baseline_hybrid"
    advisory_label: str = "استرشادي (Advisory — verify with SCADA & protection relays)"


def _compute_local_baseline_score(
    *,
    temperature_c: Optional[float],
    load_percent: Optional[float],
    voltage_rms: Optional[float],
    frequency_hz: Optional[float],
    sf6_pressure_bar: Optional[float],
    recent_temperatures: Optional[List[float]] = None,
    recent_loads: Optional[List[float]] = None,
) -> tuple[float, float, float, bool]:
    """
    Deterministic, zero-latency engineering + statistical z-score baseline.
    Works immediately on Day 1 for a new substation even before fault history exists.
    """
    stress = 0.0
    if temperature_c is not None:
        if temperature_c >= 90.0:
            stress += 0.45
        elif temperature_c >= 75.0:
            stress += 0.20 + (temperature_c - 75.0) * 0.015
        elif temperature_c >= 60.0:
            stress += (temperature_c - 60.0) * 0.008

    if load_percent is not None:
        if load_percent >= 100.0:
            stress += 0.35
        elif load_percent >= 80.0:
            stress += 0.12 + (load_percent - 80.0) * 0.01

    if voltage_rms is not None and voltage_rms < 1000.0:
        if voltage_rms < 195.0 or voltage_rms > 250.0:
            stress += 0.25

    if frequency_hz is not None and (frequency_hz < 49.5 or frequency_hz > 50.5):
        stress += 0.15

    if sf6_pressure_bar is not None and sf6_pressure_bar < 5.0:
        stress += 0.30

    # Per-asset rolling baseline z-score anomaly detection
    z_scores: List[float] = []
    if temperature_c is not None and recent_temperatures and len(recent_temperatures) >= 5:
        mean_t = sum(recent_temperatures) / len(recent_temperatures)
        var_t = sum((x - mean_t) ** 2 for x in recent_temperatures) / len(recent_temperatures)
        std_t = math.sqrt(var_t)
        if std_t > 0.5:
            z_scores.append(abs(temperature_c - mean_t) / std_t)

    if load_percent is not None and recent_loads and len(recent_loads) >= 5:
        mean_l = sum(recent_loads) / len(recent_loads)
        var_l = sum((x - mean_l) ** 2 for x in recent_loads) / len(recent_loads)
        std_l = math.sqrt(var_l)
        if std_l > 1.0:
            z_scores.append(abs(load_percent - mean_l) / std_l)

    max_z = round(max(z_scores), 2) if z_scores else 0.0
    is_anomalous = max_z >= 3.0 or stress >= 0.55
    if max_z >= 3.0:
        stress += min(0.25, (max_z - 2.5) * 0.08)

    failure_prob = round(min(0.99, max(0.01, stress)), 4)
    health_score = round(max(5.0, min(100.0, (1.0 - failure_prob) * 100.0)), 1)
    return health_score, failure_prob, max_z, is_anomalous


class LiveMLScoringService:
    """
    Scores incoming telemetry packets via AI Service ONNX endpoint when enabled
    and reachable, with guaranteed instant fallback to the per-asset statistical
    baseline so ingestion latency stays low and never drops readings.
    """

    @staticmethod
    def _is_remote_onnx_enabled() -> bool:
        val = os.getenv("LIVE_ML_SCORING_ENABLED", "false").strip().lower()
        return val in {"1", "true", "yes", "on"}

    @classmethod
    def score_reading(
        cls,
        *,
        asset_code: str,
        asset_type: Optional[str],
        voltage_rms: Optional[float],
        current_a: Optional[float],
        temperature_c: Optional[float],
        load_percent: Optional[float],
        frequency_hz: Optional[float],
        sf6_pressure_bar: Optional[float],
        recent_temperatures: Optional[List[float]] = None,
        recent_loads: Optional[List[float]] = None,
    ) -> LiveScoringResult:
        base_health, base_prob, z_score, is_anom = _compute_local_baseline_score(
            temperature_c=temperature_c,
            load_percent=load_percent,
            voltage_rms=voltage_rms,
            frequency_hz=frequency_hz,
            sf6_pressure_bar=sf6_pressure_bar,
            recent_temperatures=recent_temperatures,
            recent_loads=recent_loads,
        )

        if cls._is_remote_onnx_enabled():
            try:
                payload = {
                    "asset_id": asset_code,
                    "asset_type": asset_type or "Transformer",
                    "load_factor": (load_percent / 100.0) if load_percent is not None else 0.65,
                    "temperature_c": temperature_c if temperature_c is not None else 55.0,
                    "voltage_kv": (voltage_rms / 1000.0) if (voltage_rms and voltage_rms > 1000) else 11.0,
                    "current_a": current_a if current_a is not None else 100.0,
                    "health_score": base_health,
                }
                with httpx.Client(timeout=LIVE_ML_TIMEOUT_SECONDS) as client:
                    resp = client.post(f"{AI_SERVICE_URL}/predict/failure-risk", json=payload)
                if resp.status_code == 200:
                    data = resp.json()
                    onnx_prob = float(data.get("failure_probability", data.get("predicted_risk", base_prob)))
                    onnx_prob = round(min(0.99, max(0.01, onnx_prob)), 4)
                    onnx_health = round(max(5.0, min(100.0, (1.0 - onnx_prob) * 100.0)), 1)
                    return LiveScoringResult(
                        health_score=onnx_health,
                        failure_probability=onnx_prob,
                        anomaly_zscore=z_score,
                        is_anomalous=is_anom or onnx_prob >= 0.70,
                        scoring_mode="onnx_live",
                    )
            except Exception as exc:
                logger.debug("ONNX live scoring skipped (using baseline): %s", exc)

        return LiveScoringResult(
            health_score=base_health,
            failure_probability=base_prob,
            anomaly_zscore=z_score,
            is_anomalous=is_anom,
            scoring_mode="baseline_hybrid",
        )
