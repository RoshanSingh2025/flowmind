"""Regression tests for canonical SOP synchronization on regeneration,
approval survival, Whisper vocabulary hints, and failure/retry paths.
"""

from __future__ import annotations

import json
import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_document_generation_service
from app.core.config import Settings, get_settings
from app.models.upload import Upload, UploadStatus
from app.models.user import User
from app.models.workflow import (
    ActionType,
    EvidenceCompleteness,
    EvidenceType,
    ReviewStatus,
    Workflow,
    WorkflowStatus,
    WorkflowStep,
)
from app.repositories.upload_repository import UploadRepository
from app.services.document_generation_service import (
    DocumentGenerationError,
    GeneratedDocuments,
)
from app.services.transcription_service import FasterWhisperTranscriptionService
from app.services.upload_service import UploadService
from app.utils.export import build_markdown_bundle, build_pdf_bundle


class _FakeDocService:
    def __init__(self, result: GeneratedDocuments | Exception) -> None:
        self.result = result
        self.calls: list[tuple[str, str | None]] = []

    async def generate(
        self, transcript: str, *, workflow_context: str | None = None
    ) -> GeneratedDocuments:
        self.calls.append((transcript, workflow_context))
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


async def _seed_reviewed_workflow(
    db_session: AsyncSession, user: User
) -> tuple[Upload, Workflow, list[WorkflowStep]]:
    upload_id = uuid.uuid4()
    workflow = Workflow(
        workflow_id=str(uuid.uuid4()),
        workflow_title="Key Rotation Walkthrough",
        application_context="Cloud Console",
        overview="Rotate API keys safely",
        status=WorkflowStatus.PARTIALLY_APPROVED,
        user_id=user.id,
    )
    db_session.add(workflow)
    await db_session.flush()

    step1 = WorkflowStep(
        step_id=str(uuid.uuid4()),
        workflow_id=workflow.workflow_id,
        step_number=1,
        action_title="Open Security Console",
        detailed_instructions="Navigate to Security Console via the left sidebar.",
        interface_location="Left Sidebar",
        user_action="Click Security Console",
        expected_result="Security Console loads",
        start_timestamp=0.0,
        end_timestamp=4.0,
        transcript_evidence=json.dumps(["Open Settings tab first."]),
        screenshot_evidence=json.dumps(["frame_000000"]),
        confidence_assessment=0.91,
        review_required=False,
        user_approved=True,
        review_status=ReviewStatus.APPROVED,
        review_notes="Verified label in frame 0.",
        evidence_type=EvidenceType.BOTH,
        evidence_completeness=EvidenceCompleteness.COMPLETE,
        action_type=ActionType.CORROBORATED,
    )
    step2 = WorkflowStep(
        step_id=str(uuid.uuid4()),
        workflow_id=workflow.workflow_id,
        step_number=2,
        action_title="Revoke Old Token",
        detailed_instructions="Click Revoke next to the expired token.",
        interface_location="Tokens Table",
        user_action="Click Revoke",
        expected_result="Token is revoked",
        start_timestamp=4.0,
        end_timestamp=9.0,
        transcript_evidence=json.dumps(["Revoke the old token."]),
        screenshot_evidence=json.dumps(["frame_000001"]),
        confidence_assessment=0.62,
        review_required=True,
        user_approved=None,
        review_status=ReviewStatus.PENDING,
        review_notes="Double-check confirmation dialog.",
        uncertainty_explanation="Confirmation modal transition was brief.",
        evidence_type=EvidenceType.BOTH,
        evidence_completeness=EvidenceCompleteness.COMPLETE,
        action_type=ActionType.UNCERTAIN,
    )
    db_session.add_all([step1, step2])
    upload = Upload(
        id=upload_id,
        original_filename="rotation.mp4",
        stored_filename=f"{upload_id}.mp4",
        mime_type="video/mp4",
        file_size=1024,
        checksum="deadbeef" * 8,
        status=UploadStatus.COMPLETED,
        transcript="Open Settings tab first. Revoke the old token.",
        summary_markdown="Old summary.",
        documentation_markdown="### 1. Old Stale Heading",
        sop_markdown="1. Open Settings tab first (old stale text).",
        faq_markdown="Old FAQ.",
        workflow_id=workflow.workflow_id,
        user_id=user.id,
    )
    db_session.add(upload)
    await db_session.commit()
    return upload, workflow, [step1, step2]


@pytest.mark.asyncio
async def test_regenerate_builds_canonical_sop_and_preserves_approvals(
    test_app,
    client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
) -> None:
    """Task 1 & 2: Regenerating uses canonical edited/approved titles and notes in SOP,
    Markdown, and PDF with no contradicting old SOP prose, and leaves approvals intact."""
    upload, workflow, _ = await _seed_reviewed_workflow(db_session, test_user)

    fake_doc = _FakeDocService(
        GeneratedDocuments(
            documentation="### 1. Open Security Console\nVerified label in frame 0.",
            sop="1. Open Settings tab first (LLM paraphrased stale text!).",
            faq="- Q: Where? A: Open Security Console.",
            summary="Rotate API keys safely.",
        )
    )
    test_app.dependency_overrides[get_document_generation_service] = lambda: fake_doc
    try:
        resp = await client.post(
            f"/api/v1/uploads/{upload.id}/documentation/regenerate",
            json={"confirm_overwrite": True},
        )
    finally:
        test_app.dependency_overrides.pop(get_document_generation_service, None)

    assert resp.status_code == 200
    body = resp.json()
    assert fake_doc.calls
    _, workflow_context = fake_doc.calls[0]
    assert workflow_context is not None
    assert "exact Action Title verbatim" in workflow_context
    assert "Reviewer notes verbatim" in workflow_context

    # SOP MUST be canonical, clean (no internal [approved]/[edited] tags), with exact notes
    assert "Open Security Console" in body["sop"]
    assert "[approved]" not in body["sop"]
    assert "[edited]" not in body["sop"]
    assert "[pending]" not in body["sop"]
    assert "Verified label in frame 0." in body["sop"]
    assert "Revoke Old Token" in body["sop"]
    assert "Double-check confirmation dialog." in body["sop"]
    assert "Confirmation modal transition was brief." in body["sop"]
    assert "Open Settings tab first" not in body["sop"]
    assert "stale text" not in body["sop"]

    # Approval statuses MUST survive regeneration untouched
    steps = (
        (
            await db_session.execute(
                select(WorkflowStep)
                .where(WorkflowStep.workflow_id == workflow.workflow_id)
                .order_by(WorkflowStep.step_number)
            )
        )
        .scalars()
        .all()
    )
    assert steps[0].review_status == ReviewStatus.APPROVED
    assert steps[0].user_approved is True
    assert steps[1].review_status == ReviewStatus.PENDING
    assert steps[1].user_approved is None

    # Markdown and PDF exports reflect the updated canonical SOP & notes
    service = UploadService(UploadRepository(db_session), get_settings())
    exportable = await service.get_exportable_results(upload.id)
    assert exportable is not None
    md = build_markdown_bundle(exportable)
    assert "Open Security Console" in md
    assert "Verified label in frame 0." in md
    assert "stale text" not in md

    pdf_bytes = build_pdf_bundle(exportable)
    assert pdf_bytes.startswith(b"%PDF-")
    assert b"Open Security Console" in pdf_bytes
    assert b"Verified label in frame 0." in pdf_bytes
    assert b"stale text" not in pdf_bytes


@pytest.mark.asyncio
async def test_regenerate_api_error_preserves_existing_docs_and_approvals(
    test_app,
    client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
) -> None:
    """Task 4: AI API error during regeneration returns 502 and leaves docs/approvals intact."""
    upload, workflow, _ = await _seed_reviewed_workflow(db_session, test_user)

    failing = _FakeDocService(DocumentGenerationError("Simulated Gemini 503 outage"))
    test_app.dependency_overrides[get_document_generation_service] = lambda: failing
    try:
        resp = await client.post(
            f"/api/v1/uploads/{upload.id}/documentation/regenerate",
            json={"confirm_overwrite": True},
        )
    finally:
        test_app.dependency_overrides.pop(get_document_generation_service, None)

    assert resp.status_code == 502
    await db_session.refresh(upload)
    assert upload.sop_markdown == "1. Open Settings tab first (old stale text)."
    assert upload.documentation_markdown == "### 1. Old Stale Heading"
    steps = (
        (
            await db_session.execute(
                select(WorkflowStep)
                .where(WorkflowStep.workflow_id == workflow.workflow_id)
                .order_by(WorkflowStep.step_number)
            )
        )
        .scalars()
        .all()
    )
    assert steps[0].review_status == ReviewStatus.APPROVED


@pytest.mark.asyncio
async def test_bad_file_upload_and_retry_error_paths(
    client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
) -> None:
    """Task 4: Reject bad extension/MIME/empty MP4 and enforce retry state checks."""
    completed_upload, _, _ = await _seed_reviewed_workflow(db_session, test_user)

    # 1. Non-MP4 extension
    r_txt = await client.post(
        "/api/v1/uploads",
        files={"file": ("notes.txt", b"hello world", "text/plain")},
    )
    assert r_txt.status_code == 422

    # 2. MP4 extension with wrong MIME type
    r_mime = await client.post(
        "/api/v1/uploads",
        files={"file": ("clip.mp4", b"not-a-video", "application/pdf")},
    )
    assert r_mime.status_code == 422

    # 3. Empty 0-byte MP4
    r_empty = await client.post(
        "/api/v1/uploads",
        files={"file": ("empty.mp4", b"", "video/mp4")},
    )
    assert r_empty.status_code in (400, 422)

    # 4. Retry on a COMPLETED (non-failed) upload must fail with 409
    r_retry_conflict = await client.post(f"/api/v1/uploads/{completed_upload.id}/retry")
    assert r_retry_conflict.status_code == 409


def test_whisper_initial_prompt_kwarg_compatibility() -> None:
    """Task 3: General software vocabulary hint is passed when supported and omitted when blank."""

    class _ModernModel:
        def transcribe(
            self,
            audio: str,
            *,
            vad_filter: bool = True,
            initial_prompt: str | None = None,
            **kwargs,
        ):
            raise AssertionError("not called")

    class _LegacyModel:
        def transcribe(self, audio: str, vad_filter: bool = True):
            raise AssertionError("not called")

    svc_on = FasterWhisperTranscriptionService(Settings())
    kw_on = svc_on._build_transcribe_kwargs(_ModernModel())
    assert "initial_prompt" in kw_on
    assert "API keys" in kw_on["initial_prompt"]

    svc_off = FasterWhisperTranscriptionService(Settings(whisper_initial_prompt="   "))
    kw_off = svc_off._build_transcribe_kwargs(_ModernModel())
    assert "initial_prompt" not in kw_off

    kw_legacy = svc_on._build_transcribe_kwargs(_LegacyModel())
    assert "initial_prompt" not in kw_legacy


def test_whisper_splits_single_long_multi_sentence_segment() -> None:
    """Multi-sentence segments emitted when initial_prompt is set must split into
    separate timestamped segments so multimodal reasoning doesn't collapse steps."""

    class _FakeWord:
        def __init__(self, word: str, start: float, end: float) -> None:
            self.word = word
            self.start = start
            self.end = end

    text = "Open Settings. Click API keys. Generate key."
    words = [
        _FakeWord("Open", 0.0, 0.4),
        _FakeWord("Settings.", 0.4, 1.2),
        _FakeWord("Click", 2.0, 2.3),
        _FakeWord("API", 2.3, 2.7),
        _FakeWord("keys.", 2.7, 3.4),
        _FakeWord("Generate", 4.5, 5.0),
        _FakeWord("key.", 5.0, 5.6),
    ]
    split = FasterWhisperTranscriptionService._split_multi_sentence_segment(
        text=text, start=0.0, end=6.0, confidence=0.92, words=words
    )
    assert len(split) == 3
    assert split[0].text == "Open Settings."
    assert split[0].start == 0.0 and split[0].end == 1.2
    assert split[1].text == "Click API keys."
    assert split[1].start == 2.0 and split[1].end == 3.4
    assert split[2].text == "Generate key."
    assert split[2].start == 4.5 and split[2].end == 5.6

    fallback = FasterWhisperTranscriptionService._split_multi_sentence_segment(
        text=text, start=0.0, end=6.0, confidence=0.90, words=None
    )
    assert len(fallback) == 3
    assert fallback[0].start == 0.0
    assert fallback[-1].end == 6.0


def test_tail_artifact_guard_preserves_short_words_and_drops_clipped_suffix() -> None:
    """Real short speech like 'Save.' or 'Done.' at video end must NEVER be dropped,
    while a very-low-confidence clipped suffix like 'log.' after 'dialog.' is dropped."""

    class _FakeSeg:
        def __init__(self, text: str, start: float, end: float, avg_logprob: float) -> None:
            self.text = text
            self.start = start
            self.end = end
            self.avg_logprob = avg_logprob
            self.no_speech_prob = 0.0
            self.compression_ratio = 1.0
            self.words = None

    svc = FasterWhisperTranscriptionService(Settings())

    # Real short word "Save." at high confidence AND "Done." even at very low confidence
    kept = svc._normalize_segments(
        [
            _FakeSeg("Click the create button.", 0.0, 2.0, -0.1),
            _FakeSeg("Save.", 2.5, 2.8, -0.2),
            _FakeSeg("Done.", 3.2, 3.5, -0.95),
        ],
        detected_language="en",
        language_probability=0.99,
    )
    assert [s.text for s in kept] == ["Click the create button.", "Save.", "Done."]

    # Clipped suffix "log." right after "dialog." at 0.01 confidence IS dropped
    dropped = svc._normalize_segments(
        [
            _FakeSeg("Close the dialog.", 0.0, 2.0, -0.1),
            _FakeSeg("log.", 2.0, 2.22, -0.99),
        ],
        detected_language="en",
        language_probability=0.99,
    )
    assert [s.text for s in dropped] == ["Close the dialog."]


def test_unpunctuated_speech_splits_on_pauses_and_long_fallback() -> None:
    """Unpunctuated speech must not collapse into one giant segment."""

    class _FakeWord:
        def __init__(self, word: str, start: float, end: float) -> None:
            self.word = word
            self.start = start
            self.end = end

    # 1. With word timestamps and >= 0.7s acoustic pauses (no punctuation at all)
    words = [
        _FakeWord("open", 0.0, 0.4),
        _FakeWord("settings", 0.4, 1.0),
        _FakeWord("click", 2.0, 2.3),
        _FakeWord("api", 2.3, 2.6),
        _FakeWord("keys", 2.6, 3.1),
        _FakeWord("generate", 4.2, 4.7),
        _FakeWord("key", 4.7, 5.1),
    ]
    split_pause = FasterWhisperTranscriptionService._split_multi_sentence_segment(
        text="open settings click api keys generate key",
        start=0.0,
        end=5.1,
        confidence=0.9,
        words=words,
    )
    assert len(split_pause) == 3
    assert [s.text for s in split_pause] == [
        "open settings",
        "click api keys",
        "generate key",
    ]

    # 2. Long unpunctuated segment with NO word timestamps still splits cleanly
    long_text = " ".join(f"word{i}" for i in range(18))
    split_long = FasterWhisperTranscriptionService._split_multi_sentence_segment(
        text=long_text,
        start=0.0,
        end=18.0,
        confidence=0.88,
        words=None,
    )
    assert len(split_long) >= 2
    assert split_long[0].start == 0.0
    assert split_long[-1].end == 18.0
