"""Initial GridGuard baseline schema (all core, telemetry, media, import & device tables)

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-24
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0001_initial_schema"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """
    Idempotently creates all ORM-managed tables on fresh databases while
    preserving existing data on already-deployed VPS PostgreSQL instances.
    """
    from backend.src.database import Base
    import backend.src.models  # noqa: F401

    bind = op.get_bind()
    Base.metadata.create_all(bind=bind, checkfirst=True)


def downgrade() -> None:
    """Drops ORM-managed tables in reverse foreign-key dependency order."""
    from backend.src.database import Base
    import backend.src.models  # noqa: F401

    bind = op.get_bind()
    Base.metadata.drop_all(bind=bind, checkfirst=True)
