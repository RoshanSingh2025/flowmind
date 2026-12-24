"""Upload service — business logic for the Video Upload stage.

This is the **first stage** of the FlowMind pipeline:

    Upload -> Frame Extraction -> Audio Extraction -> OCR -> Transcription
           -> Workflow Graph -> Documentation -> RAG

Its single responsibility is: validate the incoming video, stream it to
`storage/uploads/`, compute its checksum, extract technical metadata,
generate a thumbnail, and record everything in the database.
"""

from __future__ import annotations

import json
import shutil
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

from app.core.config import Settings
from app.core.exceptions import (
    ConflictError,
    ExternalServiceError,
    NotFoundError,
    UnsupportedFileTypeError,
)
from app.core.logging import get_logger
from app.models.upload import Upload, UploadStatus
from app.models.workflow import (
    ActionType,
    EvidenceCompleteness,
    EvidenceType,
    ReviewStatus,
    WorkflowStep,
)
from app.repositories.upload_repository import UploadRepository
from app.repositories.workflow_repository import WorkflowRepository
from app.schemas.upload import (
    FrameMetadataResponse,
    RegenerateDocumentationResponse,
    ResultsResponse,
    TranscriptSegmentResponse,
    UploadCreateResponse,
    UploadListResponse,
    UploadRead,
    WorkflowStepResponse,
)
from app.services.document_generation_service import (
    DocumentGenerationError,
    GeminiDocumentGenerationService,
)
from app.utils.export import ExportableResults, ExportableStep
from app.utils.ffmpeg import (
    FFmpegError,
    FFprobeError,
    generate_thumbnail,
    probe_video,
    select_thumbnail_timestamp,
)
from app.utils.files import (
    build_storage_path,
    file_extension_allowed,
    mime_type_allowed,
    save_upload_stream,
)

logger = get_logger(__name__)


def step_to_response(step: WorkflowStep) -> WorkflowStepResponse:
    """Convert a `WorkflowStep` ORM object into a `WorkflowStepResponse` schema."""
    return WorkflowStepResponse(
        step_id=step.step_id,
        step_number=step.step_number,
        action_title=step.action_title,
        detailed_instructions=step.detailed_instructions,
        interface_location=step.interface_location,
        user_action=step.user_action,
        expected_result=step.expected_result,
        start_timestamp=step.start_timestamp,
        end_timestamp=step.end_timestamp,
        transcript_evidence=step.transcript_evidence_list,
        screenshot_evidence=step.screenshot_evidence_list,
        confidence_assessment=step.confidence_assessment,
        review_required=step.review_required,
        user_approved=step.user_approved,
        review_status=step.review_status,
        review_notes=step.review_notes,
        evidence_type=step.evidence_type,
        evidence_completeness=step.evidence_completeness,
        action_type=step.action_type,
        uncertainty_explanation=step.uncertainty_explanation,
        missing_evidence=step.missing_evidence_list,
        contradictory_evidence=step.contradictory_evidence_list,
        created_at=step.created_at,
        updated_at=step.updated_at,
    )


class UploadService:
    def __init__(self, repository: UploadRepository, settings: Settings) -> None:
        self._repository = repository
        self._settings = settings

    async def create_upload(
        self,
        *,
        filename: str,
        content_type: str,
        chunks: AsyncIterator[bytes],
        user_id: str,
    ) -> UploadCreateResponse:
        """Validate, save, extract metadata, generate thumbnail, and record upload."""

        self._validate_file_type(
            filename=filename,
            content_type=content_type,
        )

        upload_id = uuid.uuid4()

        extension = Path(filename).suffix.lower()

        destination = build_storage_path(
            self._settings.upload_dir,
            upload_id,
            extension,
        )

        max_bytes = self._settings.max_upload_size_mb * 1024 * 1024

        saved_file = await save_upload_stream(
            destination,
            chunks,
            max_bytes=max_bytes,
        )

        if saved_file.size_bytes == 0:
            destination.unlink(missing_ok=True)
            raise UnsupportedFileTypeError("Uploaded file is empty.")

        upload = Upload(
            id=upload_id,
            original_filename=filename,
            stored_filename=destination.name,
            mime_type=content_type,
            file_size=saved_file.size_bytes,
            checksum=saved_file.checksum,
            status=UploadStatus.UPLOADED,
            user_id=user_id,
        )

        try:
            upload = await self._repository.add(upload)
        except Exception:
            destination.unlink(missing_ok=True)
            raise

        logger.info(
            "upload_created",
            upload_id=str(upload.id),
            original_filename=filename,
            file_size=saved_file.size_bytes,
            checksum=saved_file.checksum,
        )

        # -------------------------------------------------------
        # Extract metadata + generate thumbnail
        # -------------------------------------------------------

        try:
            metadata = await probe_video(destination)

            thumbnail_path = Path(self._settings.upload_dir) / "thumbnails" / f"{upload.id}.jpg"

            timestamp = select_thumbnail_timestamp(metadata.duration or 0.0)

            await generate_thumbnail(
                destination,
                thumbnail_path,
                timestamp,
            )

            upload.duration = metadata.duration
            upload.width = metadata.width
            upload.height = metadata.height
            upload.fps = metadata.fps
            upload.codec = metadata.codec
            upload.bitrate = metadata.bitrate
            upload.container_format = metadata.container_format
            upload.thumbnail_path = str(thumbnail_path)

            await self._repository.add(upload)

            logger.info(
                "upload_metadata_extracted",
                upload_id=str(upload.id),
                duration=metadata.duration,
                width=metadata.width,
                height=metadata.height,
                codec=metadata.codec,
            )

        except (FFprobeError, FFmpegError) as exc:
            logger.exception(
                "upload_metadata_failed",
                upload_id=str(upload.id),
                error=str(exc),
            )

        return UploadCreateResponse(
            upload_id=upload.id,
            status=upload.status,
        )

    async def get_upload(
        self,
        upload_id: uuid.UUID,
    ) -> UploadRead | None:
        upload = await self._repository.get_by_id(upload_id)
        return UploadRead.model_validate(upload) if upload else None

    async def get_results(self, upload_id: uuid.UUID) -> ResultsResponse | None:
        upload = await self._repository.get_by_id(upload_id)
        if upload is None:
            return None

        workflow_steps = []
        workflow_id = None
        overall_review_status = None
        evidence_coverage = None

        # Fetch workflow if linked
        if upload.workflow_id:
            workflow_repo = WorkflowRepository(self._repository.session)
            workflow = await workflow_repo.get_workflow(upload.workflow_id)
            if workflow:
                workflow_id = workflow.workflow_id
                overall_review_status = workflow.status
                evidence_coverage = workflow.evidence_coverage
                steps, _ = await workflow_repo.get_workflow_steps(workflow.workflow_id)
                workflow_steps = [step_to_response(step) for step in steps]

        return ResultsResponse(
            upload_id=upload.id,
            status=upload.status,
            original_filename=upload.original_filename,
            thumbnail_path=upload.thumbnail_path,
            transcript=upload.transcript,
            documentation=upload.documentation_markdown,
            sop=upload.sop_markdown,
            faq=upload.faq_markdown,
            summary=upload.summary_markdown,
            error=upload.processing_error,
            workflow_steps=workflow_steps,
            transcription_segments=self._load_transcript_segments(upload),
            frames=self._load_frame_metadata(upload.id),
            workflow_id=workflow_id,
            overall_review_status=overall_review_status,
            evidence_coverage=evidence_coverage,
            user_id=upload.user_id,
        )

    def _load_transcript_segments(self, upload: Upload) -> list[TranscriptSegmentResponse]:
        if not upload.transcription_segments_json:
            return []
        try:
            raw = json.loads(upload.transcription_segments_json)
        except (json.JSONDecodeError, TypeError):
            return []
        if not isinstance(raw, list):
            return []
        segments: list[TranscriptSegmentResponse] = []
        for item in raw:
            if isinstance(item, dict) and "text" in item and "start" in item and "end" in item:
                segments.append(
                    TranscriptSegmentResponse(
                        text=str(item["text"]),
                        start=float(item["start"]),
                        end=float(item["end"]),
                        confidence=float(item.get("confidence", 1.0)),
                    )
                )
        return segments

    def _load_frame_metadata(self, upload_id: uuid.UUID) -> list[FrameMetadataResponse]:
        keyframes_dir = (Path(self._settings.upload_dir) / "keyframes" / str(upload_id)).resolve()
        if not keyframes_dir.is_dir():
            return []

        manifest_path = keyframes_dir / "manifest.json"
        if manifest_path.is_file():
            try:
                raw = json.loads(manifest_path.read_text(encoding="utf-8"))
                if isinstance(raw, list):
                    frames: list[FrameMetadataResponse] = []
                    for entry in raw:
                        if not isinstance(entry, dict) or "frame_index" not in entry:
                            continue
                        idx = int(entry["frame_index"])
                        if idx < 0:
                            continue
                        frame_file = keyframes_dir / f"frame_{idx:06d}.png"
                        if not frame_file.is_file():
                            continue
                        frames.append(
                            FrameMetadataResponse(
                                frame_index=idx,
                                timestamp_seconds=float(entry.get("timestamp_seconds", 0.0)),
                                url=f"/api/v1/uploads/{upload_id}/frames/{idx}",
                                sha256_hash=str(entry.get("sha256_hash", "")),
                                phash=str(entry.get("phash", "")),
                                width=entry.get("width"),
                                height=entry.get("height"),
                            )
                        )
                    if frames:
                        return frames
            except (OSError, ValueError, TypeError):
                pass

        frames = []
        for frame_file in sorted(keyframes_dir.glob("frame_*.png")):
            suffix = frame_file.stem.replace("frame_", "")
            if suffix.isdigit():
                idx = int(suffix)
                frames.append(
                    FrameMetadataResponse(
                        frame_index=idx,
                        timestamp_seconds=float(idx),
                        url=f"/api/v1/uploads/{upload_id}/frames/{idx}",
                    )
                )
        return frames

    async def list_uploads(
        self,
        *,
        limit: int = 20,
        offset: int = 0,
        user_id: str | None = None,
    ) -> UploadListResponse:
        if user_id:
            uploads = await self._repository.list_by_user(
                user_id=user_id, limit=limit, offset=offset
            )
            total = await self._repository.count_by_user(user_id=user_id)
        else:
            # For backward compatibility (e.g., admin users)
            uploads = await self._repository.list_all(limit=limit, offset=offset)
            total = await self._repository.count()
        return UploadListResponse(
            items=[UploadRead.model_validate(upload) for upload in uploads],
            total=total,
            limit=limit,
            offset=offset,
        )

    async def get_exportable_results(self, upload_id: uuid.UUID) -> ExportableResults | None:
        upload = await self._repository.get_by_id(upload_id)
        if upload is None:
            return None

        workflow_title: str | None = None
        application_context: str | None = None
        overview: str | None = None
        overall_review_status: str | None = None
        evidence_coverage: float | None = None
        export_steps: tuple[ExportableStep, ...] = ()

        if upload.workflow_id:
            workflow_repo = WorkflowRepository(self._repository.session)
            workflow = await workflow_repo.get_workflow(upload.workflow_id)
            if workflow is not None:
                workflow_title = workflow.workflow_title
                application_context = workflow.application_context
                overview = workflow.overview
                overall_review_status = workflow.status.value
                evidence_coverage = workflow.evidence_coverage
                steps, _ = await workflow_repo.get_workflow_steps(workflow.workflow_id)
                export_steps = tuple(
                    ExportableStep(
                        step_number=step.step_number,
                        action_title=step.action_title,
                        detailed_instructions=step.detailed_instructions,
                        interface_location=step.interface_location,
                        user_action=step.user_action,
                        expected_result=step.expected_result,
                        start_timestamp=step.start_timestamp,
                        end_timestamp=step.end_timestamp,
                        review_status=step.review_status.value,
                        user_approved=step.user_approved,
                        review_notes=step.review_notes,
                        confidence_assessment=step.confidence_assessment,
                        evidence_type=step.evidence_type.value if step.evidence_type else None,
                        action_type=step.action_type.value if step.action_type else None,
                        transcript_evidence=tuple(step.transcript_evidence_list),
                        screenshot_evidence=tuple(step.screenshot_evidence_list),
                        uncertainty_explanation=step.uncertainty_explanation,
                        missing_evidence=tuple(step.missing_evidence_list),
                        contradictory_evidence=tuple(step.contradictory_evidence_list),
                    )
                    for step in steps
                )

        frame_paths: dict[str, Path] = {}
        for export_step in export_steps:
            for ref in export_step.screenshot_evidence:
                if ref in frame_paths or not ref.startswith("frame_"):
                    continue
                suffix = ref[6:]
                if suffix.isdigit():
                    resolved = self.get_frame_path(upload_id, int(suffix))
                    if resolved is not None:
                        frame_paths[ref] = resolved

        return ExportableResults(
            original_filename=upload.original_filename,
            summary=upload.summary_markdown,
            documentation=upload.documentation_markdown,
            sop=upload.sop_markdown,
            faq=upload.faq_markdown,
            transcript=upload.transcript,
            user_id=upload.user_id,
            workflow_title=workflow_title,
            application_context=application_context,
            overview=overview,
            overall_review_status=overall_review_status,
            evidence_coverage=evidence_coverage,
            workflow_steps=export_steps,
            frame_paths=frame_paths,
        )

    def get_frame_path(self, upload_id: uuid.UUID, frame_index: int) -> Path | None:
        """Return the safe persisted PNG path for an extracted keyframe, or None."""
        if frame_index < 0:
            return None
        keyframes_dir = (Path(self._settings.upload_dir) / "keyframes" / str(upload_id)).resolve()
        candidate = (keyframes_dir / f"frame_{frame_index:06d}.png").resolve()
        if candidate.parent != keyframes_dir or not candidate.is_file():
            return None
        return candidate

    async def get_thumbnail_path(self, upload_id: uuid.UUID) -> Path | None:
        """Returns the thumbnail file path for `upload_id` if it safely resides inside
        `upload_dir/thumbnails` and still exists on disk."""
        upload = await self._repository.get_by_id(upload_id)
        if upload is None or not upload.thumbnail_path:
            return None
        thumbnails_dir = (Path(self._settings.upload_dir) / "thumbnails").resolve()
        candidate = Path(upload.thumbnail_path).resolve()
        if candidate.parent != thumbnails_dir or not candidate.is_file():
            return None
        return candidate

    async def retry_processing(
        self, upload_id: uuid.UUID, *, user_id: str | None = None
    ) -> UploadRead | None:
        """Atomically resets a failed upload back to `uploaded` so the caller can
        re-trigger processing without racing concurrent retry requests."""
        upload = await self._repository.get_by_id(upload_id)
        if upload is None:
            return None
        if user_id is not None and upload.user_id != user_id:
            return None

        if upload.status != UploadStatus.FAILED:
            raise ConflictError(
                f"Upload {upload_id} is '{upload.status.value}', not 'failed' — "
                "only failed uploads can be retried."
            )

        reset_ok = await self._repository.reset_for_retry(upload_id, user_id=user_id)
        if not reset_ok:
            refreshed = await self._repository.get_by_id(upload_id)
            if refreshed is None or (user_id is not None and refreshed.user_id != user_id):
                return None
            raise ConflictError(
                f"Upload {upload_id} is '{refreshed.status.value}', not 'failed' — "
                "only failed uploads can be retried."
            )

        keyframes_dir = Path(self._settings.upload_dir) / "keyframes" / str(upload_id)
        if keyframes_dir.exists():
            shutil.rmtree(keyframes_dir, ignore_errors=True)

        await self._repository.session.refresh(upload)
        logger.info("upload_retry_requested", upload_id=str(upload_id))
        return UploadRead.model_validate(upload)

    async def regenerate_documentation(
        self,
        upload_id: uuid.UUID,
        *,
        user_id: str,
        workflow_repo: WorkflowRepository,
        document_service: GeminiDocumentGenerationService,
        confirm_overwrite: bool = False,
    ) -> RegenerateDocumentationResponse:
        """Regenerate narrative docs from the latest canonical workflow steps.

        Preserves existing documentation unchanged if validation or Gemini fails.
        Requires `confirm_overwrite=True` whenever existing narrative content
        would be replaced.
        """
        from app.services.document_generation_service import build_canonical_sop_markdown
        from app.services.pipeline_service import format_workflow_steps_for_docs

        upload = await self._repository.get_by_id(upload_id)
        if upload is None or upload.user_id != user_id:
            raise NotFoundError(f"Upload {upload_id} was not found")

        if not upload.workflow_id:
            raise NotFoundError(f"No workflow associated with upload {upload_id}")

        workflow = await workflow_repo.get_workflow(upload.workflow_id)
        if workflow is None or workflow.user_id != user_id:
            raise NotFoundError(f"Workflow {upload.workflow_id} was not found")

        has_existing_docs = any(
            bool((value or "").strip())
            for value in (
                upload.documentation_markdown,
                upload.sop_markdown,
                upload.faq_markdown,
                upload.summary_markdown,
            )
        )
        if has_existing_docs and not confirm_overwrite:
            raise ConflictError(
                "Existing documentation would be overwritten. "
                "Confirm overwrite to regenerate from the latest workflow steps."
            )

        steps, _ = await workflow_repo.get_workflow_steps(workflow.workflow_id)
        if not steps and not (upload.transcript or "").strip():
            raise ConflictError(
                "Cannot regenerate documentation without workflow steps or transcript evidence."
            )

        structured_context = (
            "REGENERATION RULES:\n"
            "- Use the latest canonical workflow steps below as the authoritative source "
            "of truth.\n"
            "- Steps marked approved or edited reflect explicit user review and MUST override any "
            "conflicting wording in the raw transcript.\n"
            "- Use each step's exact Action Title verbatim as the step heading in documentation "
            "and SOP. Do NOT paraphrase or revert to older titles.\n"
            "- Include every step's exact Reviewer notes verbatim when present.\n"
            "- Preserve timestamps, screenshot/transcript evidence refs, and all uncertain, "
            "inferred, missing, or conflicting evidence warnings.\n"
            "- Do not fabricate missing UI elements, actions, or outcomes.\n\n"
            f"Workflow Title: {workflow.workflow_title}\n"
            f"Application Context: {workflow.application_context or 'Unknown'}\n\n"
            + format_workflow_steps_for_docs(steps)
            if steps
            else ""
        )

        try:
            generated = await document_service.generate(
                upload.transcript or "",
                workflow_context=structured_context or None,
            )
        except DocumentGenerationError as exc:
            logger.error(
                "documentation_regeneration_failed",
                upload_id=str(upload_id),
                workflow_id=workflow.workflow_id,
                error=str(exc),
            )
            raise ExternalServiceError(f"Failed to regenerate documentation: {exc}") from exc

        canonical_sop = build_canonical_sop_markdown(steps) if steps else generated.sop
        upload.documentation_markdown = generated.documentation
        upload.sop_markdown = canonical_sop
        upload.faq_markdown = generated.faq
        upload.summary_markdown = generated.summary
        await self._repository.add(upload)
        await self._repository.session.commit()

        approved_count = sum(1 for step in steps if step.review_status == ReviewStatus.APPROVED)
        uncertain_count = sum(
            1
            for step in steps
            if (
                step.action_type in (ActionType.UNCERTAIN, ActionType.INFERRED)
                or step.evidence_type in (EvidenceType.UNCERTAIN, EvidenceType.INFERRED)
                or step.evidence_completeness == EvidenceCompleteness.CONFLICTING
                or bool(step.uncertainty_explanation)
                or bool(step.contradictory_evidence_list)
            )
        )

        logger.info(
            "documentation_regenerated",
            upload_id=str(upload_id),
            workflow_id=workflow.workflow_id,
            steps_used=len(steps),
            approved_steps_count=approved_count,
            uncertain_steps_count=uncertain_count,
        )

        return RegenerateDocumentationResponse(
            upload_id=upload.id,
            workflow_id=workflow.workflow_id,
            documentation=generated.documentation,
            sop=canonical_sop,
            faq=generated.faq,
            summary=generated.summary,
            regenerated_at=datetime.now(UTC),
            steps_used=len(steps),
            approved_steps_count=approved_count,
            uncertain_steps_count=uncertain_count,
        )

    def _validate_file_type(
        self,
        *,
        filename: str,
        content_type: str,
    ) -> None:
        if not file_extension_allowed(
            filename,
            self._settings.allowed_upload_extensions,
        ):
            raise UnsupportedFileTypeError(
                "Only MP4 files are supported. Allowed extensions: "
                f"{', '.join(self._settings.allowed_upload_extensions)}"
            )

        # Strip optional MIME parameters such as `video/mp4; codecs=avc1`.
        base_mime = content_type.split(";", 1)[0].strip()
        if not mime_type_allowed(
            base_mime,
            self._settings.allowed_upload_mime_types,
        ):
            raise UnsupportedFileTypeError(
                "Only MP4 files are supported. Allowed content types: "
                f"{', '.join(self._settings.allowed_upload_mime_types)}"
            )
