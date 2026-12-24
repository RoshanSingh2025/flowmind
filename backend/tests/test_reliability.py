"""Tests for AI readiness, retry behavior, CORS configuration, and temp file cleanup."""

from __future__ import annotations

import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.main import create_app
from app.models.upload import Upload, UploadStatus
from app.models.user import User, UserRole
from app.services.document_generation_service import GeminiDocumentGenerationService
from app.services.keyframe_service import ExtractedFrame, KeyframeExtractionResult
from app.services.pipeline_service import PipelineService
from app.services.transcription_service import TranscriptionResult, TranscriptSegment
from app.services.visual_analysis_service import (
    FrameAnalysis,
    GeminiVisualAnalysisProvider,
    InterfaceElement,
    VisualAction,
    VisualAnalysisResult,
)


def test_visual_analysis_fails_cleanly_without_api_key(tmp_path: Path) -> None:
    frame_file = tmp_path / "frame.png"
    frame_file.write_bytes(b"png-bytes")
    provider = GeminiVisualAnalysisProvider(
        SimpleNamespace(gemini_api_key=None, gemini_model="gemini-2.5-flash", gemini_timeout=10)
    )
    analysis = provider.analyze_frame(frame_file, 1.5)
    assert analysis.error is not None
    assert "GEMINI_API_KEY" in analysis.error


def test_visual_analysis_retries_transient_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    frame_file = tmp_path / "frame.png"
    frame_file.write_bytes(b"png-bytes")

    calls = 0

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, *args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise httpx.TimeoutException("timed out")
            resp = MagicMock()
            resp.status_code = 200
            resp.json.return_value = {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": (
                                        '{"application":"App","elements":[],"actions":[],'
                                        '"visible_text":"OK","uncertain":false}'
                                    )
                                }
                            ]
                        }
                    }
                ]
            }
            return resp

    monkeypatch.setattr("app.services.visual_analysis_service.httpx.Client", _FakeClient)
    monkeypatch.setattr("app.services.visual_analysis_service.time.sleep", lambda _: None)

    provider = GeminiVisualAnalysisProvider(
        SimpleNamespace(
            gemini_api_key="test-key", gemini_model="gemini-2.5-flash", gemini_timeout=5
        )
    )
    analysis = provider.analyze_frame(frame_file, 2.0)

    assert calls == 2
    assert analysis.error is None
    assert analysis.application_id == "App"
    assert analysis.visible_text == "OK"


async def test_document_generation_retries_transient_network_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0

    class _FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, *args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise httpx.ConnectError("transient network error")
            resp = MagicMock()
            resp.status_code = 200
            resp.json.return_value = {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": (
                                        '{"documentation":"Doc","sop":"1. Step",'
                                        '"faq":"- Q","summary":"Summary"}'
                                    )
                                }
                            ]
                        }
                    }
                ]
            }
            return resp

    async def _no_sleep(_: float) -> None:
        return None

    monkeypatch.setattr(
        "app.services.document_generation_service.httpx.AsyncClient", _FakeAsyncClient
    )
    monkeypatch.setattr("app.services.document_generation_service.asyncio.sleep", _no_sleep)

    settings = get_settings().model_copy(update={"gemini_api_key": "test-key"})
    docs = await GeminiDocumentGenerationService(settings).generate("Click Start")

    assert calls == 2
    assert docs.documentation == "Doc"
    assert docs.sop == "1. Step"


async def test_cors_allows_origin_without_trailing_slash() -> None:
    app = create_app()
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        resp = await client.options(
            "/api/v1/health",
            headers={
                "Origin": "http://localhost:3000",
                "Access-Control-Request-Method": "GET",
            },
        )
    assert resp.status_code == 200
    assert resp.headers.get("access-control-allow-origin") == "http://localhost:3000"


async def test_pipeline_cleans_up_temp_audio_and_keyframes(
    db_session: AsyncSession, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = User(
        email="cleanup@example.com",
        username="cleanupuser",
        role=UserRole.USER,
        is_active=True,
    )
    user.set_password("StrongPassword123!")
    db_session.add(user)
    await db_session.flush()

    upload = Upload(
        original_filename="cleanup.mp4",
        stored_filename="cleanup.mp4",
        mime_type="video/mp4",
        file_size=128,
        checksum="a" * 64,
        status=UploadStatus.UPLOADED,
        user_id=user.id,
    )
    db_session.add(upload)
    await db_session.commit()
    await db_session.refresh(upload)

    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    (upload_dir / "cleanup.mp4").write_bytes(b"mp4")

    temp_kf_dir = Path(tempfile.mkdtemp(prefix="flowmind_keyframes_test_"))
    temp_frame = temp_kf_dir / "keyframe_000000.png"
    temp_frame.write_bytes(b"png")

    class _FakeKeyframeService:
        def extract_keyframes(
            self, video_path: Path, upload_id: str = ""
        ) -> KeyframeExtractionResult:
            return KeyframeExtractionResult(
                upload_id=upload_id,
                total_frames_analyzed=1,
                frames_extracted=[
                    ExtractedFrame(
                        frame_index=0,
                        timestamp_seconds=0.0,
                        file_path=temp_frame,
                        sha256_hash="0" * 64,
                        phash="0" * 16,
                    )
                ],
                total_duration_seconds=1.0,
                processing_time_seconds=0.01,
            )

    class _FakeVisualService:
        def analyze_keyframes(self, frames: list[ExtractedFrame]) -> VisualAnalysisResult:
            return VisualAnalysisResult(
                upload_id="",
                total_frames_analyzed=len(frames),
                analyses=(
                    FrameAnalysis(
                        frame_index=0,
                        timestamp_seconds=0.0,
                        application_id="App",
                        interface_elements=(InterfaceElement(element_type="button", label="Go"),),
                        detected_actions=(VisualAction(action_type="click", description="Go"),),
                        visible_text="Go",
                    ),
                ),
                processing_time_seconds=0.01,
            )

    class _FakeTranscriptionService:
        async def transcribe(self, audio_path: Path) -> TranscriptionResult:
            assert audio_path.exists()
            return TranscriptionResult(
                text="Click Go",
                segments=(TranscriptSegment(text="Click Go", start=0.0, end=1.0, confidence=0.9),),
            )

    class _FakeDocService:
        async def generate(self, transcript: str):
            return SimpleNamespace(documentation="Doc", sop="SOP", faq="FAQ", summary="Summary")

    async def _fake_extract_audio(video_path: Path, output_path: Path) -> None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"wav")

    monkeypatch.setattr("app.services.pipeline_service.extract_audio", _fake_extract_audio)

    settings = get_settings().model_copy(update={"upload_dir": str(upload_dir)})
    await PipelineService(
        session=db_session,
        settings=settings,
        keyframe_service=_FakeKeyframeService(),
        visual_analysis_service=_FakeVisualService(),
        transcription_service=_FakeTranscriptionService(),
        document_service=_FakeDocService(),
    ).process(upload.id)

    expected_audio = upload_dir / "audio" / f"{upload.id}.wav"
    assert not expected_audio.exists()
    assert not temp_kf_dir.exists()
    persisted_frame = upload_dir / "keyframes" / str(upload.id) / "frame_000000.png"
    assert persisted_frame.is_file()


async def test_startup_recovery_resets_orphaned_processing_uploads(
    test_app,
    db_session: AsyncSession,
) -> None:
    from app.main import _recover_orphaned_uploads
    from app.repositories.upload_repository import UploadRepository

    user = User(
        email="recover@example.com",
        username="recoveruser",
        role=UserRole.USER,
        is_active=True,
    )
    user.set_password("StrongPassword123!")
    db_session.add(user)
    await db_session.flush()

    stuck_proc = Upload(
        original_filename="stuck1.mp4",
        stored_filename="stuck1.mp4",
        mime_type="video/mp4",
        file_size=100,
        checksum="1" * 64,
        status=UploadStatus.PROCESSING,
        user_id=user.id,
    )
    stuck_queued = Upload(
        original_filename="stuck2.mp4",
        stored_filename="stuck2.mp4",
        mime_type="video/mp4",
        file_size=100,
        checksum="2" * 64,
        status=UploadStatus.QUEUED,
        user_id=user.id,
    )
    completed = Upload(
        original_filename="done.mp4",
        stored_filename="done.mp4",
        mime_type="video/mp4",
        file_size=100,
        checksum="3" * 64,
        status=UploadStatus.COMPLETED,
        user_id=user.id,
    )
    db_session.add_all([stuck_proc, stuck_queued, completed])
    await db_session.commit()

    stuck_proc_id = stuck_proc.id
    stuck_queued_id = stuck_queued.id
    completed_id = completed.id

    await _recover_orphaned_uploads(test_app)
    db_session.expire_all()

    repo = UploadRepository(db_session)
    r1 = await repo.get_by_id(stuck_proc_id)
    r2 = await repo.get_by_id(stuck_queued_id)
    r3 = await repo.get_by_id(completed_id)

    assert r1 is not None and r1.status == UploadStatus.FAILED
    assert r1.processing_error and "restarted" in r1.processing_error
    assert r2 is not None and r2.status == UploadStatus.FAILED
    assert r3 is not None and r3.status == UploadStatus.COMPLETED


async def test_claim_for_processing_prevents_concurrent_duplicate_claim(
    db_session: AsyncSession,
) -> None:
    from app.repositories.upload_repository import UploadRepository

    user = User(
        email="claim@example.com",
        username="claimuser",
        role=UserRole.USER,
        is_active=True,
    )
    user.set_password("StrongPassword123!")
    db_session.add(user)
    await db_session.flush()

    upload = Upload(
        original_filename="claim.mp4",
        stored_filename="claim.mp4",
        mime_type="video/mp4",
        file_size=100,
        checksum="4" * 64,
        status=UploadStatus.UPLOADED,
        user_id=user.id,
    )
    db_session.add(upload)
    await db_session.commit()

    repo = UploadRepository(db_session)
    assert await repo.claim_for_processing(upload.id) is True
    assert await repo.claim_for_processing(upload.id) is False


async def test_auth_rate_limiting_returns_429(test_app) -> None:
    test_app.dependency_overrides[get_settings] = lambda: get_settings().model_copy(
        update={
            "rate_limit_enabled": True,
            "auth_rate_limit_requests": 2,
            "auth_rate_limit_window_seconds": 60,
        }
    )

    async with AsyncClient(
        transport=ASGITransport(app=test_app), base_url="http://testserver"
    ) as ac:
        for _ in range(2):
            resp = await ac.post(
                "/api/v1/auth/login",
                json={"username_or_email": "nobody", "password": "wrongpassword"},
            )
            assert resp.status_code == 401

        limited = await ac.post(
            "/api/v1/auth/login",
            json={"username_or_email": "nobody", "password": "wrongpassword"},
        )
        assert limited.status_code == 429
        assert limited.json()["error"]["code"] == "rate_limit_exceeded"
