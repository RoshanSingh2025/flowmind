"""Upload ORM model.

Represents a video uploaded to FlowMind. This is the **first stage** of a
larger asynchronous pipeline:

    Upload -> Frame Extraction -> Audio Extraction -> OCR -> Transcription
           -> Workflow Graph -> Documentation -> RAG

Only upload metadata is persisted here — none of the later stages are
implemented yet. `status` exists specifically so those future stages have a
field to transition through (`uploaded` -> `queued` -> `processing` -> ...)
without requiring a schema change; `checksum` exists so later stages (and a
future dedup/idempotency check) can identify identical uploads without
re-reading the file from disk.
"""

from __future__ import annotations

import enum
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, Enum, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, Relationship, mapped_column

from app.database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.user import User


class UploadStatus(str, enum.Enum):
    """Lifecycle of an uploaded video through the FlowMind pipeline.

    Only `UPLOADED` is ever set by this service. The remaining members are
    reserved for future pipeline stages (frame/audio extraction, OCR,
    transcription, workflow graph, documentation, RAG) and are not
    transitioned to anywhere in this codebase yet.
    """

    UPLOADED = "uploaded"
    QUEUED = "queued"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


class Upload(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "uploads"

    # `id` (from UUIDPrimaryKeyMixin) is the upload's identity — referred to as
    # `upload_id` at the API boundary (see app.schemas.upload).
    original_filename: Mapped[str] = mapped_column(String(512), nullable=False)
    stored_filename: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    mime_type: Mapped[str] = mapped_column(String(128), nullable=False)
    file_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    checksum: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    status: Mapped[UploadStatus] = mapped_column(
        Enum(UploadStatus, name="upload_status", native_enum=False),
        default=UploadStatus.UPLOADED,
        nullable=False,
    )

    duration: Mapped[float | None] = mapped_column(Float, nullable=True)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fps: Mapped[float | None] = mapped_column(Float, nullable=True)
    codec: Mapped[str | None] = mapped_column(String(100), nullable=True)
    bitrate: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    container_format: Mapped[str | None] = mapped_column(String(100), nullable=True)
    thumbnail_path: Mapped[str | None] = mapped_column(String(512), nullable=True)

    # --- Pipeline outputs (populated by the background processing pipeline) ---
    transcript: Mapped[str | None] = mapped_column(Text, nullable=True)
    transcription_segments_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    documentation_markdown: Mapped[str | None] = mapped_column(Text, nullable=True)
    sop_markdown: Mapped[str | None] = mapped_column(Text, nullable=True)
    faq_markdown: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary_markdown: Mapped[str | None] = mapped_column(Text, nullable=True)
    processing_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Link to workflow (populated after pipeline completes)
    workflow_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)

    # --- Ownership ---
    user_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    user: Mapped[User] = Relationship(
        back_populates="uploads",
        lazy="select",
    )

    __table_args__ = (Index("ix_uploads_user_status", "user_id", "status"),)

    def __repr__(self) -> str:  # pragma: no cover - debug helper
        return (
            f"<Upload id={self.id} original_filename={self.original_filename!r} "
            f"status={self.status} user={self.user_id}>"
        )
