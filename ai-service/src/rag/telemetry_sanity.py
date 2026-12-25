"""
Physical Sanity Checker for Live Substation Telemetry passed into RAG Chat.

Prevents the AI assistant from blindly reasoning over physically inconsistent
or mis-scaled sensor data (e.g., 12.4 A reported on a 25 MVA / 33 kV transformer
claiming 92% load, where true 3-phase full-load current is ~437 A).
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional


def check_telemetry_sanity(
    *,
    asset_code: Optional[str] = None,
    asset_type: Optional[str] = None,
    capacity_kva: Optional[float] = None,
    voltage_rating_kv: Optional[float] = None,
    telemetry: Optional[Dict[str, Any]] = None,
) -> List[str]:
    """
    Validates live sensor telemetry against nameplate electrical ratings.
    Returns a list of concise, explicit engineering sanity warnings (empty if consistent).
    """
    if not telemetry or not isinstance(telemetry, dict):
        return []

    warnings: List[str] = []
    label = asset_code or (asset_type or "Asset")

    voltage_rms = _as_float(telemetry.get("voltage_rms"))
    current_a = _as_float(telemetry.get("current_a"))
    power_w = _as_float(telemetry.get("power_w"))
    load_pct = _as_float(telemetry.get("load_percent"))
    temp_c = _as_float(telemetry.get("temperature_c"))
    freq_hz = _as_float(telemetry.get("frequency_hz"))
    sf6_bar = _as_float(telemetry.get("sf6_pressure_bar"))

    # 1. Nameplate 3-phase current vs reported current & load_percent consistency
    if (
        capacity_kva is not None
        and capacity_kva > 0
        and voltage_rating_kv is not None
        and voltage_rating_kv > 0
        and current_a is not None
        and load_pct is not None
        and load_pct >= 10.0
    ):
        rated_current_a = capacity_kva / (math.sqrt(3.0) * voltage_rating_kv)
        expected_current_a = rated_current_a * (load_pct / 100.0)
        if expected_current_a > 20.0:
            ratio = current_a / expected_current_a if expected_current_a > 0 else 1.0
            if ratio < 0.25 or ratio > 4.0:
                mva_str = (
                    f"{capacity_kva / 1000.0:g} MVA"
                    if capacity_kva >= 1000.0
                    else f"{capacity_kva:g} kVA"
                )
                warnings.append(
                    f"Telemetry sanity warning ({label}): {current_a:.1f} A at {load_pct:.0f}% load "
                    f"is physically inconsistent with a {mva_str} / {voltage_rating_kv:g} kV nameplate "
                    f"(expected ~{expected_current_a:.0f} A primary current). Check CT ratio or sensor scaling "
                    f"before relying on this reading."
                )

    # 2. HV/MV nameplate vs LV voltage reading without secondary indication
    if (
        voltage_rating_kv is not None
        and voltage_rating_kv >= 6.0
        and voltage_rms is not None
        and 50.0 <= voltage_rms <= 500.0
    ):
        warnings.append(
            f"Telemetry scale note ({label}): reported voltage ({voltage_rms:.1f} V) appears to be "
            f"LV/PT-secondary scale rather than {voltage_rating_kv:g} kV primary bus voltage."
        )

    # 3. Active power vs V * I apparent power bound (P cannot greatly exceed V * I * sqrt(3))
    if (
        voltage_rms is not None
        and voltage_rms > 0
        and current_a is not None
        and current_a > 0
        and power_w is not None
        and power_w > 0
    ):
        max_apparent_va = voltage_rms * current_a * math.sqrt(3.0) * 1.15
        if power_w > max_apparent_va:
            warnings.append(
                f"Telemetry sanity warning ({label}): active power ({power_w:.0f} W) exceeds "
                f"maximum apparent power from voltage ({voltage_rms:.1f} V) and current ({current_a:.1f} A)."
            )

    # 4. Physical bounds on temperature, frequency, SF6
    if temp_c is not None and (temp_c < -30.0 or temp_c > 200.0):
        warnings.append(
            f"Telemetry sanity warning ({label}): temperature {temp_c:.1f}°C is outside realistic sensor range (-30..200°C)."
        )
    if freq_hz is not None and (freq_hz < 45.0 or freq_hz > 65.0):
        warnings.append(
            f"Telemetry sanity warning ({label}): grid frequency {freq_hz:.2f} Hz is outside physical range (45..65 Hz)."
        )
    if sf6_bar is not None and (sf6_bar < 0.0 or sf6_bar > 12.0):
        warnings.append(
            f"Telemetry sanity warning ({label}): SF6 pressure {sf6_bar:.2f} bar is outside normal gauge bounds (0..12 bar)."
        )

    return warnings


def _as_float(val: Any) -> Optional[float]:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None
