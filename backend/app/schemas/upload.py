"""Upload request/response schemas.

These are the only representation of an upload that ever crosses the API
boundary — the `Upload` ORM model (`app.models.upload.Upload`) never leaks
into a response directly.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.upload import UploadStatus
from app.models.workflow import WorkflowStatus
from app.schemas.job import ProcessingJobRead
from app.schemas.workflow_step import (
    BulkApproveRequest,
    BulkApproveResponse,
    BulkApproveStepSummary,
    StepApproveRequest,
    WorkflowStepResponse,
)

__all__ = [
    "BulkApproveRequest",
    "BulkApproveResponse",
    "BulkApproveStepSummary",
    "FrameMetadataResponse",
    "ProcessingJobRead",
    "RegenerateDocumentationRequest",
    "RegenerateDocumentationResponse",
    "ResultsResponse",
    "StepApproveRequest",
    "TranscriptSegmentResponse",
    "UploadCreateResponse",
    "UploadListResponse",
    "UploadRead",
    "WorkflowStepResponse",
]


class TranscriptSegmentResponse(BaseModel):
    """Single Whisper transcript segment with start/end timestamps."""

    text: str
    start: float
    end: float
    confidence: float = 1.0


class FrameMetadataResponse(BaseModel):
    """Persisted evidence keyframe metadata exposed via a safe API URL (no disk paths)."""

    frame_index: int
    timestamp_seconds: float
    url: str
    sha256_hash: str = ""
    phash: str = ""
    width: int | None = None
    height: int | None = None


class UploadCreateResponse(BaseModel):
    """Response returned by `POST /api/v1/uploads`.

    Intentionally minimal — this endpoint only accepts and stores the file.
    Callers that need the full metadata record (checksum, size, etc.) fetch it
    via `GET /api/v1/uploads/{upload_id}`.
    """

    upload_id: uuid.UUID
    status: UploadStatus = Field(examples=[UploadStatus.UPLOADED])


class UploadRead(BaseModel):
    """Full upload metadata record, returned by `GET /api/v1/uploads/{upload_id}`."""

    model_config = ConfigDict(from_attributes=True)

    upload_id: uuid.UUID = Field(validation_alias="id")
    original_filename: str
    stored_filename: str
    mime_type: str
    file_size: int
    checksum: str
    status: UploadStatus
    created_at: datetime

    # --- Technical metadata (populated by ffprobe during upload) ---
    # All optional: `None` until metadata extraction succeeds, and remains
    # `None` forever for uploads where it failed (see
    # `UploadService.create_upload`'s `except (FFprobeError, FFmpegError)`
    # handling, which logs and continues rather than failing the upload).
    duration: float | None = None
    width: int | None = None
    height: int | None = None
    fps: float | None = None
    codec: str | None = None
    bitrate: int | None = None
    container_format: str | None = None

    # Raw server-side filesystem path — NOT a loadable URL on its own.
    # Served over HTTP via `GET /api/v1/uploads/{upload_id}/thumbnail`
    # (see the endpoint of the same name); frontend clients should build
    # that URL rather than trying to use this path directly.
    thumbnail_path: str | None = None

    # --- Pipeline outputs (populated by the background processing pipeline) ---
    transcript: str | None = None
    transcription_segments_json: str | None = None
    documentation_markdown: str | None = None
    sop_markdown: str | None = None
    faq_markdown: str | None = None
    summary_markdown: str | None = None
    processing_error: str | None = None
    workflow_id: str | None = None
    user_id: str | None = Field(default=None, exclude=True)


class UploadListResponse(BaseModel):
    """Response returned by `GET /api/v1/uploads` (paginated)."""

    items: list[UploadRead]
    total: int
    limit: int
    offset: int


class ResultsResponse(BaseModel):
    """Response returned by `GET /api/v1/uploads/{upload_id}/results`.

    A thin, purpose-built projection of `UploadRead` for the Results page —
    only the fields a results view actually needs.
    """

    upload_id: uuid.UUID
    status: UploadStatus
    original_filename: str
    thumbnail_path: str | None
    transcript: str | None
    documentation: str | None
    sop: str | None
    faq: str | None
    summary: str | None
    error: str | None
    workflow_steps: list[WorkflowStepResponse] = Field(default_factory=list)
    transcription_segments: list[TranscriptSegmentResponse] = Field(default_factory=list)
    frames: list[FrameMetadataResponse] = Field(default_factory=list)
    workflow_id: str | None = None
    overall_review_status: WorkflowStatus | None = None
    evidence_coverage: float | None = None
    user_id: str | None = Field(default=None, exclude=True)


class RegenerateDocumentationRequest(BaseModel):
    """Request body for regenerating narrative docs from canonical workflow steps."""

    confirm_overwrite: bool = Field(
        default=False,
        description=(
            "Must be true when existing documentation, SOP, FAQ, or summary content "
            "would be replaced."
        ),
    )


class RegenerateDocumentationResponse(BaseModel):
    """Response returned after regenerating documentation from canonical steps."""

    upload_id: uuid.UUID
    workflow_id: str
    documentation: str
    sop: str
    faq: str
    summary: str
    regenerated_at: datetime
    steps_used: int
    approved_steps_count: int
    uncertain_steps_count: int
