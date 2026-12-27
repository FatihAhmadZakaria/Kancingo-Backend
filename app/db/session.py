"""Serverless-compatible Async SQLAlchemy engine and session management.

Automatically handles:
- Cloud PostgreSQL URL normalization (`postgres://` / `postgresql://` -> `postgresql+asyncpg://`)
- TLS `sslmode` extraction into asyncpg `connect_args`
- `NullPool` on serverless runtimes (Vercel) to avoid exhausting pooled cloud Postgres connections
- Prepared statement disabling when using PgBouncer / pooled cloud database endpoints
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from app.core.config import Settings, get_settings


def normalize_async_database_url(
    raw_url: str,
    *,
    disable_prepared_statements: bool = False,
) -> tuple[str, dict[str, Any]]:
    """Normalize PostgreSQL URLs for asyncpg and extract asyncpg-specific connect_args."""
    url = raw_url.strip()
    if url.startswith("sqlite"):
        return url, {}

    if url.startswith("postgres://"):
        url = "postgresql+asyncpg://" + url[len("postgres://") :]
    elif url.startswith("postgresql://"):
        url = "postgresql+asyncpg://" + url[len("postgresql://") :]

    parts = urlsplit(url)
    query_pairs = parse_qsl(parts.query, keep_blank_values=True)
    connect_args: dict[str, Any] = {}
    filtered_query: list[tuple[str, str]] = []
    uses_pooler = "-pooler" in (parts.hostname or "").lower()

    for key, value in query_pairs:
        lower_key = key.lower()
        if lower_key == "sslmode":
            lower_val = value.lower()
            if lower_val in {"require", "verify-ca", "verify-full", "prefer"}:
                connect_args["ssl"] = "require"
            elif lower_val == "disable":
                connect_args["ssl"] = False
            continue
        if lower_key in {"channel_binding", "supa"}:
            continue
        if lower_key == "pgbouncer":
            if value.lower() in {"true", "1", "yes"}:
                uses_pooler = True
            continue
        filtered_query.append((key, value))

    if disable_prepared_statements or uses_pooler:
        # Required by Neon / Supabase PgBouncer transaction pooling with asyncpg
        connect_args["statement_cache_size"] = 0

    clean_url = urlunsplit(
        (
            parts.scheme,
            parts.netloc,
            parts.path,
            urlencode(filtered_query),
            parts.fragment,
        )
    )
    return clean_url, connect_args


def create_engine_from_settings(settings: Settings) -> AsyncEngine:
    """Create an async SQLAlchemy engine safe for both local development and Vercel serverless."""
    normalized_url, connect_args = normalize_async_database_url(
        settings.database_url,
        disable_prepared_statements=settings.db_disable_prepared_statements,
    )
    kwargs: dict[str, Any] = {
        "echo": False,
        "pool_pre_ping": True,
    }
    if connect_args:
        kwargs["connect_args"] = connect_args

    is_sqlite = normalized_url.startswith("sqlite")
    if not is_sqlite:
        if settings.effective_use_null_pool:
            kwargs["poolclass"] = NullPool
        else:
            kwargs.update(
                {
                    "pool_size": settings.db_pool_size,
                    "max_overflow": settings.db_max_overflow,
                    "pool_timeout": settings.db_pool_timeout,
                }
            )
    return create_async_engine(normalized_url, **kwargs)


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Create async session maker with expire_on_commit disabled for clean service returns."""
    return async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        autoflush=False,
        expire_on_commit=False,
    )


_default_engine: AsyncEngine | None = None
_default_session_factory: async_sessionmaker[AsyncSession] | None = None


def init_db(settings: Settings | None = None) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    """Initialize global engine and session factory."""
    global _default_engine, _default_session_factory
    cfg = settings or get_settings()
    _default_engine = create_engine_from_settings(cfg)
    _default_session_factory = create_session_factory(_default_engine)
    return _default_engine, _default_session_factory


async def dispose_db() -> None:
    """Dispose global engine on application shutdown."""
    global _default_engine, _default_session_factory
    if _default_engine is not None:
        await _default_engine.dispose()
        _default_engine = None
        _default_session_factory = None


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """Return initialized session factory, initializing lazily if needed (important for serverless)."""
    global _default_session_factory
    if _default_session_factory is None:
        init_db()
    assert _default_session_factory is not None
    return _default_session_factory


async def get_db_session() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency yielding an AsyncSession and guaranteeing release after each request."""
    session_factory = get_session_factory()
    async with session_factory() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
