"""Regression tests for `PipelineService` persistence.

Exercises `PipelineService.process()` directly against the in-memory test
database (bypassing HTTP/ffmpeg/faster-whisper/Gemini), asserting that each
pipeline stage's output is actually committed to the `uploads` row — not
just held in memory — and specifically that a transcript already produced
by a successful transcription step is NOT lost if the later document
generation step fails.
"""

from __future__ import annotations

import hashlib
import uuid
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.upload import Upload, UploadStatus
from app.models.user import User, UserRole
from app.repositories.upload_repository import UploadRepository
from app.services.document_generation_service import DocumentGenerationError, GeneratedDocuments
from app.services.keyframe_service import ExtractedFrame, KeyframeExtractionResult
from app.services.pipeline_service import PipelineService
from app.services.transcription_service import TranscriptionResult, TranscriptSegment
from app.services.visual_analysis_service import (
    FrameAnalysis,
    InterfaceElement,
    VisualAction,
    VisualAnalysisResult,
)

pytestmark = pytest.mark.asyncio


async def _create_uploaded_row(session: AsyncSession) -> Upload:
    user = User(
        id=str(uuid.uuid4()),
        email=f"pipeline-{uuid.uuid4()}@example.com",
        username=f"pipeline_{uuid.uuid4().hex[:8]}",
        role=UserRole.USER,
        is_active=True,
    )
    user.set_password("testpassword123")
    session.add(user)
    await session.flush()

    upload = Upload(
        original_filename="demo.mp4",
        stored_filename=f"{uuid.uuid4()}.mp4",
        mime_type="video/mp4",
        file_size=1024,
        checksum=hashlib.sha256(b"fake").hexdigest(),
        status=UploadStatus.UPLOADED,
        user_id=user.id,
    )
    return await UploadRepository(session).add(upload)


class _FakeKeyframeService:
    def extract_keyframes(self, video_path: Path, upload_id: str = "") -> KeyframeExtractionResult:
        return KeyframeExtractionResult(
            upload_id=upload_id,
            total_frames_analyzed=2,
            frames_extracted=[
                ExtractedFrame(
                    frame_index=0,
                    timestamp_seconds=0.5,
                    file_path=Path("frame_0.png"),
                    sha256_hash="0" * 64,
                    phash="0" * 16,
                )
            ],
            total_duration_seconds=2.0,
            processing_time_seconds=0.01,
        )


class _FakeVisualAnalysisService:
    def analyze_keyframes(self, frames: list[ExtractedFrame]) -> VisualAnalysisResult:
        return VisualAnalysisResult(
            upload_id="",
            total_frames_analyzed=len(frames),
            analyses=(
                FrameAnalysis(
                    frame_index=0,
                    timestamp_seconds=0.5,
                    application_id="TestApp",
                    interface_elements=(InterfaceElement(element_type="button", label="Start"),),
                    detected_actions=(
                        VisualAction(action_type="click", description="Click Start"),
                    ),
                    visible_text="Start",
                ),
            ),
            processing_time_seconds=0.01,
        )


class _FakeTranscriptionService:
    def __init__(self, transcript: str, segments: list | None = None) -> None:
        self._transcript = transcript
        self._segments = segments or [
            {"text": transcript, "start": 0.0, "end": 1.0, "confidence": 0.9}
        ]

    async def transcribe(self, audio_path: Path) -> TranscriptionResult:
        segments = [
            TranscriptSegment(
                text=seg_data.get("text", f"segment {i}"),
                start=seg_data.get("start", i * 3.0),
                end=seg_data.get("end", (i + 1) * 3.0),
                confidence=seg_data.get("confidence", 0.9),
            )
            for i, seg_data in enumerate(self._segments)
        ]

        return TranscriptionResult(
            text=self._transcript,
            segments=tuple(segments),
            language="en",
            language_probability=0.95,
        )


class _FakeDocumentServiceSuccess:
    async def generate(self, transcript: str) -> GeneratedDocuments:
        return GeneratedDocuments(
            documentation="# Docs", sop="# SOP", faq="# FAQ", summary="# Summary"
        )


class _FakeDocumentServiceFailure:
    async def generate(self, transcript: str) -> GeneratedDocuments:
        raise DocumentGenerationError("Gemini API returned 500: internal error")


async def _noop_extract_audio(video_path: Path, output_path: Path) -> None:
    return None


async def test_pipeline_persists_transcript_and_documents_on_success(
    db_session: AsyncSession, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.services.pipeline_service.extract_audio", _noop_extract_audio)

    upload = await _create_uploaded_row(db_session)
    await db_session.commit()

    settings = get_settings().model_copy(update={"upload_dir": str(tmp_path)})
    (tmp_path / upload.stored_filename).write_bytes(b"fake mp4")

    service = PipelineService(
        session=db_session,
        settings=settings,
        keyframe_service=_FakeKeyframeService(),
        visual_analysis_service=_FakeVisualAnalysisService(),
        transcription_service=_FakeTranscriptionService("hello world"),
        document_service=_FakeDocumentServiceSuccess(),
    )
    await service.process(upload.id)

    persisted = await UploadRepository(db_session).get_by_id(upload.id)
    assert persisted is not None
    assert persisted.status == UploadStatus.COMPLETED
    assert persisted.transcript == "hello world"
    assert persisted.documentation_markdown == "# Docs"
    assert persisted.sop_markdown == "# SOP"
    assert persisted.faq_markdown == "# FAQ"
    assert persisted.summary_markdown == "# Summary"
    assert persisted.processing_error is None
    assert persisted.workflow_id is not None


async def test_pipeline_persists_transcript_even_when_document_generation_fails(
    db_session: AsyncSession, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression test: previously, a successful transcription followed by
    a failed document-generation step discarded the transcript entirely,
    because both were only ever written to the DB in a single commit at the
    very end of `process()`. The transcript must now survive on its own."""
    monkeypatch.setattr("app.services.pipeline_service.extract_audio", _noop_extract_audio)

    upload = await _create_uploaded_row(db_session)
    await db_session.commit()

    settings = get_settings().model_copy(update={"upload_dir": str(tmp_path)})
    (tmp_path / upload.stored_filename).write_bytes(b"fake mp4")

    service = PipelineService(
        session=db_session,
        settings=settings,
        keyframe_service=_FakeKeyframeService(),
        visual_analysis_service=_FakeVisualAnalysisService(),
        transcription_service=_FakeTranscriptionService("this should survive"),
        document_service=_FakeDocumentServiceFailure(),
    )
    await service.process(upload.id)

    persisted = await UploadRepository(db_session).get_by_id(upload.id)
    assert persisted is not None
    assert persisted.status == UploadStatus.FAILED
    assert persisted.transcript == "this should survive"
    assert persisted.processing_error
    # Never leak the raw upstream error text to a persisted/API-visible field.
    assert "Gemini" not in persisted.processing_error
