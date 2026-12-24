"""Regression tests for FlowMind autonomous maturity improvements.

Covers AI schema validation, Gemini 2.5 thinking-part & finishReason guards,
jittered retries & partial-failure handling, adaptive full-duration keyframe
sampling, exact middle-frame fallback, multimodal agreement/contradiction
accuracy, silent-video handling, enriched exports, atomic retry/step updates,
thumbnail containment, MIME parameter handling, and bounded rate limiting.
"""

from __future__ import annotations

import hashlib
import io
import json
import subprocess
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.rate_limit import InMemoryRateLimiter, _client_key
from app.models.upload import Upload, UploadStatus
from app.models.user import User, UserRole
from app.models.workflow import EvidenceCompleteness, EvidenceType, ReviewStatus, WorkflowStatus
from app.repositories.upload_repository import UploadRepository
from app.repositories.workflow_repository import WorkflowRepository
from app.schemas.workflow_step import WorkflowStepUpdate
from app.services.document_generation_service import (
    DocumentGenerationError,
    GeminiDocumentGenerationService,
)
from app.services.gemini_utils import extract_gemini_text
from app.services.keyframe_service import ExtractedFrame, KeyframeService
from app.services.multimodal_reasoning_service import (
    EvidenceSegment,
    MultimodalReasoningService,
)
from app.services.pipeline_service import PipelineService
from app.services.visual_analysis_service import (
    FrameAnalysis,
    GeminiVisualAnalysisProvider,
    InterfaceElement,
    VisualAction,
    VisualAnalysisResult,
    VisualAnalysisService,
)
from app.utils.export import (
    ExportableResults,
    ExportableStep,
    build_markdown_bundle,
    build_pdf_bundle,
)

# ---------------------------------------------------------------------------
# 1. Gemini utils & structured schema validation
# ---------------------------------------------------------------------------


def test_extract_gemini_text_skips_thought_parts_and_rejects_blocked() -> None:
    body = {
        "candidates": [
            {
                "finishReason": "STOP",
                "content": {
                    "parts": [
                        {"text": "internal reasoning", "thought": True},
                        {"text": '{"ok": true}'},
                    ]
                },
            }
        ]
    }
    assert extract_gemini_text(body) == '{"ok": true}'

    with pytest.raises(ValueError, match="blockReason=SAFETY"):
        extract_gemini_text({"promptFeedback": {"blockReason": "SAFETY"}})

    with pytest.raises(ValueError, match="finishReason=MAX_TOKENS"):
        extract_gemini_text(
            {
                "candidates": [
                    {
                        "finishReason": "MAX_TOKENS",
                        "content": {"parts": [{"text": '{"partial":'}]},
                    }
                ]
            }
        )


def test_vision_provider_strict_bool_bounds_and_schema(tmp_path: Path) -> None:
    frame_file = tmp_path / "f.png"
    frame_file.write_bytes(b"png")

    provider = GeminiVisualAnalysisProvider(
        SimpleNamespace(gemini_api_key="k", gemini_model="gemini-2.5-flash", gemini_timeout=10)
    )
    body = {
        "candidates": [
            {
                "finishReason": "STOP",
                "content": {
                    "parts": [
                        {"text": "thinking...", "thought": True},
                        {
                            "text": json.dumps(
                                {
                                    "application": "VS Code",
                                    "elements": [
                                        {
                                            "type": "button",
                                            "label": "Run",
                                            "x": 0.25,
                                            "y": 1.8,  # out of range -> None
                                            "width": -0.1,  # out of range -> None
                                            "height": 0.1,
                                            "confidence": 1.5,  # clamped -> 1.0
                                        }
                                    ],
                                    "actions": [],
                                    "visible_text": "Run button",
                                    "uncertain": "false",  # must be False, NOT bool("false")==True
                                }
                            )
                        },
                    ]
                },
            }
        ]
    }
    parsed = provider._parse_vision_response(body, 2.0, frame_file)
    assert parsed.error is None
    assert parsed.uncertain is False
    elem = parsed.interface_elements[0]
    assert elem.x == 0.25
    assert elem.y is None
    assert elem.width is None
    assert elem.height == 0.1
    assert elem.confidence == 1.0


def test_visual_service_fails_fast_on_401_and_detects_majority_failure(tmp_path: Path) -> None:
    frame_paths = []
    for i in range(4):
        p = tmp_path / f"f{i}.png"
        p.write_bytes(b"png")
        frame_paths.append(
            ExtractedFrame(
                frame_index=i,
                timestamp_seconds=float(i),
                file_path=p,
                sha256_hash=f"{i+1:064x}",
                phash=f"{(i+1)*11111111:016x}",
            )
        )

    calls = 0

    class _FakeClient401:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, *args, **kwargs):
            nonlocal calls
            calls += 1
            resp = MagicMock()
            resp.status_code = 401
            resp.headers = {}
            resp.text = "Invalid API key"
            return resp

    settings = SimpleNamespace(
        gemini_api_key="bad-key",
        gemini_model="gemini-2.5-flash",
        gemini_timeout=5,
        gemini_vision_max_frames=10,
        gemini_vision_min_interval_seconds=0.0,
        gemini_vision_dedup_hamming_threshold=3,
        gemini_vision_max_failure_ratio=0.5,
    )
    provider = GeminiVisualAnalysisProvider(settings)
    monkey_orig = provider._post_with_retry

    def _patched_post(url, payload):
        return _FakeClient401().post(url, json=payload)

    provider._post_with_retry = _patched_post  # type: ignore[method-assign]
    assert monkey_orig is not None
    result = VisualAnalysisService(provider=provider, settings=settings).analyze_keyframes(
        frame_paths
    )
    assert calls == 1  # failed fast instead of calling 4 times
    assert result.error is not None
    assert "401" in result.error

    # Partial failure > 50% (3/4 fail) must surface as stage error
    seq = 0

    def _mostly_fail(url, payload):
        nonlocal seq
        seq += 1
        resp = MagicMock()
        if seq == 1:
            resp.status_code = 200
            resp.headers = {}
            resp.json.return_value = {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": json.dumps(
                                        {
                                            "application": "App",
                                            "elements": [],
                                            "actions": [],
                                            "visible_text": "OK",
                                            "uncertain": False,
                                        }
                                    )
                                }
                            ]
                        }
                    }
                ]
            }
        else:
            resp.status_code = 503
            resp.headers = {}
            resp.text = "overloaded"
        return resp

    provider._post_with_retry = _mostly_fail  # type: ignore[method-assign]
    partial = VisualAnalysisService(provider=provider, settings=settings).analyze_keyframes(
        frame_paths
    )
    assert partial.failed_frames_count == 3
    assert partial.error is not None
    assert "3/4" in partial.error


def test_visual_service_deduplicates_near_identical_frames(tmp_path: Path) -> None:
    frames = [
        ExtractedFrame(
            frame_index=0,
            timestamp_seconds=0.0,
            file_path=tmp_path / "f0.png",
            sha256_hash="a" * 64,
            phash="1111111111111111",
        ),
        ExtractedFrame(
            frame_index=1,
            timestamp_seconds=1.0,
            file_path=tmp_path / "f1.png",
            sha256_hash="b" * 64,
            phash="1111111111111113",  # Hamming distance = 1 <= threshold 3
        ),
        ExtractedFrame(
            frame_index=2,
            timestamp_seconds=2.0,
            file_path=tmp_path / "f2.png",
            sha256_hash="c" * 64,
            phash="ffffffffffffffff",  # Very different
        ),
    ]
    for f in frames:
        f.file_path.write_bytes(b"png")

    seen_urls: list[str] = []
    settings = SimpleNamespace(
        gemini_api_key="k",
        gemini_model="gemini-2.5-flash",
        gemini_timeout=5,
        gemini_vision_max_frames=10,
        gemini_vision_min_interval_seconds=0.0,
        gemini_vision_dedup_hamming_threshold=3,
    )
    provider = GeminiVisualAnalysisProvider(settings)

    def _ok_post(url, payload):
        seen_urls.append(url)
        resp = MagicMock()
        resp.status_code = 200
        resp.headers = {}
        resp.json.return_value = {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {
                                "text": json.dumps(
                                    {
                                        "application": "App",
                                        "elements": [],
                                        "actions": [],
                                        "visible_text": "Screen",
                                        "uncertain": False,
                                    }
                                )
                            }
                        ]
                    }
                }
            ]
        }
        return resp

    provider._post_with_retry = _ok_post  # type: ignore[method-assign]
    result = VisualAnalysisService(provider=provider, settings=settings).analyze_keyframes(frames)
    assert len(seen_urls) == 2
    assert result.skipped_duplicate_frames == 1
    assert [a.frame_index for a in result.analyses] == [0, 2]


@pytest.mark.asyncio
async def test_document_generation_brace_safety_schema_and_empty_rejection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured_payloads: list[dict] = []

    class _FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, headers=None, json=None):
            captured_payloads.append(json)
            resp = MagicMock()
            resp.status_code = 200
            resp.headers = {}
            resp.json.return_value = {
                "candidates": [
                    {
                        "finishReason": "STOP",
                        "content": {
                            "parts": [
                                {"text": "plan", "thought": True},
                                {
                                    "text": (
                                        '{"documentation":"# Guide","sop":"1. Click",'
                                        '"faq":"- Q? A.","summary":"Summary."}'
                                    )
                                },
                            ]
                        },
                    }
                ]
            }
            return resp

    monkeypatch.setattr(
        "app.services.document_generation_service.httpx.AsyncClient", _FakeAsyncClient
    )
    settings = get_settings().model_copy(update={"gemini_api_key": "test-key"})
    svc = GeminiDocumentGenerationService(settings)

    # Curly braces inside transcript/context must never raise KeyError/ValueError
    docs = await svc.generate(
        "Enter {user_id} into the config field.",
        workflow_context="Step 1: Type {api_key} in Settings.",
    )
    assert docs.documentation == "# Guide"
    gen_cfg = captured_payloads[0]["generationConfig"]
    assert gen_cfg["responseMimeType"] == "application/json"
    assert "responseSchema" in gen_cfg
    assert "Step 1: Type {api_key}" in captured_payloads[0]["contents"][0]["parts"][0]["text"]

    # Empty section value must be rejected loudly
    with pytest.raises(DocumentGenerationError):
        svc._parse_response(
            {
                "candidates": [
                    {
                        "finishReason": "STOP",
                        "content": {
                            "parts": [
                                {
                                    "text": (
                                        '{"documentation":"   ","sop":"1. Step",'
                                        '"faq":"- Q","summary":"S"}'
                                    )
                                }
                            ]
                        },
                    }
                ]
            }
        )


# ---------------------------------------------------------------------------
# 2. Keyframe full-duration sampling & exact fallback mapping
# ---------------------------------------------------------------------------


def test_keyframe_service_adaptive_fps_covers_long_videos() -> None:
    svc = KeyframeService(max_analysis_frames=300)
    # 10-minute video (600s) previously truncated at 150s (2 FPS * 300 frames)
    fps = svc._compute_analysis_fps(600.0)
    assert fps == pytest.approx(0.5, abs=0.01)
    covered_seconds = 300 / fps
    assert covered_seconds >= 600.0


def test_keyframe_service_max_frames_preserves_first_and_last() -> None:
    svc = KeyframeService(max_frames=5, min_frames=1, min_time_between_seconds=0.5)
    frames = [
        {"frame_index": i, "timestamp_seconds": float(i * 10), "phash": f"{i:016x}"}
        for i in range(12)
    ]
    selected = svc._select_final_keyframes(
        significant_indices=list(range(12)),
        ui_change_indices=[],
        analysis_frames=frames,
        duration_seconds=110.0,
    )
    assert len(selected) == 5
    assert selected[0]["timestamp_seconds"] == 0.0
    assert selected[-1]["timestamp_seconds"] == 110.0


# ---------------------------------------------------------------------------
# 3. Multimodal reasoning accuracy fixes
# ---------------------------------------------------------------------------


def test_multimodal_reasoning_element_agreement_and_word_boundaries() -> None:
    svc = MultimodalReasoningService()

    # Audio mentions "Export" button + element label is "Export" (even when visible_text differs)
    agree_res = svc._assess_agreement(
        EvidenceSegment(
            source="audio",
            timestamp_start=0.0,
            timestamp_end=2.0,
            text="Click Export to download the report.",
            confidence=0.95,
        ),
        FrameAnalysis(
            frame_index=0,
            timestamp_seconds=1.0,
            application_id="Dashboard",
            interface_elements=(InterfaceElement(element_type="button", label="Export"),),
            detected_actions=(VisualAction(action_type="click", description="Export button"),),
            visible_text="Quarterly Metrics",
        ),
    )
    assert agree_res == "agree"

    # Transition sentence mentioning both close and open must NOT falsely flag disagreement
    transition_res = svc._assess_agreement(
        EvidenceSegment(
            source="audio",
            timestamp_start=0.0,
            timestamp_end=3.0,
            text="Close the popup dialog and open settings.",
            confidence=0.9,
        ),
        FrameAnalysis(
            frame_index=1,
            timestamp_seconds=1.5,
            application_id="App",
            visible_text="Settings panel",
        ),
    )
    assert transition_res != "disagree"

    # Bare '>' comparison must not be treated as breadcrumb interface location
    loc = svc._derive_interface_location(
        [
            EvidenceSegment(
                source="visual",
                timestamp_start=0.0,
                timestamp_end=1.0,
                text="if x > 0 return true",
            )
        ],
        [],
    )
    assert loc is None

    # Breadcrumb pattern IS accepted
    crumb = svc._derive_interface_location(
        [
            EvidenceSegment(
                source="visual",
                timestamp_start=0.0,
                timestamp_end=1.0,
                text="File > Export > PDF",
            )
        ],
        [],
    )
    assert crumb == "File > Export > PDF"

    # "Go to settings" should not extract bare "Settings" as expected result
    expected = svc._derive_expected_result(
        [
            EvidenceSegment(
                source="audio",
                timestamp_start=0.0,
                timestamp_end=2.0,
                text="Go to settings.",
            )
        ],
        [],
        "explicit_audio",
    )
    assert expected != "Settings"


def test_multimodal_uncertain_visual_forces_review_and_dedups_repeated_visual_actions() -> None:
    svc = MultimodalReasoningService()
    audio = [
        EvidenceSegment(
            source="audio",
            timestamp_start=0.0,
            timestamp_end=2.0,
            text="Click the Save button.",
            confidence=0.95,
        )
    ]
    visuals = (
        FrameAnalysis(
            frame_index=0,
            timestamp_seconds=1.0,
            application_id="Editor",
            interface_elements=(InterfaceElement(element_type="button", label="Save"),),
            detected_actions=(VisualAction(action_type="click", description="Click Save button"),),
            visible_text="Save",
            uncertain=True,
        ),
        FrameAnalysis(
            frame_index=1,
            timestamp_seconds=2.5,
            application_id="Editor",
            interface_elements=(InterfaceElement(element_type="button", label="Save"),),
            detected_actions=(VisualAction(action_type="click", description="Click Save button"),),
            visible_text="Save",
            uncertain=True,
        ),
    )
    result = svc.correlate(audio, visuals)
    assert len(result.workflow_steps) == 1
    step = result.workflow_steps[0]
    assert step.review_required is True
    assert step.confidence_assessment <= 0.68
    assert step.uncertainty_explanation is not None


# ---------------------------------------------------------------------------
# 4. Silent video handling & truthful DB evidence mapping
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_pipeline_handles_silent_video_with_visual_only_workflow(
    db_session: AsyncSession, tmp_path: Path
) -> None:
    # Generate a real 1.5s video-only MP4 with NO audio track
    import asyncio

    video_path = tmp_path / "silent.mp4"
    await asyncio.to_thread(
        subprocess.run,
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=navy:s=160x120:d=1.5",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-an",
            str(video_path),
        ],
        capture_output=True,
        check=True,
        timeout=30,
    )

    user = User(
        id=str(uuid.uuid4()),
        email=f"silent-{uuid.uuid4().hex[:6]}@example.com",
        username=f"silent_{uuid.uuid4().hex[:6]}",
        role=UserRole.USER,
        is_active=True,
    )
    user.set_password("StrongPassword123!")
    db_session.add(user)
    await db_session.flush()

    upload = Upload(
        original_filename="silent_walkthrough.mp4",
        stored_filename="silent.mp4",
        mime_type="video/mp4",
        file_size=video_path.stat().st_size,
        checksum=hashlib.sha256(video_path.read_bytes()).hexdigest(),
        status=UploadStatus.UPLOADED,
        user_id=user.id,
    )
    upload = await UploadRepository(db_session).add(upload)
    await db_session.commit()

    class _FakeVisual:
        def analyze_keyframes(self, frames):
            return VisualAnalysisResult(
                upload_id="",
                total_frames_analyzed=len(frames),
                analyses=(
                    FrameAnalysis(
                        frame_index=0,
                        timestamp_seconds=0.0,
                        application_id="Figma",
                        interface_elements=(
                            InterfaceElement(element_type="button", label="Share"),
                        ),
                        detected_actions=(
                            VisualAction(action_type="click", description="Click Share button"),
                        ),
                        visible_text="Share prototype",
                        uncertain=False,
                    ),
                ),
                processing_time_seconds=0.01,
            )

    class _FakeDocs:
        async def generate(self, transcript: str, *, workflow_context: str | None = None):
            assert workflow_context is not None
            assert "Figma" in workflow_context
            assert "Click Share button" in workflow_context
            return SimpleNamespace(
                documentation="# Figma Share Guide",
                sop="1. Click Share.",
                faq="- Q: How to share? A: Click Share.",
                summary="Silent walkthrough of sharing in Figma.",
            )

    settings = get_settings().model_copy(update={"upload_dir": str(tmp_path)})
    await PipelineService(
        session=db_session,
        settings=settings,
        visual_analysis_service=_FakeVisual(),
        document_service=_FakeDocs(),
    ).process(upload.id)

    persisted = await UploadRepository(db_session).get_by_id(upload.id)
    assert persisted is not None
    assert persisted.status == UploadStatus.COMPLETED
    assert persisted.workflow_id is not None

    wf = await WorkflowRepository(db_session).get_workflow(persisted.workflow_id)
    assert wf is not None
    assert "Figma" in wf.workflow_title
    assert wf.application_context == "Figma"
    steps, _ = await WorkflowRepository(db_session).get_workflow_steps(persisted.workflow_id)
    assert len(steps) == 1
    assert steps[0].evidence_type == EvidenceType.VISUAL
    assert steps[0].evidence_completeness == EvidenceCompleteness.PARTIAL_VISUAL
    assert steps[0].review_required is True


# ---------------------------------------------------------------------------
# 5. Enriched Markdown & PDF exports with Unicode normalization
# ---------------------------------------------------------------------------


def test_exports_include_evidence_uncertainty_and_clean_unicode() -> None:
    results = ExportableResults(
        original_filename="export_demo.mp4",
        workflow_title="Billing — Invoice Export",
        application_context="Admin Portal",
        overview="Export monthly invoices cleanly.",
        overall_review_status="partially_approved",
        evidence_coverage=0.5,
        summary="Shows exporting invoices — fast & reliable.",
        documentation="Open Billing → Invoices.",
        sop="1. Click Export.",
        faq="- **Need admin?** Yes.",
        transcript="Open Billing and click Export.",
        workflow_steps=(
            ExportableStep(
                step_number=1,
                action_title="Click Export → CSV",
                detailed_instructions="Open the “Reports” menu and click ‘Export’…",
                interface_location="Billing > Reports",
                user_action="Click Export button",
                expected_result="CSV downloads ✓",
                start_timestamp=12.5,
                end_timestamp=16.0,
                review_status="approved",
                user_approved=True,
                review_notes="Verified — accurate",
                confidence_assessment=0.92,
                evidence_type="both",
                action_type="corroborated",
                transcript_evidence=("Click Export to download CSV",),
                screenshot_evidence=("frame_2",),
                uncertainty_explanation="Minor UI flicker observed",
                missing_evidence=("No confirmation toast captured",),
                contradictory_evidence=("Audio said PDF, screen showed CSV",),
            ),
        ),
    )

    md = build_markdown_bundle(results)
    assert "Billing — Invoice Export" in md
    assert "Admin Portal" in md
    assert "Evidence Corroboration Coverage:** 50%" in md
    assert "00:12.5 - 00:16.0" in md
    assert "`frame_2`" in md
    assert "Uncertainty Note:** Minor UI flicker observed" in md
    assert "Conflicting Evidence:** Audio said PDF, screen showed CSV" in md
    assert "Missing Evidence:** No confirmation toast captured" in md

    pdf_bytes = build_pdf_bundle(results)
    assert pdf_bytes[:4] == b"%PDF"
    pdf_text = pdf_bytes.decode("latin-1", errors="replace")
    assert "Billing > Reports" in pdf_text
    assert "frame_2" in pdf_text
    assert "Minor UI flicker observed" in pdf_text
    assert "Click Export -> CSV" in pdf_text
    assert "CSV downloads [OK]" in pdf_text


# ---------------------------------------------------------------------------
# 6. Security & atomicity fixes
# ---------------------------------------------------------------------------


def test_rate_limiter_prunes_keys_and_ignores_spoofed_xff() -> None:
    limiter = InMemoryRateLimiter(max_keys=5)
    for i in range(10):
        limiter.check(key=f"auth:10.0.0.{i}", max_requests=5, window_seconds=60)
    assert len(limiter._buckets) <= 5

    fake_req = SimpleNamespace(
        headers={"x-forwarded-for": "1.2.3.4"},
        client=SimpleNamespace(host="9.9.9.9"),
    )
    assert _client_key(fake_req, "auth", trust_proxy_headers=False) == "auth:9.9.9.9"
    assert _client_key(fake_req, "auth", trust_proxy_headers=True) == "auth:1.2.3.4"


@pytest.mark.asyncio
async def test_atomic_retry_thumbnail_containment_and_step_clear(
    test_app: FastAPI,
    client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    tmp_path: Path,
) -> None:
    test_app.dependency_overrides[get_settings] = lambda: get_settings().model_copy(
        update={"upload_dir": str(tmp_path)}
    )

    # 1. MIME parameter accepted (video/mp4; codecs=avc1)
    res = await client.post(
        "/api/v1/uploads",
        files={"file": ("codecs.mp4", io.BytesIO(b"fake"), "video/mp4; codecs=avc1")},
    )
    assert res.status_code == 201
    upload_id = uuid.UUID(res.json()["upload_id"])

    # 2. Thumbnail path outside upload_dir/thumbnails is rejected (defense-in-depth)
    secret_file = tmp_path / "outside.jpg"
    secret_file.write_bytes(b"secret")
    upload = await UploadRepository(db_session).get_by_id(upload_id)
    assert upload is not None
    upload.thumbnail_path = str(secret_file)
    upload.status = UploadStatus.FAILED
    await db_session.commit()

    thumb_res = await client.get(f"/api/v1/uploads/{upload_id}/thumbnail")
    assert thumb_res.status_code == 404

    # 3. Atomic retry succeeds once and rejects second immediate reset while UPLOADED
    repo = UploadRepository(db_session)
    assert await repo.reset_for_retry(upload_id, user_id=test_user.id) is True
    assert await repo.reset_for_retry(upload_id, user_id=test_user.id) is False

    # 4. Atomic step update supports explicit null clearing and updates workflow status
    wf_repo = WorkflowRepository(db_session)
    wf = await wf_repo.create_workflow(title="Atomic Edit WF", user_id=test_user.id)
    step = await wf_repo.add_step(
        workflow_id=wf.workflow_id,
        step_data={
            "step_id": "s1",
            "step_number": 1,
            "action_title": "Original",
            "interface_location": "Old Menu",
            "review_status": ReviewStatus.APPROVED,
            "user_approved": True,
            "review_required": False,
        },
    )
    upload.workflow_id = wf.workflow_id
    await db_session.commit()

    put_res = await client.put(
        f"/api/v1/uploads/{upload_id}/workflow/{step.step_id}",
        json=WorkflowStepUpdate(action_title="Updated", interface_location=None).model_dump(
            exclude_unset=True
        ),
    )
    assert put_res.status_code == 200
    body = put_res.json()
    assert body["action_title"] == "Updated"
    assert body["interface_location"] is None
    assert body["review_status"] == "edited"
    assert body["review_required"] is True

    wf_after = await wf_repo.get_workflow(wf.workflow_id)
    assert wf_after is not None
    assert wf_after.status == WorkflowStatus.PARTIALLY_APPROVED


@pytest.mark.asyncio
async def test_invalid_explicit_api_key_fails_closed_even_with_bearer(
    test_app: FastAPI,
    auth_headers: dict[str, str],
) -> None:
    headers = {**auth_headers, "X-API-Key": "fm_invalid_key"}
    async with AsyncClient(
        transport=ASGITransport(app=test_app),
        base_url="http://testserver",
        headers=headers,
    ) as ac:
        res = await ac.get("/api/v1/auth/me")
    assert res.status_code == 401
