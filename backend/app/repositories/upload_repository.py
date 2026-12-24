"""Upload repository — persistence access for the `uploads` table."""

from __future__ import annotations

import uuid

from sqlalchemy import delete, func, select, update

from app.models.upload import Upload, UploadStatus
from app.models.workflow import Workflow, WorkflowStep
from app.repositories.base import BaseRepository


class UploadRepository(BaseRepository[Upload]):
    model = Upload

    async def list_all(self, *, limit: int = 100, offset: int = 0) -> list[Upload]:
        """Newest-first — matches Dashboard expectations. Ties on `created_at`
        (e.g. two uploads within the same second — SQLite's `now()` only has
        second-level resolution) are broken by `id` for a deterministic,
        stable order across pages. Postgres in production has microsecond
        resolution, so ties there are rarer, but the tiebreaker is harmless
        and keeps pagination stable either way."""
        result = await self.session.execute(
            select(Upload)
            .order_by(Upload.created_at.desc(), Upload.id.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(result.scalars().all())

    async def list_by_user(
        self, *, user_id: str, limit: int = 100, offset: int = 0
    ) -> list[Upload]:
        """List uploads for a specific user, newest first."""
        result = await self.session.execute(
            select(Upload)
            .where(Upload.user_id == user_id)
            .order_by(Upload.created_at.desc(), Upload.id.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(result.scalars().all())

    async def count_by_user(self, *, user_id: str) -> int:
        """Count uploads for a specific user."""
        result = await self.session.execute(
            select(func.count()).select_from(Upload).where(Upload.user_id == user_id)
        )
        return result.scalar() or 0

    async def claim_for_processing(self, upload_id: uuid.UUID) -> bool:
        """Atomically transition an upload to PROCESSING if not already PROCESSING.

        Prevents duplicate concurrent background workers from processing the same
        upload simultaneously. Returns True if this caller acquired the lock.
        """
        result = await self.session.execute(
            update(Upload)
            .where(
                Upload.id == upload_id,
                Upload.status.in_([UploadStatus.UPLOADED, UploadStatus.QUEUED]),
            )
            .values(status=UploadStatus.PROCESSING)
        )
        await self.session.commit()
        return (result.rowcount or 0) == 1

    async def recover_stale_processing_uploads(self) -> int:
        """Mark uploads left in PROCESSING/QUEUED from a prior process as FAILED."""
        result = await self.session.execute(
            update(Upload)
            .where(Upload.status.in_([UploadStatus.PROCESSING, UploadStatus.QUEUED]))
            .values(
                status=UploadStatus.FAILED,
                processing_error=(
                    "Processing was interrupted when the server restarted. Please retry processing."
                ),
            )
        )
        await self.session.flush()
        return int(result.rowcount or 0)

    async def reset_for_retry(self, upload_id: uuid.UUID, *, user_id: str | None = None) -> bool:
        """Atomically reset a FAILED upload back to UPLOADED, preventing retry races.

        Also cleans up any superseded orphaned workflow owned by the same user
        that is no longer referenced by any other upload.
        """
        existing_query = select(Upload.workflow_id, Upload.user_id).where(
            Upload.id == upload_id, Upload.status == UploadStatus.FAILED
        )
        if user_id is not None:
            existing_query = existing_query.where(Upload.user_id == user_id)
        existing_row = (await self.session.execute(existing_query)).first()
        old_workflow_id = existing_row[0] if existing_row else None
        owner_id = existing_row[1] if existing_row else None

        conditions = [Upload.id == upload_id, Upload.status == UploadStatus.FAILED]
        if user_id is not None:
            conditions.append(Upload.user_id == user_id)

        result = await self.session.execute(
            update(Upload)
            .where(*conditions)
            .values(
                status=UploadStatus.UPLOADED,
                processing_error=None,
                transcript=None,
                transcription_segments_json=None,
                documentation_markdown=None,
                sop_markdown=None,
                faq_markdown=None,
                summary_markdown=None,
                workflow_id=None,
            )
        )
        reset_ok = (result.rowcount or 0) == 1

        if reset_ok and old_workflow_id:
            refs = await self.session.execute(
                select(func.count())
                .select_from(Upload)
                .where(Upload.workflow_id == old_workflow_id)
            )
            if int(refs.scalar() or 0) == 0:
                await self.session.execute(
                    delete(WorkflowStep).where(WorkflowStep.workflow_id == old_workflow_id)
                )
                delete_wf = delete(Workflow).where(Workflow.workflow_id == old_workflow_id)
                if owner_id is not None:
                    delete_wf = delete_wf.where(Workflow.user_id == owner_id)
                await self.session.execute(delete_wf)

        await self.session.commit()
        return reset_ok
