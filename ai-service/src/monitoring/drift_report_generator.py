"""
GridGuard AI - Executive Data Drift Report Generator (Sprint 7, Student 3)

Renders a one-page executive Matplotlib summary (PNG or PDF) of a DriftReport:
  1. KS statistic per continuous / prediction feature (global), drift highlighted.
  2. PSI per categorical variable with the alert threshold line.
  3. Heatmap of KS D statistic: feature x asset type.
  4. Longitudinal trend of max KS / max PSI across historical evaluations.
"""
from __future__ import annotations

import io
from typing import List, Optional

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

from ..schemas.drift_report import DriftHistoryPoint, DriftReport, DriftStatus, DriftTest  # noqa: E402
from .distribution_comparator import CANONICAL_ASSET_TYPES  # noqa: E402
from .drift_detector import FEATURE_LABELS  # noqa: E402

_NAVY = "#14243A"
_BLUE = "#1769C2"
_RED = "#DC2626"
_GREEN = "#16A34A"
_GREY = "#94A3B8"


def _status_color(status: DriftStatus) -> str:
    return {DriftStatus.DRIFT: _RED, DriftStatus.STABLE: _GREEN}.get(status, _GREY)


def render_executive_report(
    report: DriftReport,
    history: Optional[List[DriftHistoryPoint]] = None,
    fmt: str = "png",
) -> bytes:
    fmt = fmt.lower()
    if fmt not in {"png", "pdf"}:
        raise ValueError("fmt must be 'png' or 'pdf'")
    history = history or []

    fig = plt.figure(figsize=(14, 9.5), dpi=110)
    gs = fig.add_gridspec(3, 2, height_ratios=[0.32, 1.0, 1.0], hspace=0.55, wspace=0.25)

    # ---- Header ---------------------------------------------------------
    ax_h = fig.add_subplot(gs[0, :])
    ax_h.axis("off")
    scope = report.scope_label or ("Fleet-wide" if report.scope_type == "fleet" else f"Substation #{report.scope_id}")
    ax_h.text(0.0, 0.85, "GridGuard - Executive Data Drift Report", fontsize=18, fontweight="bold", color=_NAVY)
    ax_h.text(
        0.0,
        0.35,
        f"Scope: {scope}   |   Generated: {report.generated_at:%Y-%m-%d %H:%M UTC}   |   "
        f"Readings: {report.n_readings}   |   Thresholds: p < {report.thresholds.ks_pvalue_threshold}, "
        f"PSI > {report.thresholds.psi_threshold}",
        fontsize=10,
        color="#526174",
    )
    ax_h.text(
        1.0,
        0.85,
        f"STATUS: {report.status.value}",
        fontsize=15,
        fontweight="bold",
        color=_status_color(report.status),
        ha="right",
    )
    ax_h.text(
        1.0,
        0.35,
        f"Drift warnings: {report.drifted_features_count}   |   Concept: {report.concept_drift.status.value}",
        fontsize=10,
        color="#526174",
        ha="right",
    )

    # ---- 1. KS per feature (global) -------------------------------------
    ax1 = fig.add_subplot(gs[1, 0])
    ks_rows = [f for f in report.features if f.test == DriftTest.KS and f.asset_type is None]
    if report.prediction_drift is not None:
        ks_rows.append(report.prediction_drift)
    labels = [FEATURE_LABELS.get(f.feature, f.feature).replace(" (model output)", "*") for f in ks_rows]
    values = [f.ks_statistic or 0.0 for f in ks_rows]
    colors = [_status_color(f.status) for f in ks_rows]
    bars = ax1.barh(labels, values, color=colors)
    for bar, f in zip(bars, ks_rows):
        txt = "n/a" if f.status == DriftStatus.INSUFFICIENT_DATA else f"p={f.p_value:.1e}"
        ax1.text(bar.get_width() + 0.005, bar.get_y() + bar.get_height() / 2, txt, va="center", fontsize=8)
    ax1.set_title("Kolmogorov-Smirnov D statistic (global)", fontsize=11, color=_NAVY, loc="left")
    ax1.set_xlim(0, max(0.35, max(values or [0]) * 1.35))
    ax1.invert_yaxis()
    ax1.grid(axis="x", alpha=0.25)

    # ---- 2. PSI categorical --------------------------------------------
    ax2 = fig.add_subplot(gs[1, 1])
    psi_rows = [f for f in report.features if f.test == DriftTest.PSI]
    p_labels = [FEATURE_LABELS.get(f.feature, f.feature) for f in psi_rows]
    p_values = [f.psi or 0.0 for f in psi_rows]
    ax2.bar(p_labels, p_values, color=[_status_color(f.status) for f in psi_rows], width=0.5)
    ax2.axhline(report.thresholds.psi_threshold, color=_RED, linestyle="--", linewidth=1.2, label="Alert threshold")
    for i, f in enumerate(psi_rows):
        txt = "INSUFFICIENT DATA" if f.status == DriftStatus.INSUFFICIENT_DATA else f"{f.psi:.3f}"
        ax2.text(i, (f.psi or 0.0) + 0.01, txt, ha="center", fontsize=8)
    ax2.set_title("Population Stability Index (categorical)", fontsize=11, color=_NAVY, loc="left")
    ax2.set_ylim(0, max(report.thresholds.psi_threshold * 1.8, max(p_values or [0]) * 1.3))
    ax2.legend(fontsize=8, loc="upper right")
    ax2.grid(axis="y", alpha=0.25)

    # ---- 3. Heatmap feature x asset type -------------------------------
    ax3 = fig.add_subplot(gs[2, 0])
    hm_features = ["temperature_c", "load_percent"]
    matrix = np.full((len(hm_features), len(CANONICAL_ASSET_TYPES)), np.nan)
    for f in report.features:
        if f.test != DriftTest.KS or f.asset_type is None or f.feature not in hm_features:
            continue
        if f.ks_statistic is None:
            continue
        matrix[hm_features.index(f.feature), CANONICAL_ASSET_TYPES.index(f.asset_type)] = f.ks_statistic
    masked = np.ma.masked_invalid(matrix)
    cmap = plt.get_cmap("Reds").with_extremes(bad="#EEF2F7")
    im = ax3.imshow(masked, cmap=cmap, vmin=0.0, vmax=max(0.3, float(np.nanmax(matrix)) if np.isfinite(matrix).any() else 0.3), aspect="auto")
    ax3.set_xticks(range(len(CANONICAL_ASSET_TYPES)), CANONICAL_ASSET_TYPES, fontsize=9)
    ax3.set_yticks(range(len(hm_features)), [FEATURE_LABELS[f] for f in hm_features], fontsize=9)
    for i in range(matrix.shape[0]):
        for j in range(matrix.shape[1]):
            val = matrix[i, j]
            ax3.text(j, i, "-" if np.isnan(val) else f"{val:.2f}", ha="center", va="center", fontsize=9)
    ax3.set_title("KS D by asset type (stratified)", fontsize=11, color=_NAVY, loc="left")
    fig.colorbar(im, ax=ax3, fraction=0.035, pad=0.02)

    # ---- 4. Longitudinal trend -----------------------------------------
    ax4 = fig.add_subplot(gs[2, 1])
    points = sorted(history, key=lambda h: h.generated_at)
    if points:
        xs = [p.generated_at for p in points]
        ax4.plot(xs, [p.max_ks_statistic or 0.0 for p in points], marker="o", color=_BLUE, label="Max KS D")
        ax4.plot(xs, [p.max_psi or 0.0 for p in points], marker="s", color="#F59E0B", label="Max PSI")
        ax4.axhline(report.thresholds.psi_threshold, color=_RED, linestyle="--", linewidth=1.0)
        drift_x = [p.generated_at for p in points if p.status == DriftStatus.DRIFT]
        if drift_x:
            ax4.scatter(drift_x, [0.0] * len(drift_x), color=_RED, marker="^", label="Drift run", zorder=5)
        ax4.legend(fontsize=8, loc="upper left")
        fig.autofmt_xdate(rotation=25)
    else:
        ax4.text(0.5, 0.5, "No historical runs yet", ha="center", va="center", color=_GREY, transform=ax4.transAxes)
    ax4.set_title("Longitudinal drift trend", fontsize=11, color=_NAVY, loc="left")
    ax4.grid(alpha=0.25)

    buf = io.BytesIO()
    fig.savefig(buf, format=fmt, bbox_inches="tight")
    plt.close(fig)
    return buf.getvalue()
