"""Add Sprint 8 cybersecurity dashboard fields to classified_vulnerability_findings.

Revision ID: 0002_sprint8_security
Revises: 0001_initial_schema
Create Date: 2027-01-01
"""
from alembic import op
import sqlalchemy as sa


revision = "0002_sprint8_security"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("classified_vulnerability_findings"):
        existing_cols = {
            c["name"] for c in inspector.get_columns("classified_vulnerability_findings")
        }
        if "confidence_score" not in existing_cols:
            op.add_column(
                "classified_vulnerability_findings",
                sa.Column("confidence_score", sa.Float(), nullable=True),
            )
        if "retest_history" not in existing_cols:
            op.add_column(
                "classified_vulnerability_findings",
                sa.Column("retest_history", sa.JSON(), nullable=True),
            )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("classified_vulnerability_findings"):
        existing_cols = {
            c["name"] for c in inspector.get_columns("classified_vulnerability_findings")
        }
        if "retest_history" in existing_cols:
            op.drop_column("classified_vulnerability_findings", "retest_history")
        if "confidence_score" in existing_cols:
            op.drop_column("classified_vulnerability_findings", "confidence_score")
