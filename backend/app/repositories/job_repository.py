"""Repository for durable `processing_jobs` persistence and atomic locking."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.job import (
    ACTIVE_JOB_STATUSES,
    ProcessingJob,
    ProcessingJobStatus,
)


class ProcessingJobRepository:
    """Data-access and atomic state-transition helpers for processing jobs."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(self, job_id: str) -> ProcessingJob | None:
        result = await self.session.execute(
            select(ProcessingJob).where(ProcessingJob.job_id == job_id)
        )
        return result.scalar_one_or_none()

    async def get_active_for_upload(self, upload_id: uuid.UUID) -> ProcessingJob | None:
        result = await self.session.execute(
            select(ProcessingJob)
            .where(
                ProcessingJob.upload_id == upload_id,
                ProcessingJob.status.in_(ACTIVE_JOB_STATUSES),
            )
            .order_by(ProcessingJob.created_at.desc(), ProcessingJob.job_id.desc())
        )
        return result.scalars().first()

    async def get_latest_for_upload(self, upload_id: uuid.UUID) -> ProcessingJob | None:
        result = await self.session.execute(
            select(ProcessingJob)
            .where(ProcessingJob.upload_id == upload_id)
            .order_by(ProcessingJob.created_at.desc(), ProcessingJob.job_id.desc())
        )
        return result.scalars().first()

    async def count_attempts_for_upload(self, upload_id: uuid.UUID) -> int:
        result = await self.session.execute(
            select(func.coalesce(func.sum(ProcessingJob.attempt_count), 0)).where(
                ProcessingJob.upload_id == upload_id
            )
        )
        return int(result.scalar() or 0)

    async def enqueue_for_upload(
        self,
        *,
        upload_id: uuid.UUID,
        user_id: str,
        max_attempts: int = 3,
        commit: bool = True,
    ) -> tuple[ProcessingJob, bool]:
        """Enqueue a new job unless an active job already exists for `upload_id`.

        Returns `(job, created)` where `created` is False if an active job already
        existed (idempotent duplicate-job guard backed by a DB partial unique index).
        """
        existing = await self.get_active_for_upload(upload_id)
        if existing is not None:
            return existing, False

        job = ProcessingJob(
            job_id=str(uuid.uuid4()),
            upload_id=upload_id,
            user_id=user_id,
            status=ProcessingJobStatus.QUEUED,
            current_stage="queued",
            progress_percent=0,
            attempt_count=0,
            max_attempts=max_attempts,
        )
        try:
            async with self.session.begin_nested():
                self.session.add(job)
                await self.session.flush()
            if commit:
                await self.session.commit()
                await self.session.refresh(job)
            return job, True
        except IntegrityError:
            # Another concurrent request won the active-job unique index race.
            if commit:
                await self.session.rollback()
            existing = await self.get_active_for_upload(upload_id)
            if existing is not None:
                return existing, False
            raise

    async def claim_job(self, job_id: str, *, worker_id: str) -> bool:
        """Atomically claim a queued job if attempts remain."""
        now = datetime.now(UTC)
        result = await self.session.execute(
            update(ProcessingJob)
            .where(
                ProcessingJob.job_id == job_id,
                ProcessingJob.status == ProcessingJobStatus.QUEUED,
                ProcessingJob.attempt_count < ProcessingJob.max_attempts,
            )
            .values(
                status=ProcessingJobStatus.CLAIMED,
                current_stage="claiming",
                progress_percent=5,
                worker_id=worker_id,
                locked_at=now,
                started_at=func.coalesce(ProcessingJob.started_at, now),
                attempt_count=ProcessingJob.attempt_count + 1,
                updated_at=now,
            )
        )
        await self.session.commit()
        return int(result.rowcount or 0) == 1

    async def claim_next_queued(self, *, worker_id: str) -> ProcessingJob | None:
        """Atomically claim the oldest queued job available."""
        for _ in range(5):
            result = await self.session.execute(
                select(ProcessingJob.job_id)
                .where(
                    ProcessingJob.status == ProcessingJobStatus.QUEUED,
                    ProcessingJob.attempt_count < ProcessingJob.max_attempts,
                )
                .order_by(ProcessingJob.created_at.asc(), ProcessingJob.job_id.asc())
                .limit(1)
            )
            candidate_id = result.scalar_one_or_none()
            if candidate_id is None:
                return None
            if await self.claim_job(candidate_id, worker_id=worker_id):
                return await self.get_by_id(candidate_id)
        return None

    async def update_stage(
        self,
        job_id: str,
        *,
        stage: str,
        progress_percent: int,
        status: ProcessingJobStatus = ProcessingJobStatus.PROCESSING,
    ) -> None:
        """Update current processing stage and clamped progress percentage."""
        now = datetime.now(UTC)
        clamped = max(0, min(100, int(progress_percent)))
        await self.session.execute(
            update(ProcessingJob)
            .where(ProcessingJob.job_id == job_id)
            .values(
                status=status,
                current_stage=stage,
                progress_percent=clamped,
                locked_at=now,
                updated_at=now,
            )
        )
        await self.session.commit()

    async def mark_completed(self, job_id: str) -> None:
        """Mark a job as completed at 100% progress and release its lock."""
        now = datetime.now(UTC)
        await self.session.execute(
            update(ProcessingJob)
            .where(ProcessingJob.job_id == job_id)
            .values(
                status=ProcessingJobStatus.COMPLETED,
                current_stage="completed",
                progress_percent=100,
                last_error=None,
                locked_at=None,
                completed_at=now,
                updated_at=now,
            )
        )
        await self.session.commit()

    async def mark_failed(
        self,
        job_id: str,
        *,
        error: str,
        requeue_if_retryable: bool = False,
    ) -> ProcessingJobStatus:
        """Record a failure, optionally re-queuing if attempts remain."""
        now = datetime.now(UTC)
        job = await self.get_by_id(job_id)
        if job is None:
            return ProcessingJobStatus.FAILED

        truncated_error = error[:2000]
        if requeue_if_retryable and job.attempt_count < job.max_attempts:
            next_status = ProcessingJobStatus.QUEUED
            await self.session.execute(
                update(ProcessingJob)
                .where(ProcessingJob.job_id == job_id)
                .values(
                    status=next_status,
                    current_stage="queued",
                    last_error=truncated_error,
                    worker_id=None,
                    locked_at=None,
                    updated_at=now,
                )
            )
        else:
            next_status = ProcessingJobStatus.FAILED
            await self.session.execute(
                update(ProcessingJob)
                .where(ProcessingJob.job_id == job_id)
                .values(
                    status=next_status,
                    last_error=truncated_error,
                    locked_at=None,
                    completed_at=now,
                    updated_at=now,
                )
            )
        await self.session.commit()
        return next_status

    async def recover_stale_jobs(
        self,
        *,
        stale_after_seconds: int = 0,
        requeue: bool = False,
    ) -> int:
        """Recover jobs left active after a crash or unclean shutdown."""
        now = datetime.now(UTC)
        statuses = (
            (ProcessingJobStatus.CLAIMED, ProcessingJobStatus.PROCESSING)
            if requeue
            else ACTIVE_JOB_STATUSES
        )
        conditions = [ProcessingJob.status.in_(statuses)]
        if stale_after_seconds > 0:
            cutoff = now - timedelta(seconds=stale_after_seconds)
            conditions.append(
                (ProcessingJob.locked_at.is_(None)) | (ProcessingJob.locked_at < cutoff)
            )

        error_msg = "Processing was interrupted when the server restarted. Please retry processing."
        if requeue:
            result = await self.session.execute(
                update(ProcessingJob)
                .where(*conditions, ProcessingJob.attempt_count < ProcessingJob.max_attempts)
                .values(
                    status=ProcessingJobStatus.QUEUED,
                    current_stage="queued",
                    last_error=error_msg,
                    worker_id=None,
                    locked_at=None,
                    updated_at=now,
                )
            )
            requeued = int(result.rowcount or 0)
            exhausted = await self.session.execute(
                update(ProcessingJob)
                .where(*conditions, ProcessingJob.attempt_count >= ProcessingJob.max_attempts)
                .values(
                    status=ProcessingJobStatus.FAILED,
                    last_error=error_msg,
                    locked_at=None,
                    completed_at=now,
                    updated_at=now,
                )
            )
            await self.session.flush()
            return requeued + int(exhausted.rowcount or 0)

        result = await self.session.execute(
            update(ProcessingJob)
            .where(*conditions)
            .values(
                status=ProcessingJobStatus.FAILED,
                last_error=error_msg,
                locked_at=None,
                completed_at=now,
                updated_at=now,
            )
        )
        await self.session.flush()
        return int(result.rowcount or 0)
