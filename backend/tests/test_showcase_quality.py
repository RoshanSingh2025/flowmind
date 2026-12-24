"""Regression tests for showcase reasoning fixes and PDF screenshot embedding."""

from __future__ import annotations

from pathlib import Path

from PIL import Image

from app.services.multimodal_reasoning_service import (
    EvidenceSegment,
    MultimodalReasoningService,
)
from app.services.visual_analysis_service import (
    FrameAnalysis,
    InterfaceElement,
    VisualAction,
)
from app.utils.export import ExportableResults, ExportableStep, build_pdf_bundle


def test_action_titles_strip_dangling_prepositions_and_preserve_ui_casing() -> None:
    svc = MultimodalReasoningService()

    assert (
        svc._extract_action_from_text("First, open the Settings tab in the top navigation bar.")
        == "Open Settings tab"
    )
    assert (
        svc._extract_action_from_text(
            "Next, click the Export CSV button to open the Export Options dialog."
        )
        == "Click Export CSV button"
    )
    assert (
        svc._extract_action_from_text(
            "Finally, click Confirm Download to save your billing report."
        )
        == "Click Confirm Download"
    )


def test_overlapping_visual_merges_and_distinct_stays_separate() -> None:
    svc = MultimodalReasoningService()

    transcript = [
        EvidenceSegment(
            source="audio",
            timestamp_start=0.0,
            timestamp_end=4.5,
            text="First, open the Settings tab in the top navigation bar.",
            confidence=0.95,
        ),
        EvidenceSegment(
            source="audio",
            timestamp_start=6.0,
            timestamp_end=10.5,
            text="Next, click the Export CSV button to open the Export Options dialog.",
            confidence=0.95,
        ),
    ]
    visuals = (
        FrameAnalysis(
            frame_index=0,
            timestamp_seconds=0.5,
            application_id="Acme Portal",
            interface_elements=(
                InterfaceElement(element_type="tab", label="Settings"),
                InterfaceElement(element_type="tab", label="Overview"),
            ),
            detected_actions=(),
            visible_text="Overview Settings",
            uncertain=False,
        ),
        # Duplicate visual-only observation of the SAME Settings tab action
        FrameAnalysis(
            frame_index=2,
            timestamp_seconds=3.0,
            application_id="Acme Portal",
            interface_elements=(InterfaceElement(element_type="tab", label="Settings"),),
            detected_actions=(
                VisualAction(
                    action_type="select",
                    description="User selected the Settings tab",
                ),
            ),
            visible_text="Settings",
            uncertain=False,
        ),
        FrameAnalysis(
            frame_index=5,
            timestamp_seconds=7.0,
            application_id="Acme Portal",
            interface_elements=(InterfaceElement(element_type="button", label="Export CSV"),),
            detected_actions=(
                VisualAction(
                    action_type="click",
                    description="Clicked Export CSV button",
                ),
            ),
            visible_text="Export CSV",
            uncertain=False,
        ),
        # Distinct later visual action MUST remain a separate step
        FrameAnalysis(
            frame_index=10,
            timestamp_seconds=15.0,
            application_id="Acme Portal",
            interface_elements=(InterfaceElement(element_type="button", label="Delete Workspace"),),
            detected_actions=(
                VisualAction(
                    action_type="click",
                    description="Clicked Delete Workspace button",
                ),
            ),
            visible_text="Delete Workspace",
            uncertain=False,
        ),
    )

    result = svc.correlate(transcript, visuals)
    titles = [step.action_title for step in result.workflow_steps]

    assert len(result.workflow_steps) == 3, f"Unexpected steps: {titles}"
    assert result.workflow_steps[0].action_title == "Open Settings tab"
    assert "frame_0" in result.workflow_steps[0].screenshot_evidence
    assert "frame_2" in result.workflow_steps[0].screenshot_evidence
    assert result.workflow_steps[1].action_title == "Click Export CSV button"
    assert "Delete Workspace" in result.workflow_steps[2].action_title


def test_pdf_export_embeds_step_screenshot_and_strips_raw_markdown(tmp_path: Path) -> None:
    img_path = tmp_path / "frame_000001.png"
    img = Image.new("RGB", (640, 360), "#1e293b")
    img.save(img_path)

    results = ExportableResults(
        original_filename="portal_demo.mp4",
        workflow_title="Portal Export Workflow",
        application_context="Acme Portal",
        overall_review_status="fully_approved",
        evidence_coverage=1.0,
        summary="Export invoices as CSV.",
        documentation="# Guide\n\n## Overview\n\n- Click **Settings** tab.",
        sop="1. Open **Settings**.\n2. Click **Export CSV**.",
        faq="- **Q:** Where is CSV?\n  A: Inside Settings.",
        transcript="Open Settings then click Export CSV.",
        workflow_steps=(
            ExportableStep(
                step_number=1,
                action_title="Open Settings tab",
                detailed_instructions="Click Settings in the navigation bar.",
                start_timestamp=0.0,
                end_timestamp=4.0,
                review_status="approved",
                user_approved=True,
                confidence_assessment=0.92,
                evidence_type="both",
                action_type="corroborated",
                screenshot_evidence=("frame_1",),
            ),
        ),
        frame_paths={"frame_1": img_path},
    )

    pdf_bytes = build_pdf_bundle(results)
    assert pdf_bytes.startswith(b"%PDF-")
    assert b"%%EOF" in pdf_bytes
    assert b"/Subtype /Image" in pdf_bytes
    assert b"Evidence frame: frame_1" in pdf_bytes
    assert b"**Settings**" not in pdf_bytes


def test_error_rate_kpi_does_not_trigger_false_error_expected_result() -> None:
    svc = MultimodalReasoningService()
    res = svc._derive_expected_result(
        [
            EvidenceSegment(
                source="audio",
                timestamp_start=0.0,
                timestamp_end=3.0,
                text="Open the Settings tab.",
                confidence=0.9,
            )
        ],
        [
            EvidenceSegment(
                source="visual",
                timestamp_start=0.0,
                timestamp_end=3.0,
                text="Active Services 14 | Error Rate 0.02% | Uptime 99.98%",
                confidence=0.9,
            )
        ],
        "corroborated",
    )
    assert "Error state" not in res
