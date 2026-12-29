"""
GridGuard AI - Benchmark Distribution Comparator (Sprint 7, Student 3)

Statistical primitives for Data Drift monitoring:
  * BaselineDistribution  - cached reference distribution built from the 50,000-record
                            Smart Grid benchmark (Temperature, Load %, Failure Probability,
                            Asset Type, Weather) plus a documented synthetic SF6 reference.
  * ks_two_sample         - Kolmogorov-Smirnov two-sample test for continuous features.
  * psi_categorical       - Population Stability Index for categorical variables.
  * psi_continuous        - Quantile-binned PSI for continuous features (supporting metric).

The SF6 column does not exist in the benchmark CSV. Its reference is the same healthy
GIS distribution used by the Isolation Forest anomaly detector, N(6.05, 0.22) bar clipped
to [5.45, 6.75], and every SF6 result is tagged `synthetic_reference` until real station
history replaces it.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
import threading
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import numpy as np
import pandas as pd
from scipy import stats

DEFAULT_BASELINE_PATH = (
    Path(__file__).resolve().parent.parent.parent
    / "data"
    / "raw"
    / "Smart_Grid_Asset_Management_50000.csv"
)

# Live telemetry field -> benchmark CSV column
CONTINUOUS_FEATURE_COLUMNS: Dict[str, str] = {
    "temperature_c": "Temperature",
    "load_percent": "Load_Percentage",
}
SYNTHETIC_CONTINUOUS_FEATURES: Tuple[str, ...] = ("sf6_pressure_bar",)
PREDICTION_FEATURE_COLUMN: Tuple[str, str] = ("failure_probability", "Failure_Probability")
CATEGORICAL_FEATURE_COLUMNS: Dict[str, str] = {
    "asset_type": "Asset_Type",
    "weather_condition": "Weather_Condition",
}

CANONICAL_ASSET_TYPES: Tuple[str, ...] = ("Transformer", "Switch", "Cable", "Meter", "Pole")
CANONICAL_WEATHER: Tuple[str, ...] = ("Sunny", "Cloudy", "Rainy", "Storm", "Heatwave")

SF6_REFERENCE_MEAN = 6.05
SF6_REFERENCE_STD = 0.22
SF6_REFERENCE_CLIP = (5.45, 6.75)
SF6_REFERENCE_SAMPLES = 50_000
SF6_REFERENCE_SEED = 20260707

PSI_EPSILON = 1e-4

_WEATHER_ALIASES: Dict[str, str] = {
    "sunny": "Sunny",
    "clear": "Sunny",
    "cloudy": "Cloudy",
    "overcast": "Cloudy",
    "rainy": "Rainy",
    "rain": "Rainy",
    "drizzle": "Rainy",
    "storm": "Storm",
    "stormy": "Storm",
    "thunderstorm": "Storm",
    "heatwave": "Heatwave",
    "heat wave": "Heatwave",
    "hot": "Heatwave",
}


def normalize_asset_type(value: Optional[str]) -> Optional[str]:
    """Map free-text asset types onto the 5 canonical GridGuard categories."""
    if value is None:
        return None
    clean = str(value).strip().lower()
    if not clean:
        return None
    for canonical in CANONICAL_ASSET_TYPES:
        if clean == canonical.lower() or clean.startswith(canonical.lower()):
            return canonical
    if "breaker" in clean or "switchgear" in clean or "gis" in clean:
        return "Switch"
    if "trafo" in clean or "transformer" in clean:
        return "Transformer"
    return None


def normalize_weather(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    clean = str(value).strip().lower()
    if not clean:
        return None
    return _WEATHER_ALIASES.get(clean)


def _finite(values: Iterable[Optional[float]]) -> np.ndarray:
    arr = np.asarray([v for v in values if v is not None], dtype=np.float64)
    if arr.size == 0:
        return arr
    return arr[np.isfinite(arr)]


def ks_two_sample(reference: np.ndarray, current: np.ndarray) -> Tuple[float, float]:
    """Two-sample Kolmogorov-Smirnov test. Returns (D statistic, p-value)."""
    if reference.size == 0 or current.size == 0:
        raise ValueError("KS test requires non-empty reference and current samples.")
    res = stats.ks_2samp(reference, current, alternative="two-sided", method="auto")
    return float(res.statistic), float(res.pvalue)


def _distribution(counts: Mapping[str, int], categories: Sequence[str]) -> Dict[str, float]:
    total = float(sum(counts.get(c, 0) for c in categories))
    if total <= 0:
        return {c: 0.0 for c in categories}
    return {c: counts.get(c, 0) / total for c in categories}


def psi_from_proportions(
    reference: Mapping[str, float],
    current: Mapping[str, float],
    categories: Sequence[str],
    epsilon: float = PSI_EPSILON,
) -> float:
    """PSI = sum((cur - ref) * ln(cur / ref)) with epsilon smoothing for empty buckets."""
    psi = 0.0
    for c in categories:
        r = max(float(reference.get(c, 0.0)), epsilon)
        q = max(float(current.get(c, 0.0)), epsilon)
        psi += (q - r) * np.log(q / r)
    return float(psi)


def psi_categorical(
    reference_counts: Mapping[str, int],
    current_counts: Mapping[str, int],
    categories: Optional[Sequence[str]] = None,
    epsilon: float = PSI_EPSILON,
) -> Tuple[float, Dict[str, float], Dict[str, float]]:
    """Population Stability Index across categorical buckets."""
    cats = list(categories) if categories else sorted(set(reference_counts) | set(current_counts))
    ref_dist = _distribution(reference_counts, cats)
    cur_dist = _distribution(current_counts, cats)
    return psi_from_proportions(ref_dist, cur_dist, cats, epsilon), ref_dist, cur_dist


def psi_continuous(
    reference: np.ndarray,
    current: np.ndarray,
    n_bins: int = 10,
    epsilon: float = PSI_EPSILON,
) -> float:
    """Quantile-binned PSI for continuous features (bins defined on the reference)."""
    if reference.size == 0 or current.size == 0:
        raise ValueError("PSI requires non-empty reference and current samples.")
    edges = np.unique(np.quantile(reference, np.linspace(0.0, 1.0, n_bins + 1)))
    if edges.size < 2:
        edges = np.array([reference.min() - 0.5, reference.max() + 0.5])
    edges[0], edges[-1] = -np.inf, np.inf
    ref_hist, _ = np.histogram(reference, bins=edges)
    cur_hist, _ = np.histogram(current, bins=edges)
    ref_p = ref_hist / max(ref_hist.sum(), 1)
    cur_p = cur_hist / max(cur_hist.sum(), 1)
    ref_p = np.clip(ref_p, epsilon, None)
    cur_p = np.clip(cur_p, epsilon, None)
    return float(np.sum((cur_p - ref_p) * np.log(cur_p / ref_p)))


@dataclass
class BaselineDistribution:
    """Immutable reference distribution for drift comparisons."""

    source_path: str
    n_records: int
    continuous: Dict[str, np.ndarray]
    continuous_by_asset: Dict[str, Dict[str, np.ndarray]]
    categorical_counts: Dict[str, Dict[str, int]]
    categories: Dict[str, Tuple[str, ...]]
    reference_brier: float
    synthetic_features: Tuple[str, ...] = field(default=SYNTHETIC_CONTINUOUS_FEATURES)

    def reference_for(self, feature: str, asset_type: Optional[str] = None) -> np.ndarray:
        if feature in self.synthetic_features or asset_type is None:
            return self.continuous[feature]
        return self.continuous_by_asset.get(asset_type, {}).get(feature, np.empty(0))

    def summary(self) -> Dict[str, object]:
        def _stats(arr: np.ndarray) -> Dict[str, float]:
            return {
                "n": int(arr.size),
                "mean": round(float(arr.mean()), 4),
                "std": round(float(arr.std()), 4),
                "p05": round(float(np.quantile(arr, 0.05)), 4),
                "p50": round(float(np.quantile(arr, 0.50)), 4),
                "p95": round(float(np.quantile(arr, 0.95)), 4),
            }

        return {
            "source_path": self.source_path,
            "n_records": self.n_records,
            "continuous": {k: _stats(v) for k, v in self.continuous.items()},
            "categorical": {
                k: _distribution(v, self.categories[k]) for k, v in self.categorical_counts.items()
            },
            "synthetic_reference_features": list(self.synthetic_features),
            "sf6_reference": {
                "mean": SF6_REFERENCE_MEAN,
                "std": SF6_REFERENCE_STD,
                "clip": list(SF6_REFERENCE_CLIP),
            },
            "reference_brier": round(self.reference_brier, 5),
        }


def _synthetic_sf6_reference() -> np.ndarray:
    rng = np.random.default_rng(SF6_REFERENCE_SEED)
    return np.clip(
        rng.normal(SF6_REFERENCE_MEAN, SF6_REFERENCE_STD, size=SF6_REFERENCE_SAMPLES),
        *SF6_REFERENCE_CLIP,
    ).astype(np.float64)


def build_baseline_from_frame(df: pd.DataFrame, source_path: str = "<in-memory>") -> BaselineDistribution:
    required = {
        "Asset_Type",
        "Weather_Condition",
        "Temperature",
        "Load_Percentage",
        "Failure_Probability",
    }
    missing = required - set(df.columns)
    if missing:
        raise ValueError(f"Baseline dataset is missing required columns: {sorted(missing)}")

    frame = df.copy()
    frame["_asset"] = frame["Asset_Type"].map(normalize_asset_type)
    frame["_weather"] = frame["Weather_Condition"].map(normalize_weather)

    continuous: Dict[str, np.ndarray] = {}
    for feat, col in CONTINUOUS_FEATURE_COLUMNS.items():
        continuous[feat] = _finite(pd.to_numeric(frame[col], errors="coerce").tolist())
    pred_feat, pred_col = PREDICTION_FEATURE_COLUMN
    continuous[pred_feat] = _finite(pd.to_numeric(frame[pred_col], errors="coerce").tolist())
    continuous["sf6_pressure_bar"] = _synthetic_sf6_reference()

    by_asset: Dict[str, Dict[str, np.ndarray]] = {}
    for asset in CANONICAL_ASSET_TYPES:
        sub = frame[frame["_asset"] == asset]
        by_asset[asset] = {
            feat: _finite(pd.to_numeric(sub[col], errors="coerce").tolist())
            for feat, col in CONTINUOUS_FEATURE_COLUMNS.items()
        }

    categorical_counts = {
        "asset_type": {k: int(v) for k, v in frame["_asset"].dropna().value_counts().items()},
        "weather_condition": {k: int(v) for k, v in frame["_weather"].dropna().value_counts().items()},
    }

    # Reference Brier score: benchmark probability vs. benchmark outage label
    label_col = "Predicted_Outage" if "Predicted_Outage" in frame.columns else None
    if label_col is not None:
        y = frame[label_col].astype(str).str.strip().str.lower().isin({"yes", "1", "true"}).astype(float)
        p = pd.to_numeric(frame[pred_col], errors="coerce").fillna(0.0).clip(0.0, 1.0)
        reference_brier = float(np.mean((p.to_numpy() - y.to_numpy()) ** 2))
    else:
        reference_brier = 0.25

    return BaselineDistribution(
        source_path=source_path,
        n_records=int(len(frame)),
        continuous=continuous,
        continuous_by_asset=by_asset,
        categorical_counts=categorical_counts,
        categories={"asset_type": CANONICAL_ASSET_TYPES, "weather_condition": CANONICAL_WEATHER},
        reference_brier=reference_brier,
    )


_baseline_lock = threading.Lock()


@lru_cache(maxsize=4)
def _load_baseline_cached(path_str: str) -> BaselineDistribution:
    path = Path(path_str)
    if not path.is_file():
        raise FileNotFoundError(f"Drift baseline dataset not found at: {path.resolve()}")
    df = pd.read_csv(path)
    return build_baseline_from_frame(df, source_path=str(path))


def load_baseline(path: Optional[str | Path] = None) -> BaselineDistribution:
    """Load (and cache) the 50,000-record benchmark reference distribution."""
    target = str(Path(path) if path else DEFAULT_BASELINE_PATH)
    with _baseline_lock:
        return _load_baseline_cached(target)


def count_categories(values: Iterable[Optional[str]], categories: Sequence[str]) -> Dict[str, int]:
    counts = {c: 0 for c in categories}
    for v in values:
        if v in counts:
            counts[v] += 1
    return counts


def split_by_asset(
    rows: Sequence[Tuple[Optional[str], Optional[float]]]
) -> Dict[str, List[float]]:
    buckets: Dict[str, List[float]] = {}
    for asset, value in rows:
        if asset is None or value is None:
            continue
        buckets.setdefault(asset, []).append(float(value))
    return buckets
