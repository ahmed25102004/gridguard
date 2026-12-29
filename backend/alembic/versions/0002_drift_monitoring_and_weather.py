"""Add drift_runs, drift_feature_metrics tables and telemetry_readings.weather_condition

Revision ID: 0002_drift_monitoring_and_weather
Revises: 0001_initial_schema
Create Date: 2026-12-29
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0002_drift_monitoring_and_weather"
down_revision: Union[str, None] = "0001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if inspector.has_table("telemetry_readings"):
        cols = {c["name"] for c in inspector.get_columns("telemetry_readings")}
        if "weather_condition" not in cols:
            op.add_column(
                "telemetry_readings",
                sa.Column("weather_condition", sa.String(length=30), nullable=True),
            )

    if not inspector.has_table("drift_runs"):
        op.create_table(
            "drift_runs",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("report_id", sa.String(length=64), nullable=False, unique=True),
            sa.Column("scope_type", sa.String(length=20), nullable=False, server_default="fleet"),
            sa.Column(
                "substation_id",
                sa.Integer(),
                sa.ForeignKey("substations.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("scope_label", sa.String(length=120), nullable=True),
            sa.Column("trigger_source", sa.String(length=32), nullable=False, server_default="scheduled"),
            sa.Column(
                "triggered_by_id",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("window_start", sa.DateTime(timezone=True), nullable=True),
            sa.Column("window_end", sa.DateTime(timezone=True), nullable=True),
            sa.Column("n_readings", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("status", sa.String(length=24), nullable=False, server_default="INSUFFICIENT_DATA"),
            sa.Column("drifted_features_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("max_ks_statistic", sa.Float(), nullable=True),
            sa.Column("max_psi", sa.Float(), nullable=True),
            sa.Column("prediction_drift_status", sa.String(length=24), nullable=True),
            sa.Column("prediction_ks_statistic", sa.Float(), nullable=True),
            sa.Column("prediction_p_value", sa.Float(), nullable=True),
            sa.Column(
                "concept_drift_status",
                sa.String(length=24),
                nullable=False,
                server_default="INSUFFICIENT_LABELS",
            ),
            sa.Column("concept_n_labels", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("concept_live_brier", sa.Float(), nullable=True),
            sa.Column("concept_reference_brier", sa.Float(), nullable=True),
            sa.Column("concept_brier_delta", sa.Float(), nullable=True),
            sa.Column("evaluation_ms", sa.Float(), nullable=False, server_default="0"),
            sa.Column("thresholds_json", sa.Text(), nullable=True),
            sa.Column("raw_report_json", sa.Text(), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
        )
        op.create_index("ix_drift_runs_report_id", "drift_runs", ["report_id"], unique=True)
        op.create_index("ix_drift_runs_scope_type", "drift_runs", ["scope_type"])
        op.create_index("ix_drift_runs_substation_id", "drift_runs", ["substation_id"])
        op.create_index("ix_drift_runs_status", "drift_runs", ["status"])
        op.create_index("ix_drift_runs_created_at", "drift_runs", ["created_at"])

    if not inspector.has_table("drift_feature_metrics"):
        op.create_table(
            "drift_feature_metrics",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "drift_run_id",
                sa.Integer(),
                sa.ForeignKey("drift_runs.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("feature", sa.String(length=64), nullable=False),
            sa.Column("feature_type", sa.String(length=24), nullable=False),
            sa.Column("asset_type", sa.String(length=50), nullable=True),
            sa.Column("test", sa.String(length=16), nullable=False),
            sa.Column("status", sa.String(length=24), nullable=False),
            sa.Column("drift_detected", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("n_reference", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("n_current", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("ks_statistic", sa.Float(), nullable=True),
            sa.Column("p_value", sa.Float(), nullable=True),
            sa.Column("psi", sa.Float(), nullable=True),
            sa.Column("reference_mean", sa.Float(), nullable=True),
            sa.Column("current_mean", sa.Float(), nullable=True),
            sa.Column(
                "baseline_source",
                sa.String(length=32),
                nullable=False,
                server_default="benchmark_csv",
            ),
            sa.Column("message", sa.Text(), nullable=True),
        )
        op.create_index(
            "ix_drift_feature_metrics_drift_run_id", "drift_feature_metrics", ["drift_run_id"]
        )
        op.create_index("ix_drift_feature_metrics_feature", "drift_feature_metrics", ["feature"])
        op.create_index("ix_drift_feature_metrics_asset_type", "drift_feature_metrics", ["asset_type"])
        op.create_index("ix_drift_feature_metrics_status", "drift_feature_metrics", ["status"])


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if inspector.has_table("drift_feature_metrics"):
        op.drop_table("drift_feature_metrics")
    if inspector.has_table("drift_runs"):
        op.drop_table("drift_runs")
    if inspector.has_table("telemetry_readings"):
        cols = {c["name"] for c in inspector.get_columns("telemetry_readings")}
        if "weather_condition" in cols:
            op.drop_column("telemetry_readings", "weather_condition")
