"""Repository for backend User reference records."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User


class UserRepository:
    """Handles persistence operations for the users table."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(self, user_id: uuid.UUID) -> User | None:
        stmt = select(User).where(User.id == user_id)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_firebase_uid(self, firebase_uid: str) -> User | None:
        stmt = select(User).where(User.firebase_uid == firebase_uid)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_or_create_by_firebase_uid(self, firebase_uid: str) -> User:
        """Fetch existing user or lazily register backend reference for a verified Firebase UID."""
        existing = await self.get_by_firebase_uid(firebase_uid)
        if existing is not None:
            return existing

        user = User(firebase_uid=firebase_uid)
        try:
            async with self._session.begin_nested():
                self._session.add(user)
                await self._session.flush()
            await self._session.commit()
            await self._session.refresh(user)
            return user
        except IntegrityError:
            # Handle race condition when two concurrent requests arrive for a brand-new user
            existing = await self.get_by_firebase_uid(firebase_uid)
            if existing is not None:
                return existing
            raise

