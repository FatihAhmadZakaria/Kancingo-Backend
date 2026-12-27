"""AI permission verification metadata model (zero persistent image storage)."""

from __future__ import annotations

import enum
import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Enum,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin

if TYPE_CHECKING:
    from app.models.ai_usage import AIUsageLog
    from app.models.user import User


class PermissionStatus(str, enum.Enum):
    """Allowed lifecycle states for an AI permission verification request."""

    PENDING = "pending"
    PROCESSING = "processing"
    APPROVED = "approved"
    REJECTED = "rejected"
    FAILED = "failed"


class PermissionRequest(TimestampMixin, Base):
    """Stores structured metadata and decisions for AI-assisted permission verification.

    Mapped to the existing `exception_requests` table to preserve existing database rows
    and migration history cleanly without destructive schema changes.
    Uploaded evidence images are processed strictly in memory and NEVER stored here or on disk.
    """

    __tablename__ = "exception_requests"
    __table_args__ = (
        CheckConstraint("requested_minutes > 0", name="requested_minutes_positive"),
        UniqueConstraint("user_id", "client_request_id", name="user_client_request_id"),
        Index("ix_exception_requests_user_created", "user_id", "created_at"),
        Index("ix_exception_requests_user_status_created", "user_id", "status", "created_at"),
        Index("ix_exception_requests_user_revision", "user_id", "sync_revision"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    client_request_id: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
    )
    package_name: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
    )
    app_name: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    requested_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[PermissionStatus] = mapped_column(
        Enum(
            PermissionStatus,
            name="exception_status",
            values_callable=lambda obj: [item.value for item in obj],
        ),
        default=PermissionStatus.PENDING,
        index=True,
        nullable=False,
    )
    ai_decision: Mapped[dict[str, Any] | None] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=True,
    )
    sync_revision: Mapped[int | None] = mapped_column(
        BigInteger,
        nullable=True,
    )

    user: Mapped[User] = relationship(back_populates="permission_requests")
    ai_usage_logs: Mapped[list[AIUsageLog]] = relationship(
        back_populates="permission_request",
        passive_deletes=True,
    )
