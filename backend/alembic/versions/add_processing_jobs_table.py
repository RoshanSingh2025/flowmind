"""add_processing_jobs_table

Revision ID: add_processing_jobs
Revises: add_auth_ts_defaults
Create Date: 2026-12-23 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

# revision identifiers, used by Alembic.
revision: str = "add_processing_jobs"
down_revision: str | None = "add_auth_ts_defaults"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "processing_jobs",
        sa.Column("job_id", sa.String(length=36), primary_key=True, nullable=False),
        sa.Column("upload_id", UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "queued",
                "claimed",
                "processing",
                "completed",
                "failed",
                "cancelled",
                name="processing_job_status",
                native_enum=False,
            ),
            nullable=False,
            server_default="queued",
        ),
        sa.Column("current_stage", sa.String(length=64), nullable=False, server_default="queued"),
        sa.Column("progress_percent", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("worker_id", sa.String(length=128), nullable=True),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["upload_id"], ["uploads.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_processing_jobs_upload_id", "processing_jobs", ["upload_id"])
    op.create_index("ix_processing_jobs_user_id", "processing_jobs", ["user_id"])
    op.create_index("ix_processing_jobs_status", "processing_jobs", ["status"])
    op.create_index(
        "ix_processing_jobs_status_created",
        "processing_jobs",
        ["status", "created_at"],
    )
    op.create_index(
        "ix_processing_jobs_upload_created",
        "processing_jobs",
        ["upload_id", "created_at"],
    )
    op.create_index(
        "uq_processing_jobs_active_upload",
        "processing_jobs",
        ["upload_id"],
        unique=True,
        sqlite_where=sa.text("status IN ('queued', 'claimed', 'processing')"),
        postgresql_where=sa.text("status IN ('queued', 'claimed', 'processing')"),
    )


def downgrade() -> None:
    op.drop_index("uq_processing_jobs_active_upload", table_name="processing_jobs")
    op.drop_index("ix_processing_jobs_upload_created", table_name="processing_jobs")
    op.drop_index("ix_processing_jobs_status_created", table_name="processing_jobs")
    op.drop_index("ix_processing_jobs_status", table_name="processing_jobs")
    op.drop_index("ix_processing_jobs_user_id", table_name="processing_jobs")
    op.drop_index("ix_processing_jobs_upload_id", table_name="processing_jobs")
    op.drop_table("processing_jobs")
