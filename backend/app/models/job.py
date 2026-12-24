"""Durable processing job ORM model.

Tracks background video-processing execution in the database so job state,
stage progress, retry counts, worker ownership, and failure recovery survive
process restarts and prevent duplicate concurrent execution.
"""

from __future__ import annotations

import enum
import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, Relationship, mapped_column

from app.database.base import Base, TimestampMixin

if TYPE_CHECKING:
    from app.models.upload import Upload
    from app.models.user import User


class ProcessingJobStatus(str, enum.Enum):
    """Lifecycle states for a durable video-processing job."""

    QUEUED = "queued"
    CLAIMED = "claimed"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


ACTIVE_JOB_STATUSES: tuple[ProcessingJobStatus, ...] = (
    ProcessingJobStatus.QUEUED,
    ProcessingJobStatus.CLAIMED,
    ProcessingJobStatus.PROCESSING,
)


class ProcessingJob(TimestampMixin, Base):
    """Persistent record of one video-processing execution attempt series."""

    __tablename__ = "processing_jobs"

    job_id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    upload_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("uploads.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    status: Mapped[ProcessingJobStatus] = mapped_column(
        Enum(ProcessingJobStatus, name="processing_job_status", native_enum=False),
        default=ProcessingJobStatus.QUEUED,
        nullable=False,
        index=True,
    )
    current_stage: Mapped[str] = mapped_column(
        String(64),
        default="queued",
        nullable=False,
    )
    progress_percent: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
    )
    attempt_count: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
    )
    max_attempts: Mapped[int] = mapped_column(
        Integer,
        default=3,
        nullable=False,
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    worker_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    upload: Mapped[Upload] = Relationship(lazy="select")
    user: Mapped[User] = Relationship(lazy="select")

    __table_args__ = (
        Index("ix_processing_jobs_status_created", "status", "created_at"),
        Index("ix_processing_jobs_upload_created", "upload_id", "created_at"),
        # Enforce at most one active job per upload across both SQLite and PostgreSQL.
        Index(
            "uq_processing_jobs_active_upload",
            "upload_id",
            unique=True,
            sqlite_where=text("status IN ('queued', 'claimed', 'processing')"),
            postgresql_where=text("status IN ('queued', 'claimed', 'processing')"),
        ),
    )

    def __repr__(self) -> str:  # pragma: no cover - debug helper
        return (
            f"<ProcessingJob job_id={self.job_id} upload_id={self.upload_id} "
            f"status={self.status} stage={self.current_stage} progress={self.progress_percent}>"
        )
