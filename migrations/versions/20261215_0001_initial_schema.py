"""Initial Kancingo database schema.

Revision ID: 20261215_0001
Revises:
Create Date: 2026-12-15 00:00:00+00:00
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "20261215_0001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    exception_status_enum = sa.Enum(
        "pending",
        "processing",
        "approved",
        "rejected",
        "failed",
        name="exception_status",
    )

    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("firebase_uid", sa.String(length=128), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("firebase_uid", name=op.f("uq_users_firebase_uid")),
    )
    op.create_index(op.f("ix_users_firebase_uid"), "users", ["firebase_uid"], unique=True)

    op.create_table(
        "exception_requests",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("user_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("requested_minutes", sa.Integer(), nullable=False),
        sa.Column("status", exception_status_enum, nullable=False, server_default="pending"),
        sa.Column(
            "ai_decision",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "requested_minutes > 0",
            name=op.f("ck_exception_requests_requested_minutes_positive"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_exception_requests_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_exception_requests")),
    )
    op.create_index(op.f("ix_exception_requests_status"), "exception_requests", ["status"], unique=False)
    op.create_index(op.f("ix_exception_requests_user_id"), "exception_requests", ["user_id"], unique=False)
    op.create_index(
        "ix_exception_requests_user_created",
        "exception_requests",
        ["user_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_exception_requests_user_status_created",
        "exception_requests",
        ["user_id", "status", "created_at"],
        unique=False,
    )

    op.create_table(
        "evidence_photos",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("request_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("storage_filename", sa.String(length=255), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("mime_type", sa.String(length=50), nullable=False),
        sa.Column("file_size", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "file_size > 0",
            name=op.f("ck_evidence_photos_file_size_positive"),
        ),
        sa.ForeignKeyConstraint(
            ["request_id"],
            ["exception_requests.id"],
            name=op.f("fk_evidence_photos_request_id_exception_requests"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_evidence_photos")),
        sa.UniqueConstraint("request_id", name=op.f("uq_evidence_photos_request_id")),
        sa.UniqueConstraint("storage_filename", name=op.f("uq_evidence_photos_storage_filename")),
    )
    op.create_index(op.f("ix_evidence_photos_created_at"), "evidence_photos", ["created_at"], unique=False)
    op.create_index(op.f("ix_evidence_photos_request_id"), "evidence_photos", ["request_id"], unique=True)

    op.create_table(
        "ai_usage_logs",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("user_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("request_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("provider", sa.String(length=50), nullable=False),
        sa.Column("model", sa.String(length=100), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("estimated_cost", sa.Numeric(precision=12, scale=8), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["request_id"],
            ["exception_requests.id"],
            name=op.f("fk_ai_usage_logs_request_id_exception_requests"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_ai_usage_logs_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ai_usage_logs")),
    )
    op.create_index(op.f("ix_ai_usage_logs_created_at"), "ai_usage_logs", ["created_at"], unique=False)
    op.create_index(op.f("ix_ai_usage_logs_request_id"), "ai_usage_logs", ["request_id"], unique=False)
    op.create_index(op.f("ix_ai_usage_logs_user_id"), "ai_usage_logs", ["user_id"], unique=False)
    op.create_index(
        "ix_ai_usage_logs_user_created",
        "ai_usage_logs",
        ["user_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_ai_usage_logs_user_created", table_name="ai_usage_logs")
    op.drop_index(op.f("ix_ai_usage_logs_user_id"), table_name="ai_usage_logs")
    op.drop_index(op.f("ix_ai_usage_logs_request_id"), table_name="ai_usage_logs")
    op.drop_index(op.f("ix_ai_usage_logs_created_at"), table_name="ai_usage_logs")
    op.drop_table("ai_usage_logs")

    op.drop_index(op.f("ix_evidence_photos_request_id"), table_name="evidence_photos")
    op.drop_index(op.f("ix_evidence_photos_created_at"), table_name="evidence_photos")
    op.drop_table("evidence_photos")

    op.drop_index("ix_exception_requests_user_status_created", table_name="exception_requests")
    op.drop_index("ix_exception_requests_user_created", table_name="exception_requests")
    op.drop_index(op.f("ix_exception_requests_user_id"), table_name="exception_requests")
    op.drop_index(op.f("ix_exception_requests_status"), table_name="exception_requests")
    op.drop_table("exception_requests")

    op.drop_index(op.f("ix_users_firebase_uid"), table_name="users")
    op.drop_table("users")

    sa.Enum(name="exception_status").drop(op.get_bind(), checkfirst=True)

