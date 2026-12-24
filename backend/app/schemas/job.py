"""Schemas for durable processing job status endpoints."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.models.job import ProcessingJobStatus


class ProcessingJobRead(BaseModel):
    """Public representation of a background processing job."""

    model_config = ConfigDict(from_attributes=True)

    job_id: str
    upload_id: uuid.UUID
    status: ProcessingJobStatus
    current_stage: str
    progress_percent: int
    attempt_count: int
    max_attempts: int
    last_error: str | None = None
    worker_id: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
