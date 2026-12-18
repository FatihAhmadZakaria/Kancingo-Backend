"""User domain service."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User
from app.repositories.user_repository import UserRepository


class UserService:
    """Coordinates backend reference user lookups."""

    def __init__(self, session: AsyncSession) -> None:
        self._repo = UserRepository(session)

    async def get_or_create_by_firebase_uid(self, firebase_uid: str) -> User:
        return await self._repo.get_or_create_by_firebase_uid(firebase_uid)

