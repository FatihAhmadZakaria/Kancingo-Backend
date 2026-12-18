"""CLI utility for purging expired evidence photos according to EVIDENCE_RETENTION_DAYS.

Intended to be invoked periodically via host cron or a scheduled Docker exec job:
    python -m scripts.cleanup_expired_evidence
"""

from __future__ import annotations

import asyncio

from app.core.config import get_settings
from app.core.logging import configure_logging, get_logger
from app.database.session import dispose_db, get_session_factory, init_db
from app.services.storage_service import StorageService

logger = get_logger(__name__)


async def run_cleanup() -> int:
    settings = get_settings()
    configure_logging(settings.log_level)
    init_db(settings)
    storage = StorageService(settings)
    session_factory = get_session_factory()

    total_removed = 0
    try:
        while True:
            async with session_factory() as session:
                removed = await storage.purge_expired_evidence(session)
                total_removed += removed
                if removed == 0:
                    break
        logger.info("Evidence retention cleanup finished", extra={"total_removed": total_removed})
        return total_removed
    finally:
        await dispose_db()


if __name__ == "__main__":
    asyncio.run(run_cleanup())

