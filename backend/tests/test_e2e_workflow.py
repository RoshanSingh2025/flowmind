"""End-to-end integration test covering the complete FlowMind workflow:

MP4 upload -> FFmpeg metadata/thumbnail/keyframes/audio -> Whisper transcription (mocked model)
-> Gemini visual analysis (mocked HTTP) -> multimodal reasoning -> workflow generation
-> evidence association -> documentation generation (mocked HTTP) -> human review (edit/approve)
-> Markdown & PDF export.
"""

from __future__ import annotations

import io
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from app.core.config import get_settings

pytestmark = pytest.mark.asyncio


def _generate_real_test_mp4(path: Path) -> bytes:
    """Create a 2-second MP4 with a visual transition and audio track via FFmpeg."""
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=2",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=160x120:d=1",
            "-f",
            "lavfi",
            "-i",
            "color=c=red:s=160x120:d=1",
            "-filter_complex",
            "[1:v][2:v]concat=n=2:v=1:a=0[v]",
            "-map",
            "[v]",
            "-map",
            "0:a",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(path),
        ],
        capture_output=True,
        check=True,
        timeout=30,
    )
    return path.read_bytes()


async def test_complete_end_to_end_pipeline_and_review_export(
    test_app: FastAPI,
    client: AsyncClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)

    # Ensure GEMINI_API_KEY is present for PipelineService without hitting real Gemini APIs
    test_app.dependency_overrides[get_settings] = lambda: get_settings().model_copy(
        update={
            "environment": "test",
            "gemini_api_key": "test-mock-gemini-key",
            "upload_dir": str(tmp_path / "storage" / "uploads"),
        }
    )

    # 1. Generate a genuine MP4 with audio + visual transition
    mp4_path = tmp_path / "e2e_input.mp4"
    mp4_bytes = _generate_real_test_mp4(mp4_path)

    # 2. Mock faster-whisper WhisperModel to avoid downloading model weights
    fake_segments = [
        SimpleNamespace(
            text="Click the start button to open settings",
            start=0.0,
            end=1.0,
            avg_logprob=-0.1,
        ),
        SimpleNamespace(
            text="Save the configuration changes",
            start=1.0,
            end=2.0,
            avg_logprob=-0.12,
        ),
    ]
    fake_info = SimpleNamespace(language="en", language_probability=0.98)

    class FakeWhisperModel:
        def __init__(self, *args, **kwargs) -> None:
            pass

        def transcribe(self, audio_path: str):
            assert Path(audio_path).exists()
            return iter(fake_segments), fake_info

    import sys
    import types

    fake_fw = types.ModuleType("faster_whisper")
    fake_fw.WhisperModel = FakeWhisperModel  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "faster_whisper", fake_fw)

    # 3. Mock Gemini Vision (sync httpx.Client.post) and Gemini Docs (async httpx.AsyncClient.post)
    vision_response = MagicMock()
    vision_response.status_code = 200
    vision_response.json.return_value = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {
                            "text": json.dumps(
                                {
                                    "application": "FlowMind Demo App",
                                    "elements": [
                                        {
                                            "type": "button",
                                            "label": "Start",
                                            "x": 0.2,
                                            "y": 0.3,
                                            "width": 0.2,
                                            "height": 0.1,
                                            "confidence": 0.95,
                                        }
                                    ],
                                    "actions": [
                                        {
                                            "type": "click",
                                            "target_element_type": "button",
                                            "description": "Click the start button",
                                            "confidence": 0.92,
                                        }
                                    ],
                                    "visible_text": "Click start button settings save",
                                    "uncertain": False,
                                }
                            )
                        }
                    ]
                }
            }
        ]
    }

    docs_response = MagicMock()
    docs_response.status_code = 200
    docs_response.json.return_value = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {
                            "text": json.dumps(
                                {
                                    "documentation": (
                                        "# FlowMind Demo Guide\n\nClick Start then Save."
                                    ),
                                    "sop": "1. Click the start button.\n2. Save changes.",
                                    "faq": "- **How to start?** Click the start button.",
                                    "summary": (
                                        "Demonstrates opening settings and saving configuration."
                                    ),
                                }
                            )
                        }
                    ]
                }
            }
        ]
    }

    from app.services.document_generation_service import GeminiDocumentGenerationService
    from app.services.visual_analysis_service import GeminiVisualAnalysisProvider

    monkeypatch.setattr(
        GeminiVisualAnalysisProvider,
        "_post_with_retry",
        lambda self, url, payload: vision_response,
    )

    async def fake_doc_post(self, url: str, payload: dict):
        return docs_response

    monkeypatch.setattr(GeminiDocumentGenerationService, "_post_with_retry", fake_doc_post)

    # 4. Upload MP4 -> triggers FFprobe, thumbnail, and background pipeline
    upload_res = await client.post(
        "/api/v1/uploads",
        files={"file": ("workflow_demo.mp4", io.BytesIO(mp4_bytes), "video/mp4")},
    )
    assert upload_res.status_code == 201
    upload_id = upload_res.json()["upload_id"]

    # 5. Verify upload metadata & completion
    status_res = await client.get(f"/api/v1/uploads/{upload_id}")
    assert status_res.status_code == 200
    upload_data = status_res.json()
    assert upload_data["status"] == "completed"
    assert upload_data["duration"] is not None
    assert upload_data["thumbnail_path"] is not None

    # 6. Verify Results endpoint (transcript, docs, workflow steps, evidence)
    results_res = await client.get(f"/api/v1/uploads/{upload_id}/results")
    assert results_res.status_code == 200
    results = results_res.json()
    assert results["status"] == "completed"
    assert "Click the start button" in results["transcript"]
    assert "FlowMind Demo Guide" in results["documentation"]
    assert "Click the start button" in results["sop"]
    assert results["workflow_id"] is not None
    assert len(results["workflow_steps"]) >= 1
    assert len(results["transcription_segments"]) == 2
    assert len(results["frames"]) >= 1
    first_frame = results["frames"][0]
    assert first_frame["url"] == f"/api/v1/uploads/{upload_id}/frames/{first_frame['frame_index']}"

    # Fetch persisted frame image via authenticated endpoint
    frame_res = await client.get(first_frame["url"])
    assert frame_res.status_code == 200
    assert frame_res.headers["content-type"] == "image/png"
    assert frame_res.content.startswith(b"\x89PNG")

    # 7. Verify Workflow endpoint & evidence association
    workflow_res = await client.get(f"/api/v1/uploads/{upload_id}/workflow")
    assert workflow_res.status_code == 200
    workflow = workflow_res.json()
    assert len(workflow["steps"]) >= 1
    first_step = workflow["steps"][0]
    assert len(first_step["transcript_evidence"]) >= 1
    assert len(first_step["screenshot_evidence"]) >= 1
    assert first_step["screenshot_evidence"][0].startswith("frame_")
    assert first_step["review_status"] == "pending"

    # 8. Human review: edit step, then approve all steps
    step_id = first_step["step_id"]
    edit_res = await client.put(
        f"/api/v1/uploads/{upload_id}/workflow/{step_id}",
        json={"action_title": "Open Settings via Start Button"},
    )
    assert edit_res.status_code == 200
    assert edit_res.json()["action_title"] == "Open Settings via Start Button"

    for step in workflow["steps"]:
        approve_res = await client.put(
            f"/api/v1/uploads/{upload_id}/workflow/{step['step_id']}/approve",
            json={"approved": True, "review_notes": "Verified against video"},
        )
        assert approve_res.status_code == 200
        assert approve_res.json()["review_status"] == "approved"
        assert approve_res.json()["user_approved"] is True

    updated_workflow = (await client.get(f"/api/v1/uploads/{upload_id}/workflow")).json()
    assert updated_workflow["overall_review_status"] == "fully_approved"

    # 9. Markdown & PDF export reflect user edits and approval state
    md_res = await client.get(f"/api/v1/uploads/{upload_id}/export/markdown")
    assert md_res.status_code == 200
    assert md_res.headers["content-type"].startswith("text/markdown")
    assert "# workflow_demo.mp4" in md_res.text
    assert "## Documentation" in md_res.text
    assert "## Standard Operating Procedure" in md_res.text
    assert "## Reviewed Workflow Steps" in md_res.text
    assert "Open Settings via Start Button" in md_res.text
    assert "fully_approved" in md_res.text
    assert "Verified against video" in md_res.text
    assert "## Full Transcript" in md_res.text

    pdf_res = await client.get(f"/api/v1/uploads/{upload_id}/export/pdf")
    assert pdf_res.status_code == 200
    assert pdf_res.headers["content-type"] == "application/pdf"
    assert b"Open Settings via Start Button" in pdf_res.content
    assert b"fully_approved" in pdf_res.content
    assert pdf_res.content[:4] == b"%PDF"
    assert len(pdf_res.content) > 500
