"""Regression tests for workflow generation quality across transcription, visual analysis,
multimodal correlation, quality evaluation, and pipeline persistence.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.evaluation.workflow_quality_evaluator import EvaluationDimension, WorkflowQualityEvaluator
from app.models.upload import Upload, UploadStatus
from app.models.user import User, UserRole
from app.models.workflow import ActionType
from app.repositories.upload_repository import UploadRepository
from app.repositories.workflow_repository import WorkflowRepository
from app.services.document_generation_service import GeneratedDocuments
from app.services.keyframe_service import ExtractedFrame, KeyframeExtractionResult
from app.services.multimodal_reasoning_service import (
    ACTION_EXPLICIT_AUDIO,
    EvidenceSegment,
    MultimodalReasoningService,
)
from app.services.pipeline_service import PipelineService
from app.services.transcription_service import (
    FasterWhisperTranscriptionService,
    TranscriptionResult,
    TranscriptSegment,
)
from app.services.visual_analysis_service import (
    FrameAnalysis,
    GeminiVisualAnalysisProvider,
    InterfaceElement,
    VisualAction,
    VisualAnalysisResult,
    VisualAnalysisService,
)

# ---------------------------------------------------------------------------
# 1. Whisper transcription cleanup & decoding guards
# ---------------------------------------------------------------------------


def test_whisper_filters_loops_silence_and_foreign_hallucinations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    audio_file = tmp_path / "sample.wav"
    audio_file.write_bytes(b"RIFF")

    captured_kwargs: dict = {}

    class _RealisticWhisperModel:
        def transcribe(
            self,
            audio_path: str,
            *,
            vad_filter: bool = False,
            condition_on_previous_text: bool = True,
            compression_ratio_threshold: float = 2.4,
            no_speech_threshold: float = 0.6,
            language: str | None = None,
        ):
            captured_kwargs.update(
                {
                    "vad_filter": vad_filter,
                    "condition_on_previous_text": condition_on_previous_text,
                    "compression_ratio_threshold": compression_ratio_threshold,
                    "no_speech_threshold": no_speech_threshold,
                    "language": language,
                }
            )
            raw_segments = [
                # Silence hallucination
                SimpleNamespace(
                    text="Thank you for watching.",
                    start=0.0,
                    end=1.0,
                    avg_logprob=-0.8,
                    no_speech_prob=0.95,
                    compression_ratio=1.1,
                ),
                # Internal decoding loop hallucination
                SimpleNamespace(
                    text="click save click save click save click save",
                    start=1.0,
                    end=3.0,
                    avg_logprob=-0.2,
                    no_speech_prob=0.1,
                    compression_ratio=2.9,
                ),
                # Real English action #1
                SimpleNamespace(
                    text="Click the Start button",
                    start=3.2,
                    end=5.0,
                    avg_logprob=-0.1,
                    no_speech_prob=0.02,
                    compression_ratio=1.2,
                ),
                # Immediate Whisper boundary repeat (should collapse)
                SimpleNamespace(
                    text="Click the Start button",
                    start=4.9,
                    end=6.0,
                    avg_logprob=-0.15,
                    no_speech_prob=0.02,
                    compression_ratio=1.2,
                ),
                # Stray foreign hallucination on English audio
                SimpleNamespace(
                    text="တစ်ခါက အလွန်သေးငယ်တဲ့",
                    start=6.1,
                    end=7.5,
                    avg_logprob=-0.5,
                    no_speech_prob=0.3,
                    compression_ratio=1.3,
                ),
                # Legitimate repeated user action later in the workflow (must be kept!)
                SimpleNamespace(
                    text="Click the Start button",
                    start=15.0,
                    end=17.0,
                    avg_logprob=-0.1,
                    no_speech_prob=0.02,
                    compression_ratio=1.2,
                ),
            ]
            info = SimpleNamespace(language="en", language_probability=0.96)
            return iter(raw_segments), info

    settings = get_settings()
    svc = FasterWhisperTranscriptionService(settings)
    svc._model = _RealisticWhisperModel()

    result = svc._transcribe_sync(audio_file)

    assert captured_kwargs["vad_filter"] is True
    assert captured_kwargs["condition_on_previous_text"] is False
    texts = [s.text for s in result.segments]
    assert texts == ["Click the Start button", "Click the Start button"]
    assert result.segments[0].start == 3.2
    assert result.segments[1].start == 15.0


def test_whisper_vad_runtime_error_falls_back_cleanly(tmp_path: Path) -> None:
    audio_file = tmp_path / "vad_fallback.wav"
    audio_file.write_bytes(b"RIFF")

    calls: list[bool] = []

    class _VadFailingWhisper:
        def transcribe(self, audio_path: str, *, vad_filter: bool = False):
            calls.append(vad_filter)
            if vad_filter:
                raise RuntimeError("silero onnx asset unavailable")
            return (
                iter(
                    [
                        SimpleNamespace(
                            text="Open settings menu", start=0.0, end=2.0, avg_logprob=-0.1
                        )
                    ]
                ),
                SimpleNamespace(language="en", language_probability=0.99),
            )

    svc = FasterWhisperTranscriptionService(get_settings())
    svc._model = _VadFailingWhisper()

    result = svc._transcribe_sync(audio_file)
    assert calls == [True, False]
    assert result.text == "Open settings menu"


def test_whisper_preserves_genuine_non_english_audio(tmp_path: Path) -> None:
    audio_file = tmp_path / "burmese.wav"
    audio_file.write_bytes(b"RIFF")

    class _BurmeseWhisper:
        def transcribe(self, audio_path: str):
            return (
                iter([SimpleNamespace(text="ဒါကို နှိပ်ပါ", start=0.0, end=2.0, avg_logprob=-0.1)]),
                SimpleNamespace(language="my", language_probability=0.92),
            )

    svc = FasterWhisperTranscriptionService(get_settings())
    svc._model = _BurmeseWhisper()

    result = svc._transcribe_sync(audio_file)
    assert result.language == "my"
    assert result.text == "ဒါကို နှိပ်ပါ"


# ---------------------------------------------------------------------------
# 2. Gemini vision JSON enforcement, 503 retries & frame sampling budget
# ---------------------------------------------------------------------------


def test_visual_analysis_enforces_json_mime_and_retries_503_with_retry_after(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    frame_file = tmp_path / "frame.png"
    frame_file.write_bytes(b"png-bytes")

    seen_payloads: list[dict] = []
    sleeps: list[float] = []
    attempts = 0

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, headers=None, json=None):
            nonlocal attempts
            attempts += 1
            seen_payloads.append(json)
            resp = MagicMock()
            if attempts < 3:
                resp.status_code = 503
                resp.headers = {"Retry-After": "1.5"}
                resp.text = "Service Unavailable"
                return resp
            resp.status_code = 200
            resp.headers = {}
            resp.json.return_value = {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": (
                                        "```json\n"
                                        '{"application":"Chrome","elements":[{"type":"button",'
                                        '"label":"Save","confidence":0.95}],'
                                        '"actions":[],"visible_text":"Subtitle text",'
                                        '"uncertain":true}\n'
                                        "```"
                                    )
                                }
                            ]
                        }
                    }
                ]
            }
            return resp

    monkeypatch.setattr("app.services.visual_analysis_service.httpx.Client", _FakeClient)
    monkeypatch.setattr("app.services.visual_analysis_service.time.sleep", sleeps.append)

    provider = GeminiVisualAnalysisProvider(
        SimpleNamespace(gemini_api_key="key", gemini_model="gemini-2.5-flash", gemini_timeout=10)
    )
    analysis = provider.analyze_frame(frame_file, 4.0)

    assert attempts == 3
    assert sleeps[0] == 1.5
    assert 1.6 <= sleeps[1] <= 2.4
    assert seen_payloads[0]["generationConfig"]["responseMimeType"] == "application/json"
    assert "responseSchema" in seen_payloads[0]["generationConfig"]
    assert analysis.error is None
    assert analysis.application_id == "Chrome"
    assert analysis.uncertain is True
    assert analysis.detected_actions == ()
    assert analysis.interface_elements[0].label == "Save"


def test_visual_analysis_handles_malformed_json_safely(tmp_path: Path) -> None:
    provider = GeminiVisualAnalysisProvider(
        SimpleNamespace(gemini_api_key="key", gemini_model="gemini-2.5-flash", gemini_timeout=10)
    )
    bad = provider._parse_vision_response(
        {"candidates": [{"content": {"parts": [{"text": '["not","an","object"]'}]}}]},
        3.0,
        tmp_path / "f.png",
    )
    assert bad.error is not None
    assert bad.uncertain is True


def test_visual_analysis_service_caps_frames_and_preserves_frame_indices(tmp_path: Path) -> None:
    class _CountingProvider:
        def analyze_frame(self, frame_path: Path, timestamp_seconds: float) -> FrameAnalysis:
            return FrameAnalysis(
                frame_index=0,
                timestamp_seconds=timestamp_seconds,
                application_id="Demo",
                detected_actions=(VisualAction(action_type="click", description="Click Next"),),
            )

    frames = [
        ExtractedFrame(
            frame_index=i,
            timestamp_seconds=float(i * 5),
            file_path=tmp_path / f"frame_{i}.png",
            sha256_hash="0" * 64,
            phash="0" * 16,
        )
        for i in range(45)
    ]
    svc = VisualAnalysisService(
        provider=_CountingProvider(),
        settings=SimpleNamespace(
            gemini_vision_max_frames=10, gemini_vision_min_interval_seconds=0.0
        ),
    )
    result = svc.analyze_keyframes(frames)
    assert result.total_frames_analyzed == 10
    assert result.analyses[0].frame_index == 0
    assert result.analyses[-1].frame_index == 44


# ---------------------------------------------------------------------------
# 3. Multimodal reasoning: realistic 5-min test & elimination of generic text
# ---------------------------------------------------------------------------


def test_reasoning_eliminates_generic_placeholders_repeats_and_foreign_subtitles() -> None:
    svc = MultimodalReasoningService()

    # Reproduce the fragmented English narration + multi-frame visual OCR with Burmese subtitles
    audio_segments = [
        EvidenceSegment(
            source="audio",
            timestamp_start=0.0,
            timestamp_end=7.92,
            text=(
                "Once there lived a boy in a very small village, his name was Kabir. "
                "He was poor, so poor that"
            ),
            confidence=0.91,
        ),
        EvidenceSegment(
            source="audio",
            timestamp_start=7.92,
            timestamp_end=14.24,
            text=(
                "most days his pockets were completely empty. His shoes had holes, "
                "his school bag was torn,"
            ),
            confidence=0.91,
        ),
        EvidenceSegment(
            source="audio",
            timestamp_start=14.96,
            timestamp_end=21.68,
            text=(
                "and sometimes he went to bed hungry. But there was one thing "
                "inside Kabir that nobody could see."
            ),
            confidence=0.91,
        ),
        EvidenceSegment(
            source="audio",
            timestamp_start=25.0,
            timestamp_end=28.0,
            text="Click the Save button to store your progress.",
            confidence=0.95,
        ),
        EvidenceSegment(
            source="audio",
            timestamp_start=40.0,
            timestamp_end=43.0,
            text="Click the Save button to confirm final settings.",
            confidence=0.95,
        ),
    ]

    visual_analyses = (
        FrameAnalysis(
            frame_index=0,
            timestamp_seconds=0.5,
            application_id="unknown",
            interface_elements=(),
            detected_actions=(),
            visible_text="တစ်ခါက အလွန်သေးငယ်တဲ့ ရွာလေးတစ်ရွာမှာ once the",
            uncertain=True,
        ),
        FrameAnalysis(
            frame_index=1,
            timestamp_seconds=2.5,
            application_id="unknown",
            interface_elements=(),
            detected_actions=(),
            visible_text="နေ့တိုင်းလိုလို ဘာမှမရှိဘဲ",
            uncertain=True,
        ),
        FrameAnalysis(
            frame_index=2,
            timestamp_seconds=10.0,
            application_id="unknown",
            interface_elements=(),
            detected_actions=(),
            visible_text="အပေါက်တွေနဲ့",
            uncertain=True,
        ),
        FrameAnalysis(
            frame_index=10,
            timestamp_seconds=26.0,
            application_id="EditorApp",
            interface_elements=(InterfaceElement(element_type="button", label="Save"),),
            detected_actions=(VisualAction(action_type="click", description="Click Save button"),),
            visible_text="Save button progress",
            uncertain=False,
        ),
        FrameAnalysis(
            frame_index=15,
            timestamp_seconds=41.0,
            application_id="EditorApp",
            interface_elements=(InterfaceElement(element_type="button", label="Save"),),
            detected_actions=(VisualAction(action_type="click", description="Click Save button"),),
            visible_text="Save final settings",
            uncertain=False,
        ),
    )

    result = svc.correlate(audio_segments, visual_analyses)
    steps = result.workflow_steps

    # Merge fragmented first sentence (3 mid-clause segments) into fewer steps,
    # while keeping the two legitimate repeated Click Save actions at t=25s and t=40s distinct.
    assert len(steps) < len(audio_segments)
    save_steps = [s for s in steps if "save" in s.action_title.lower()]
    assert len(save_steps) == 2

    # Never emit invalid 'both', generic placeholders, duplicates, or Burmese leaks
    valid_action_types = {
        "explicit_audio",
        "explicit_visual",
        "corroborated",
        "inferred",
        "uncertain",
        "contradictory",
    }
    for step in steps:
        assert step.action_type in valid_action_types
        assert step.action_title.lower() not in {
            "perform workflow step",
            "follow audio instruction",
            "interface interaction",
            "inferred action",
        }
        assert step.expected_result.lower() not in {"action performed", "instruction followed"}
        assert step.user_action.lower() not in {"perform action", "follow spoken instruction"}
        # Zero duplicate snippets inside transcript_evidence
        assert len(step.transcript_evidence) == len(set(step.transcript_evidence))
        # Zero Myanmar script leaked into synthesized English step fields
        for text_field in (
            step.action_title,
            step.detailed_instructions,
            step.interface_location or "",
            step.user_action,
            step.expected_result,
        ):
            assert not re.search(r"[\u1000-\u109F]", text_field)

    # First step has audio + OCR-only uncertain visuals -> explicit_audio & review_required
    assert steps[0].action_type == ACTION_EXPLICIT_AUDIO
    assert steps[0].review_required is True
    assert steps[0].uncertainty_explanation is not None

    # Matched evidence never inflates by cloning audio onto extra visual-only frames
    audio_matched_entries = [m for m in result.matched_evidence if m.audio_segment is not None]
    assert len(audio_matched_entries) == len(audio_segments)


# ---------------------------------------------------------------------------
# 4. Quality evaluator & pipeline integration
# ---------------------------------------------------------------------------


def test_quality_evaluator_flags_generic_fields_script_mismatch_and_invalid_frames() -> None:
    evaluator = WorkflowQualityEvaluator(
        expected_language="en",
        valid_frame_indices={0, 1},
    )
    steps = [
        {
            "step_id": "s1",
            "step_number": 1,
            "action_title": "Perform workflow step",
            "detailed_instructions": "Audio instruction: ''",
            "interface_location": "တစ်ခါက ရွာလေးတစ်ရွာ",
            "expected_result": "Action performed",
            "evidence_type": "both",
            "evidence_completeness": "complete",
            "action_type": "corroborated",
            "screenshot_evidence": ["frame_99"],
            "confidence_assessment": 0.9,
            "start_timestamp": 1.0,
        },
        {
            "step_id": "s2",
            "step_number": 2,
            "action_title": "Perform workflow step",
            "detailed_instructions": "Audio instruction: ''",
            "expected_result": "Action performed",
            "evidence_type": "visual",
            "evidence_completeness": "partial_visual",
            "action_type": "explicit_visual",
            "screenshot_evidence": [],
            "confidence_assessment": 0.8,
            "start_timestamp": 6.0,
        },
    ]

    result = evaluator.evaluate(steps)
    issues_joined = "\n".join(result.issues)
    assert "generic or empty action title" in issues_joined
    assert "empty or non-actionable description" in issues_joined
    assert "generic or missing expected outcome" in issues_joined
    assert "missing from extracted keyframes" in issues_joined
    assert "unexpected non-Latin script" in issues_joined
    assert "lacks screenshot_evidence" in issues_joined
    assert result.dimension_scores[EvaluationDimension.DUPLICATE_DETECTION] < 1.0


def test_quality_evaluator_allows_legitimate_repeated_actions() -> None:
    evaluator = WorkflowQualityEvaluator(expected_language="en", valid_frame_indices={0, 4})
    steps = [
        {
            "step_id": "step_001",
            "step_number": 1,
            "action_title": "Click Save button",
            "detailed_instructions": "Click Save on the general settings tab",
            "expected_result": "General settings saved",
            "transcript_evidence": ["Click Save on the general settings tab"],
            "screenshot_evidence": ["frame_0"],
            "evidence_type": "both",
            "evidence_completeness": "complete",
            "action_type": "corroborated",
            "confidence_assessment": 0.9,
            "start_timestamp": 2.0,
        },
        {
            "step_id": "step_002",
            "step_number": 2,
            "action_title": "Click Save button",
            "detailed_instructions": "Click Save on the permissions tab",
            "expected_result": "Permissions updated",
            "transcript_evidence": ["Click Save on the permissions tab"],
            "screenshot_evidence": ["frame_4"],
            "evidence_type": "both",
            "evidence_completeness": "complete",
            "action_type": "corroborated",
            "confidence_assessment": 0.9,
            "start_timestamp": 18.0,
        },
    ]

    result = evaluator.evaluate(steps)
    assert result.dimension_scores[EvaluationDimension.DUPLICATE_DETECTION] == 1.0


@pytest.mark.asyncio
async def test_pipeline_preserves_step_quality_and_valid_frame_refs(
    db_session: AsyncSession, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _noop_extract_audio(video_path: Path, output_path: Path) -> None:
        return None

    monkeypatch.setattr("app.services.pipeline_service.extract_audio", _noop_extract_audio)

    user = User(
        id=str(uuid.uuid4()),
        email=f"quality-{uuid.uuid4()}@example.com",
        username=f"quality_{uuid.uuid4().hex[:8]}",
        role=UserRole.USER,
        is_active=True,
    )
    user.set_password("StrongPassword123!")
    db_session.add(user)
    await db_session.flush()

    upload = Upload(
        original_filename="five_min_sample.mp4",
        stored_filename=f"{uuid.uuid4()}.mp4",
        mime_type="video/mp4",
        file_size=2048,
        checksum=hashlib.sha256(b"demo").hexdigest(),
        status=UploadStatus.UPLOADED,
        user_id=user.id,
    )
    upload = await UploadRepository(db_session).add(upload)
    await db_session.commit()

    settings = get_settings().model_copy(update={"upload_dir": str(tmp_path)})
    (tmp_path / upload.stored_filename).write_bytes(b"mp4-content")

    kf_dir = tmp_path / "src_frames"
    kf_dir.mkdir()
    frame_0 = kf_dir / "frame_0.png"
    frame_0.write_bytes(b"\x89PNG\r\n\x1a\n")

    class _KF:
        def extract_keyframes(
            self, video_path: Path, upload_id: str = ""
        ) -> KeyframeExtractionResult:
            return KeyframeExtractionResult(
                upload_id=upload_id,
                total_frames_analyzed=1,
                frames_extracted=[
                    ExtractedFrame(
                        frame_index=0,
                        timestamp_seconds=1.0,
                        file_path=frame_0,
                        sha256_hash="0" * 64,
                        phash="0" * 16,
                    )
                ],
                total_duration_seconds=10.0,
                processing_time_seconds=0.01,
            )

    class _VA:
        def analyze_keyframes(self, frames: list[ExtractedFrame]) -> VisualAnalysisResult:
            return VisualAnalysisResult(
                upload_id="",
                total_frames_analyzed=1,
                analyses=(
                    FrameAnalysis(
                        frame_index=0,
                        timestamp_seconds=1.0,
                        application_id="AppDashboard",
                        interface_elements=(
                            InterfaceElement(element_type="button", label="Export"),
                        ),
                        detected_actions=(
                            VisualAction(action_type="click", description="Click Export button"),
                        ),
                        visible_text="တစ်ခါက Export",
                        uncertain=False,
                    ),
                ),
                processing_time_seconds=0.01,
            )

    class _TS:
        async def transcribe(self, audio_path: Path) -> TranscriptionResult:
            return TranscriptionResult(
                text="Click Export to download the PDF report.",
                segments=(
                    TranscriptSegment(
                        text="Click Export to download the PDF report.",
                        start=0.5,
                        end=3.5,
                        confidence=0.95,
                    ),
                ),
                language="en",
                language_probability=0.99,
            )

    class _Doc:
        async def generate(self, transcript: str) -> GeneratedDocuments:
            return GeneratedDocuments(
                documentation="# Docs", sop="# SOP", faq="# FAQ", summary="# Summary"
            )

    service = PipelineService(
        session=db_session,
        settings=settings,
        keyframe_service=_KF(),
        visual_analysis_service=_VA(),
        transcription_service=_TS(),
        document_service=_Doc(),
    )
    await service.process(upload.id)

    persisted = await UploadRepository(db_session).get_by_id(upload.id)
    assert persisted is not None
    assert persisted.status == UploadStatus.COMPLETED
    assert persisted.workflow_id is not None

    steps, total = await WorkflowRepository(db_session).get_workflow_steps(persisted.workflow_id)
    assert total == 1
    step = steps[0]
    assert step.action_type == ActionType.CORROBORATED
    assert step.action_title.lower() != "perform workflow step"
    assert step.expected_result != "Action performed"
    assert not re.search(r"[\u1000-\u109F]", step.interface_location or "")
    assert json.loads(step.screenshot_evidence) == ["frame_0"]
