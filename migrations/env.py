"""Alembic async migration environment with cloud PostgreSQL URL normalization."""

from __future__ import annotations

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import get_settings
from app.db.base import Base
from app.db.session import normalize_async_database_url
import app.models  # noqa: F401 - register all ORM models on Base.metadata

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _get_database_url_and_args() -> tuple[str, dict]:
    settings = get_settings()
    return normalize_async_database_url(
        settings.database_url,
        disable_prepared_statements=settings.db_disable_prepared_statements,
    )


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode."""
    url, _ = _get_database_url_and_args()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """Run migrations in 'online' async mode."""
    url, connect_args = _get_database_url_and_args()
    kwargs: dict = {"poolclass": pool.NullPool}
    if connect_args:
        kwargs["connect_args"] = connect_args

    connectable = create_async_engine(url, **kwargs)

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
