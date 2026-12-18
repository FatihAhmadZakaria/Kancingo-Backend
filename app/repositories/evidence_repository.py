"""Repository for evidence photo metadata."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.evidence import EvidencePhoto


class EvidenceRepository:
    """Data access layer for evidence_photos."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def add(self, evidence: EvidencePhoto) -> EvidencePhoto:
        self._session.add(evidence)
        return evidence

    async def get_by_request_id(self, request_id: uuid.UUID) -> EvidencePhoto | None:
        stmt = select(EvidencePhoto).where(EvidencePhoto.request_id == request_id)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_expired(self, *, cutoff: datetime, limit: int = 200) -> list[EvidencePhoto]:
        stmt = (
            select(EvidencePhoto)
            .where(EvidencePhoto.created_at < cutoff)
            .order_by(EvidencePhoto.created_at.asc())
            .limit(limit)
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def delete(self, evidence: EvidencePhoto) -> None:
        await self._session.delete(evidence)

