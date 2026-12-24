from __future__ import annotations

import os
import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import engine_from_config, pool

# Ensure project root is importable
ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.src.database import Base  # noqa: E402
import backend.src.models  # noqa: E402, F401  # Register all ORM models on Base.metadata

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata

POSTGIS_SYSTEM_TABLES = frozenset(
    {"spatial_ref_sys", "geography_columns", "geometry_columns", "raster_columns", "raster_overviews"}
)


def _get_database_url() -> str:
    url = os.getenv("DATABASE_URL", "sqlite:///./gridguard_dev.db")
    if url.startswith("postgres://"):
        url = url.replace("postgres://", "postgresql://", 1)
    return url


def include_object(object_, name, type_, reflected, compare_to):
    if type_ == "table" and name in POSTGIS_SYSTEM_TABLES:
        return False
    return True


def run_migrations_offline() -> None:
    url = _get_database_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        include_object=include_object,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    configuration = config.get_section(config.config_ini_section, {})
    url = _get_database_url()
    configuration["sqlalchemy.url"] = url

    if "sqlite" in url:
        import geoalchemy2.admin.dialects.sqlite as sqlite_admin

        sqlite_admin.after_create = lambda *args, **kwargs: None
        sqlite_admin.before_drop = lambda *args, **kwargs: None
        sqlite_admin.after_drop = lambda *args, **kwargs: None

    connectable = engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            include_object=include_object,
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
