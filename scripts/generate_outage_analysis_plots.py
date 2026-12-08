"""
Script to generate publication-grade statistical analysis plots from notebooks/03_outage_mttr_analysis.ipynb.
Sprint 3: Section 4.3.1 Visual Evidence
Student 3: AI Engineer 1 (Tabular ML & Grid Diagnostics)
"""

import os
import sys
import shutil
from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
import seaborn as sns

# Set style for publication / documentation
plt.style.use("seaborn-v0_8-whitegrid" if "seaborn-v0_8-whitegrid" in plt.style.available else "default")
plt.rcParams["font.sans-serif"] = ["DejaVu Sans", "Arial", "Helvetica"]
plt.rcParams["axes.edgecolor"] = "#cbd5e1"
plt.rcParams["axes.linewidth"] = 0.8

project_root = Path(__file__).resolve().parent.parent
data_path = project_root / "ai-service" / "data" / "raw" / "Smart_Grid_Asset_Management_50000.csv"
output_dir = project_root / "ai-service" / "data" / "reports"
output_dir.mkdir(parents=True, exist_ok=True)

artifacts_dir = Path(r"C:\Users\hp\.gemini\antigravity\brain\4d0b9ed6-5df5-4705-8a76-202dbf859bf4")

print(f"Loading dataset from: {data_path}")
df = pd.read_csv(data_path)

durations = df["Outage_Duration_Minutes"].values
mean_val = float(np.mean(durations))
median_val = float(np.median(durations))
p25_val = float(np.percentile(durations, 25))
p75_val = float(np.percentile(durations, 75))
p95_val = float(np.percentile(durations, 95))
std_val = float(np.std(durations, ddof=1))

# ==============================================================================
# Plot 1: MTTR Distribution & Percentiles (Histogram + KDE + Boxplot)
# ==============================================================================
print("Generating Plot 1: MTTR Histogram with KDE & P50/P95...")
fig, axes = plt.subplots(1, 2, figsize=(14, 5.5), dpi=300)

# Panel A: Histogram + KDE
sns.histplot(
    df["Outage_Duration_Minutes"],
    bins=45,
    kde=True,
    color="#2563eb",
    edgecolor="white",
    alpha=0.75,
    ax=axes[0],
)
axes[0].axvline(mean_val, color="#dc2626", linestyle="--", linewidth=2.2, label=f"Mean (MTTR): {mean_val:.1f} min")
axes[0].axvline(median_val, color="#16a34a", linestyle="-", linewidth=2.2, label=f"Median (P50): {median_val:.1f} min")
axes[0].axvline(p25_val, color="#64748b", linestyle=":", linewidth=1.5, label=f"P25: {p25_val:.1f} min")
axes[0].axvline(p75_val, color="#64748b", linestyle=":", linewidth=1.5, label=f"P75: {p75_val:.1f} min")
axes[0].axvline(p95_val, color="#ea580c", linestyle="-.", linewidth=2.2, label=f"P95: {p95_val:.1f} min")

axes[0].set_title("Grid-Wide Outage Duration (MTTR) Distribution", fontsize=13, fontweight="bold", pad=12)
axes[0].set_xlabel("Outage Duration (Minutes)", fontsize=11, labelpad=8)
axes[0].set_ylabel("Incident Frequency (Count)", fontsize=11, labelpad=8)
axes[0].legend(frameon=True, facecolor="white", edgecolor="#e2e8f0", fontsize=9.5, loc="upper right")
axes[0].grid(True, linestyle="--", alpha=0.5)

# Panel B: Boxplot by Asset Class
order_assets = ["Transformer", "Switch", "Cable", "Pole", "Meter"]
palette_assets = ["#1e40af", "#0284c7", "#0d9488", "#ca8a04", "#7c3aed"]
sns.boxplot(
    data=df,
    x="Asset_Type",
    y="Outage_Duration_Minutes",
    order=order_assets,
    palette=palette_assets,
    hue="Asset_Type",
    legend=False,
    width=0.55,
    fliersize=2,
    ax=axes[1],
)
axes[1].axhline(mean_val, color="#dc2626", linestyle="--", linewidth=1.5, alpha=0.8, label=f"Global Mean ({mean_val:.1f}m)")
axes[1].set_title("MTTR Variance by Equipment Class (IEEE 1366)", fontsize=13, fontweight="bold", pad=12)
axes[1].set_xlabel("Substation Equipment Type", fontsize=11, labelpad=8)
axes[1].set_ylabel("Outage Duration (Minutes)", fontsize=11, labelpad=8)
axes[1].legend(frameon=True, facecolor="white", fontsize=9.5, loc="upper right")
axes[1].grid(True, linestyle="--", alpha=0.5)

plt.tight_layout()
plot1_path = output_dir / "mttr_histogram_kde_p95.png"
plt.savefig(plot1_path, dpi=300, bbox_inches="tight")
plt.close()
print(f"Saved: {plot1_path}")

# ==============================================================================
# Plot 2: Weather Condition Outage Duration (Boxplot + Violin Plot)
# ==============================================================================
print("Generating Plot 2: Weather Violin & Boxplot...")
fig, axes = plt.subplots(1, 2, figsize=(14, 5.5), dpi=300)

weather_order = ["Sunny", "Storm", "Rainy", "Cloudy", "Heatwave"]
weather_palette = ["#f59e0b", "#475569", "#0284c7", "#64748b", "#dc2626"]

# Panel A: Boxplot
sns.boxplot(
    data=df,
    x="Weather_Condition",
    y="Outage_Duration_Minutes",
    order=weather_order,
    palette=weather_palette,
    hue="Weather_Condition",
    legend=False,
    width=0.5,
    fliersize=2,
    ax=axes[0],
)
axes[0].set_title("Outage Duration by Atmospheric Condition (Boxplot)", fontsize=13, fontweight="bold", pad=12)
axes[0].set_xlabel("Weather Regime", fontsize=11, labelpad=8)
axes[0].set_ylabel("Restoration Time (Minutes)", fontsize=11, labelpad=8)
axes[0].grid(True, linestyle="--", alpha=0.5)

# Panel B: Violin Plot
sns.violinplot(
    data=df,
    x="Weather_Condition",
    y="Outage_Duration_Minutes",
    order=weather_order,
    palette=weather_palette,
    hue="Weather_Condition",
    legend=False,
    inner="quartile",
    cut=0,
    ax=axes[1],
)
axes[1].set_title("Restoration Density Distribution by Weather Regime (Violin)", fontsize=13, fontweight="bold", pad=12)
axes[1].set_xlabel("Weather Regime", fontsize=11, labelpad=8)
axes[1].set_ylabel("Restoration Time (Minutes)", fontsize=11, labelpad=8)
axes[1].grid(True, linestyle="--", alpha=0.5)

plt.tight_layout()
plot2_path = output_dir / "weather_impact_violin_boxplot.png"
plt.savefig(plot2_path, dpi=300, bbox_inches="tight")
plt.close()
print(f"Saved: {plot2_path}")

# ==============================================================================
# Plot 3: 4-Panel Master Executive Dashboard Panel for Section 4.3.1
# ==============================================================================
print("Generating Plot 3: 4-Panel Master Statistical Evidence Dashboard...")
fig, axes = plt.subplots(2, 2, figsize=(16, 11), dpi=300)

# (0, 0) MTTR Distribution
sns.histplot(df["Outage_Duration_Minutes"], bins=40, kde=True, color="#2563eb", ax=axes[0, 0])
axes[0, 0].axvline(mean_val, color="#dc2626", linestyle="--", linewidth=2, label=f"Mean: {mean_val:.1f}m")
axes[0, 0].axvline(median_val, color="#16a34a", linestyle="-", linewidth=2, label=f"Median: {median_val:.1f}m")
axes[0, 0].axvline(p95_val, color="#ea580c", linestyle="-.", linewidth=2, label=f"P95: {p95_val:.1f}m")
axes[0, 0].set_title("(A) Outage Duration (MTTR) Histogram & Percentiles", fontsize=12, fontweight="bold")
axes[0, 0].set_xlabel("Outage Duration (Minutes)", fontsize=10)
axes[0, 0].set_ylabel("Incident Frequency", fontsize=10)
axes[0, 0].legend(fontsize=9, loc="upper right")

# (0, 1) Incidents by Asset Type
asset_counts = df["Asset_Type"].value_counts()
axes[0, 1].bar(asset_counts.index, asset_counts.values, color="#0284c7", edgecolor="black", alpha=0.85, width=0.55)
axes[0, 1].set_title("(B) Historical Failure Incidents by Asset Class", fontsize=12, fontweight="bold")
axes[0, 1].set_xlabel("Equipment Class", fontsize=10)
axes[0, 1].set_ylabel("Incident Count (N)", fontsize=10)
axes[0, 1].set_ylim(9000, 10500)
for i, v in enumerate(asset_counts.values):
    axes[0, 1].text(i, v + 35, f"{v:,}\n({v/len(df)*100:.1f}%)", ha="center", fontsize=8.5, fontweight="bold")

# (1, 0) Weather Impact Violin Plot
sns.violinplot(
    data=df,
    x="Weather_Condition",
    y="Outage_Duration_Minutes",
    order=weather_order,
    palette=weather_palette,
    hue="Weather_Condition",
    legend=False,
    inner="quartile",
    cut=0,
    ax=axes[1, 0],
)
axes[1, 0].set_title("(C) Weather Condition Restoration Time Densities (ANOVA p=0.33)", fontsize=12, fontweight="bold")
axes[1, 0].set_xlabel("Atmospheric Weather Condition", fontsize=10)
axes[1, 0].set_ylabel("Duration (Minutes)", fontsize=10)

# (1, 1) Cross-Tabulation Heatmap (Asset Type vs Failure Risk)
ct = pd.crosstab(df["Asset_Type"], df["Failure_Risk"], normalize="index") * 100
sns.heatmap(ct, annot=True, fmt=".2f", cmap="Blues", cbar_kws={"label": "Row %"}, ax=axes[1, 1])
axes[1, 1].set_title("(D) Asset Class vs Failure Risk Cross-Distribution (%)", fontsize=12, fontweight="bold")
axes[1, 1].set_ylabel("Asset Type", fontsize=10)
axes[1, 1].set_xlabel("Failure Severity (Risk Level)", fontsize=10)

plt.suptitle("GridGuard AI - Sprint 3 Statistical Analysis & Outage Diagnostics Evidence (Section 4.3.1)", fontsize=15, fontweight="bold", y=0.995)
plt.tight_layout()
plot3_path = output_dir / "sprint3_outage_statistical_evidence_panel.png"
plt.savefig(plot3_path, dpi=300, bbox_inches="tight")
plt.close()
print(f"Saved: {plot3_path}")

# Copy to conversation artifacts directory if it exists
if artifacts_dir.exists():
    for p in [plot1_path, plot2_path, plot3_path]:
        shutil.copy(p, artifacts_dir / p.name)
        print(f"Copied to artifacts: {artifacts_dir / p.name}")

print("All statistical evidence plots successfully generated!")
