"""Exception request ORM model and lifecycle status enum."""

from __future__ import annotations

import enum
import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy import CheckConstraint, Enum, ForeignKey, Index, Integer, JSON, Text, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin

if TYPE_CHECKING:
    from app.models.ai_usage import AIUsageLog
    from app.models.evidence import EvidencePhoto
    from app.models.user import User


class ExceptionStatus(str, enum.Enum):
    """Allowed lifecycle states for an exception request."""

    PENDING = "pending"
    PROCESSING = "processing"
    APPROVED = "approved"
    REJECTED = "rejected"
    FAILED = "failed"


class ExceptionRequest(TimestampMixin, Base):
    """Stores a user's temporary app-exception request and backend-validated AI decision."""

    __tablename__ = "exception_requests"
    __table_args__ = (
        CheckConstraint("requested_minutes > 0", name="requested_minutes_positive"),
        Index("ix_exception_requests_user_created", "user_id", "created_at"),
        Index("ix_exception_requests_user_status_created", "user_id", "status", "created_at"),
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
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    requested_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[ExceptionStatus] = mapped_column(
        Enum(
            ExceptionStatus,
            name="exception_status",
            values_callable=lambda obj: [item.value for item in obj],
        ),
        default=ExceptionStatus.PENDING,
        index=True,
        nullable=False,
    )
    ai_decision: Mapped[dict[str, Any] | None] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=True,
    )

    user: Mapped[User] = relationship(back_populates="exception_requests")
    evidence: Mapped[EvidencePhoto | None] = relationship(
        back_populates="exception_request",
        uselist=False,
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    ai_usage_logs: Mapped[list[AIUsageLog]] = relationship(
        back_populates="exception_request",
        passive_deletes=True,
    )

