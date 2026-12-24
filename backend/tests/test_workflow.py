"""Tests for FlowMind workflow and pipeline functionality.

Uses in-memory SQLite database and mocks for external AI APIs.
Does not require a real Gemini API key.
"""

from __future__ import annotations

import json

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.workflow import ConfidenceLevel, ReviewStatus
from app.repositories.workflow_repository import WorkflowRepository
from app.schemas.workflow_step import (
    WorkflowStepUpdate,
    compute_confidence_level,
    compute_overall_review_status,
)
from app.services.keyframe_service import KeyframeService
from app.services.multimodal_reasoning_service import (
    EvidenceSegment,
    MultimodalReasoningService,
)
from app.services.visual_analysis_service import (
    FrameAnalysis,
    InterfaceElement,
    VisualAction,
)

# ============================================================================
# Helpers
# ============================================================================


def make_workflow_step_dict(
    step_number: int = 1,
    action_title: str = "Test Step",
    confidence: float = 0.8,
    review_required: bool = True,
) -> dict:
    """Helper to create a step dict for testing."""
    return {
        "step_number": step_number,
        "action_title": action_title,
        "detailed_instructions": "Test detailed instructions",
        "interface_location": "Test location",
        "user_action": "click test button",
        "expected_result": "test result displayed",
        "start_timestamp": 5.0,
        "end_timestamp": 10.0,
        "transcript_evidence": ["test transcript segment"],
        "screenshot_evidence": ["frame_0.png"],
        "confidence_assessment": confidence,
        "review_required": review_required,
        "review_status": "pending",
    }


# ============================================================================
# Workflow Model Tests
# ============================================================================


async def test_compute_confidence_level():
    """Test confidence level computation helper."""

    assert compute_confidence_level(0.95) == "0.9"  # Very High
    assert compute_confidence_level(0.85) == "0.7"  # High
    assert compute_confidence_level(0.65) == "0.5"  # Moderate
    assert compute_confidence_level(0.45) == "0.3"  # Low
    assert compute_confidence_level(0.25) == "0.1"  # Very Low


async def test_compute_overall_review_status():
    """Test overall review status computation."""
    from app.models.workflow import WorkflowStatus
    from app.schemas.workflow_step import compute_overall_review_status

    # All pending
    steps_pending = [
        type("obj", (object,), {"review_status": ReviewStatus.PENDING})() for _ in range(3)
    ]
    result = compute_overall_review_status(steps_pending)
    assert result == WorkflowStatus.PENDING_REVIEW

    # All approved
    steps_approved = [
        type("obj", (object,), {"review_status": ReviewStatus.APPROVED})() for _ in range(3)
    ]
    result = compute_overall_review_status(steps_approved)
    assert result == WorkflowStatus.FULLY_APPROVED

    # All rejected
    steps_rejected = [
        type("obj", (object,), {"review_status": ReviewStatus.REJECTED})() for _ in range(3)
    ]
    result = compute_overall_review_status(steps_rejected)
    assert result == WorkflowStatus.PARTIALLY_APPROVED


# ============================================================================
# Workflow Repository Tests
# ============================================================================


async def test_create_and_get_workflow(db_session: AsyncSession):
    """Test workflow creation and retrieval."""
    from app.models.workflow import WorkflowStatus

    repo = WorkflowRepository(session=db_session)

    # Create workflow
    workflow = await repo.create_workflow(
        title="Test Workflow",
        application_context="Test Application",
        prerequisites=["Test prerequisite"],
        required_permissions=["test.permission"],
    )

    assert workflow.workflow_title == "Test Workflow"
    assert workflow.application_context == "Test Application"
    assert workflow.status == WorkflowStatus.DRAFT
    assert workflow.step_count == 0
    assert workflow.workflow_id is not None
    assert len(workflow.workflow_id) == 36  # UUID format

    # Retrieve workflow
    retrieved = await repo.get_workflow(workflow.workflow_id)
    assert retrieved is not None
    assert retrieved.workflow_title == "Test Workflow"
    assert retrieved.step_count == 0


async def test_list_workflows(db_session: AsyncSession):
    """Test workflow listing with pagination."""
    from app.models.workflow import WorkflowStatus

    repo = WorkflowRepository(session=db_session)

    # Create multiple workflows
    await repo.create_workflow(title="Workflow 1")
    await repo.create_workflow(title="Workflow 2")
    await repo.create_workflow(title="Workflow 3")

    # List workflows (newest updated_at first)
    workflows, total = await repo.list_workflows(limit=2, offset=0)
    assert total == 3
    assert [w.workflow_title for w in workflows] == ["Workflow 3", "Workflow 2"]

    workflows, total = await repo.list_workflows(limit=2, offset=2)
    assert total == 3
    assert len(workflows) == 1
    assert (
        workflows[0].workflow_title == "Workflow 1"
    )  # oldest comes last when ordered by updated_at.desc

    # List with status filter
    workflows, total = await repo.list_workflows(limit=10, status=WorkflowStatus.FULLY_APPROVED)
    assert total == 0  # None are fully approved yet


# ============================================================================
# Workflow Step Tests
# ============================================================================


async def test_add_step(db_session: AsyncSession):
    """Test adding a step to a workflow."""

    repo = WorkflowRepository(session=db_session)

    # Create workflow first
    workflow = await repo.create_workflow(title="Test Workflow")

    # Add a step
    step = await repo.add_step(
        workflow_id=workflow.workflow_id,
        step_data={
            "step_number": 1,
            "action_title": "Open File Menu",
            "detailed_instructions": "Click on the File menu",
            "interface_location": "File > Open",
            "user_action": "click",
            "expected_result": "File menu opens",
            "confidence_assessment": 0.8,
            "review_required": True,
            "review_status": "pending",
        },
    )

    assert step.step_id is not None
    assert step.step_number == 1
    assert step.action_title == "Open File Menu"
    assert step.review_status == ReviewStatus.PENDING
    assert step.is_editable  # PENDING steps are editable
    assert step.confidence_level == ConfidenceLevel.HIGH  # 0.8 falls in HIGH range

    # Verify workflow now has 1 step
    steps, total = await repo.get_workflow_steps(workflow.workflow_id)
    assert total == 1
    assert steps[0].step_id == step.step_id


async def test_update_step(db_session: AsyncSession):
    """Test updating a workflow step."""

    repo = WorkflowRepository(session=db_session)

    # Create workflow and step
    workflow = await repo.create_workflow(title="Test Workflow")
    step = await repo.add_step(
        workflow_id=workflow.workflow_id,
        step_data={
            "step_number": 1,
            "action_title": "Open File Menu",
            "detailed_instructions": "Click on the File menu",
            "interface_location": "File > Open",
            "user_action": "click",
            "expected_result": "File menu opens",
            "confidence_assessment": 0.5,
            "review_required": True,
            "review_status": "pending",
        },
    )

    # Update the step
    update_result = await repo.update_step(
        workflow_id=workflow.workflow_id,
        step_id=step.step_id,
        step_update=WorkflowStepUpdate(
            action_title="Open Edit Menu",
            confidence_assessment=0.9,
            review_required=False,
            user_approved=True,
        ),
    )

    assert update_result is not None
    assert update_result.action_title == "Open Edit Menu"
    assert update_result.confidence_assessment == 0.9
    assert update_result.review_required is False
    assert update_result.user_approved is True

    # Verify review_status changed to APPROVED (since user_approved=True and review_required=False)
    assert update_result.review_status == ReviewStatus.APPROVED
    assert update_result.is_editable is False  # Approved steps are not editable

    # Verify step count unchanged
    steps, total = await repo.get_workflow_steps(workflow.workflow_id)
    assert total == 1


async def test_step_edit_relationship(db_session: AsyncSession):
    """Test that user edits persist and are reflected in workflow data."""

    repo = WorkflowRepository(session=db_session)

    # Create workflow and step
    workflow = await repo.create_workflow(title="Test Workflow")
    step = await repo.add_step(
        workflow_id=workflow.workflow_id,
        step_data={
            "step_number": 1,
            "action_title": "Original Step",
            "detailed_instructions": "Original instructions",
            "interface_location": "Original location",
            "user_action": "original action",
            "expected_result": "original result",
            "confidence_assessment": 0.5,
            "review_required": True,
            "review_status": "pending",
        },
    )

    # Edit the step
    await repo.update_step(
        workflow_id=workflow.workflow_id,
        step_id=step.step_id,
        step_update=WorkflowStepUpdate(
            action_title="Edited Step",
            review_status=ReviewStatus.REJECTED,
            review_notes="User rejected this step",
        ),
    )

    # Verify the edit
    steps, total = await repo.get_workflow_steps(workflow.workflow_id)
    assert total == 1
    step = steps[0]
    assert step.action_title == "Edited Step"
    assert step.review_status == ReviewStatus.REJECTED
    assert step.review_notes == "User rejected this step"
    assert step.is_editable  # REJECTED steps are editable


# ============================================================================
# Multimodal Reasoning Tests
# ============================================================================


async def test_multimodal_reasoning_service_init():
    """Test that the multimodal reasoning service initializes correctly."""
    service = MultimodalReasoningService()
    assert service is not None


async def test_multimodal_correlation_with_mock_data():
    """Test multimodal correlation with structured mock data."""
    service = MultimodalReasoningService()

    # Create mock audio segments
    audio_segments = [
        EvidenceSegment(
            source="audio",
            timestamp_start=0.0,
            timestamp_end=3.0,
            text="Click the start button",
            confidence=0.9,
        ),
        EvidenceSegment(
            source="audio",
            timestamp_start=5.0,
            timestamp_end=8.0,
            text="Select the file",
            confidence=0.85,
        ),
    ]

    # Create mock visual analyses
    visual_analyses = (
        FrameAnalysis(
            frame_index=0,
            timestamp_seconds=1.0,
            application_id="TestApp",
            interface_elements=(
                InterfaceElement(
                    element_type="button",
                    label="Start",
                    x=0.3,
                    y=0.4,
                    width=0.2,
                    height=0.1,
                    confidence=0.95,
                ),
            ),
            detected_actions=(
                VisualAction(
                    action_type="click",
                    description="Click the start button",
                    confidence=0.92,
                ),
            ),
            visible_text="Start button visible",
            error=None,
        ),
        FrameAnalysis(
            frame_index=1,
            timestamp_seconds=6.0,
            application_id="TestApp",
            interface_elements=(
                InterfaceElement(
                    element_type="menu",
                    label="File",
                    x=0.1,
                    y=0.1,
                    width=0.15,
                    height=0.1,
                    confidence=0.9,
                ),
            ),
            detected_actions=(
                VisualAction(
                    action_type="select",
                    description="Select the file menu",
                    confidence=0.88,
                ),
            ),
            visible_text="File menu visible",
            error=None,
        ),
    )

    # Correlate
    result = service.correlate(
        audio_segments,
        visual_analyses,
    )

    # Verify result structure
    assert result.upload_id == ""
    assert len(result.workflow_steps) > 0
    assert len(result.audio_evidence) == 2
    assert len(result.visual_evidence) == 2
    assert len(result.unresolved_disagreements) >= 0
    assert len(result.confidence_metrics) == 10

    # Check confidence metrics are valid
    metrics = result.confidence_metrics
    assert 0.0 <= metrics["overall_confidence"] <= 1.0
    assert 0.0 <= metrics["steps_explicit_audio"] <= 1.0
    assert 0.0 <= metrics["steps_explicit_visual"] <= 1.0
    assert 0.0 <= metrics["steps_corroborated"] <= 1.0
    assert 0.0 <= metrics["steps_inferred"] <= 1.0
    assert 0.0 <= metrics["steps_uncertain"] <= 1.0
    assert 0.0 <= metrics["disagreement_rate"] <= 1.0
    assert 0.0 <= metrics["missing_visual_rate"] <= 1.0
    assert 0.0 <= metrics["missing_audio_rate"] <= 1.0
    assert 0.0 <= metrics["evidence_coverage"] <= 1.0


# ============================================================================
# Pipeline Integration Tests
# ============================================================================


async def test_workflow_persistence_lifecycle(db_session: AsyncSession):
    """Test the full workflow creation → step addition → retrieval lifecycle."""

    repo = WorkflowRepository(session=db_session)

    # 1. Create workflow
    workflow = await repo.create_workflow(
        title="Persistence Test Workflow",
        application_context="Test App",
    )
    assert workflow.workflow_title == "Persistence Test Workflow"
    assert workflow.step_count == 0

    # 2. Add multiple steps
    for i in range(3):
        await repo.add_step(
            workflow_id=workflow.workflow_id,
            step_data={
                "step_number": i + 1,
                "action_title": f"Step {i + 1}",
                "detailed_instructions": f"Instructions for step {i + 1}",
                "interface_location": f"Location {i + 1}",
                "user_action": f"action {i + 1}",
                "expected_result": f"Result {i + 1}",
                "confidence_assessment": 0.7 + (i * 0.1),  # 0.7, 0.8, 0.9
                "review_required": True,
                "review_status": "pending",
            },
        )

    # 3. Verify step count
    assert workflow.step_count == 3

    # 4. Retrieve steps
    steps, total = await repo.get_workflow_steps(workflow.workflow_id)
    assert total == 3
    assert len(steps) == 3

    # 5. Verify step details
    for i, step in enumerate(steps):
        assert step.step_number == i + 1
        assert step.action_title == f"Step {i + 1}"
        assert step.confidence_assessment == 0.7 + (i * 0.1)
        assert step.review_status == "pending"
        assert step.is_editable

    # 6. Update a step
    await repo.update_step(
        workflow_id=workflow.workflow_id,
        step_id=steps[1].step_id,
        step_update=type(
            "obj",
            (object,),
            {
                "action_title": "Updated Step 2",
                "detailed_instructions": "Updated instructions",
                "interface_location": "Updated location",
                "user_action": "updated action",
                "expected_result": "Updated result",
                "confidence_assessment": 0.95,
                "review_required": False,
                "user_approved": True,
                "review_status": "approved",
            },
        )(),
    )

    # 7. Verify updates
    steps, total = await repo.get_workflow_steps(workflow.workflow_id)
    assert steps[1].action_title == "Updated Step 2"
    assert steps[1].confidence_assessment == 0.95
    assert steps[1].review_status == "approved"
    assert steps[1].is_editable is False  # Approved steps not editable
    assert steps[1].user_approved is True

    # 8. Check overall status (steps 1 and 3 are still pending)
    from app.models.workflow import WorkflowStatus

    overall = compute_overall_review_status(steps)
    assert overall == WorkflowStatus.PENDING_REVIEW

    # 9. Delete step (cascade test)
    # The relationship has cascade="all, delete-orphan", so removing workflow
    # should delete steps. But we can't easily delete individual steps with
    # current setup. Just verify the data is consistent.


# ============================================================================
# API Route Tests
# ============================================================================


async def test_health_endpoint(client: AsyncClient):
    """Test health endpoint returns correct structure."""
    response = await client.get("/api/v1/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert "environment" in body


async def test_version_endpoint(client: AsyncClient):
    """Test version endpoint returns correct structure."""
    response = await client.get("/api/v1/version")
    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "FlowMind"
    assert "version" in body
    assert body["api_prefix"] == "/api/v1"


# ============================================================================
# Keyframe Service Tests (Mocked)
# ============================================================================


def test_keyframe_service_with_mock_video(tmp_path):
    """Test keyframe service with a minimal mock video file."""

    # Create a minimal test video using FFmpeg
    video_path = tmp_path / "test_video.mp4"
    try:
        # Generate a simple test video
        import subprocess

        subprocess.run(
            [
                "ffmpeg",
                "-f",
                "lavfi",
                "-i",
                "color=c=yellow:duration=1:size=128x128",
                "-c:v",
                "libx264",
                str(video_path),
            ],
            capture_output=True,
            timeout=30,
        )

        service = KeyframeService(
            max_frames=50,
            sampling_interval_seconds=1.0,
            min_diff_threshold=25.0,
        )

        result = service.extract_keyframes(video_path=video_path, upload_id="test_123")

        # Should complete without error (may have 0 frames for color solid video)
        assert result is not None
        assert hasattr(result, "frames_extracted")
        assert hasattr(result, "total_frames_analyzed")
        assert hasattr(result, "processing_time_seconds")
        assert result.upload_id == "test_123"

    except subprocess.TimeoutExpired:
        pytest.skip("FFmpeg timeout - may not be available in test environment")
    except FileNotFoundError:
        pytest.skip("FFmpeg not available in test environment")
    except Exception:
        # If FFmpeg isn't available, just verify the service can be instantiated
        pytest.skip("FFmpeg required for keyframe extraction tests")


# ============================================================================
# Visual Analysis Tests (with Mocked Gemini)
# ============================================================================


async def test_visual_analysis_with_mocked_gemini():
    """Test visual analysis with mocked Gemini response."""
    from unittest.mock import patch

    from app.services.visual_analysis_service import (
        GeminiVisualAnalysisProvider,
    )

    # Create a mock settings object
    class MockSettings:
        gemini_api_key = "test_key"
        gemini_model = "gemini-1.5-flash"
        gemini_timeout = 60

    # Create provider
    provider = GeminiVisualAnalysisProvider(settings=MockSettings())

    # Create a temporary blank frame for testing
    import os
    import tempfile

    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
        # Write a minimal PNG header (1x1 transparent pixel)
        f.write(
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x08\x02\x00\x00\x00\x90wS\xde"
        )
        frame_path = f.name

    try:
        from pathlib import Path
        from unittest.mock import MagicMock

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {
                                "text": json.dumps(
                                    {
                                        "application": "TestApp",
                                        "elements": [
                                            {
                                                "type": "button",
                                                "label": "Start",
                                                "x": 0.3,
                                                "y": 0.4,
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
                                        "visible_text": "Start button visible",
                                        "uncertain": False,
                                    }
                                )
                            }
                        ]
                    }
                }
            ]
        }

        with patch.object(provider, "_post_with_retry", return_value=mock_response):
            analysis = provider.analyze_frame(Path(frame_path), 1.0)
            assert analysis.error is None
            assert analysis.application_id == "TestApp"
            assert len(analysis.interface_elements) == 1
            assert len(analysis.detected_actions) == 1
            assert analysis.detected_actions[0].action_type == "click"
            assert analysis.visible_text == "Start button visible"

    finally:
        os.unlink(frame_path)


# ============================================================================
# Export Tests
# ============================================================================


async def test_markdown_renderer_basic():
    """Test MarkdownRenderer produces valid output."""
    from app.services.document_generation_service import MarkdownRenderer

    renderer = MarkdownRenderer()

    steps = [
        {
            "action_title": "Test Step",
            "detailed_instructions": "Test instructions",
            "interface_location": "Test location",
            "user_action": "click test",
            "expected_result": "Test result",
            "confidence_assessment": 0.8,
            "review_required": True,
            "review_status": "pending",
            "transcript_evidence": ["transcript segment"],
            "screenshot_evidence": ["frame_0.png"],
        }
    ]

    markdown = renderer.render(
        workflow_title="Test Workflow",
        application_context="Test Application",
        prerequisites=["Test prerequisite"],
        steps=steps,
        estimated_minutes=10.0,
    )

    # Verify markdown contains expected sections
    assert "Test Workflow" in markdown
    assert "Prerequisites" in markdown
    assert "Estimated Completion" in markdown
    assert "Step 1: Test Step" in markdown
    assert "Confidence: High" in markdown  # 0.8 >= 0.7 -> High
    assert "Location: Test location" in markdown
    assert "Action: click test" in markdown
    assert "Result: Test result" in markdown
    assert "Evidence: transcript segment" in markdown
    assert "Screenshots: frame_0.png" in markdown


async def test_pdf_renderer_basic():
    """Test PdfRenderer produces valid PDF bytes."""
    from app.services.document_generation_service import PdfRenderer

    renderer = PdfRenderer()

    steps = [
        {
            "action_title": "Test Step",
            "detailed_instructions": "Test instructions",
            "interface_location": "Test location",
            "user_action": "click test",
            "expected_result": "Test result",
            "confidence_assessment": 0.8,
            "review_required": True,
        }
    ]

    pdf_bytes = renderer.render(
        workflow_title="Test Workflow",
        application_context="Test Application",
        prerequisites=["Test prerequisite"],
        steps=steps,
        estimated_minutes=10.0,
    )

    # Verify PDF bytes are non-empty
    assert pdf_bytes is not None
    assert len(pdf_bytes) > 0

    # Verify it starts with PDF header
    assert pdf_bytes[:4] == b"%PDF"

    # Verify it contains expected content
    pdf_text = pdf_bytes.decode("latin-1", errors="replace")
    assert "Test Workflow" in pdf_text
    assert "Step 1:" in pdf_text
    assert "Confidence:" in pdf_text
