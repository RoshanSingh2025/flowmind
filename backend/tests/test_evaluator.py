"""Dedicated unit tests for WorkflowQualityEvaluator and review status semantics."""

from __future__ import annotations

from app.evaluation.workflow_quality_evaluator import (
    EvaluationDimension,
    QualityRating,
    WorkflowQualityEvaluator,
)
from app.models.workflow import (
    ConfidenceLevel,
    ReviewStatus,
    WorkflowStatus,
    WorkflowStep,
    compute_confidence_level,
    compute_overall_review_status,
)


def _step(
    *,
    step_id: str,
    step_number: int,
    action_title: str,
    confidence: float,
    evidence_type: str,
    evidence_completeness: str,
    action_type: str,
    start_timestamp: float = 0.0,
    uncertainty_explanation: str = "",
    missing_evidence: list[str] | None = None,
    contradictory_evidence: list[str] | None = None,
) -> dict:
    return {
        "step_id": step_id,
        "step_number": step_number,
        "action_title": action_title,
        "confidence_assessment": confidence,
        "evidence_type": evidence_type,
        "evidence_completeness": evidence_completeness,
        "action_type": action_type,
        "start_timestamp": start_timestamp,
        "uncertainty_explanation": uncertainty_explanation,
        "missing_evidence": missing_evidence or [],
        "contradictory_evidence": contradictory_evidence or [],
    }


def test_evaluator_empty_workflow_returns_very_poor() -> None:
    evaluator = WorkflowQualityEvaluator()
    result = evaluator.evaluate([])

    assert result.total_steps == 0
    assert result.complete_steps == 0
    assert result.overall_score == 0.0
    assert result.overall_rating == QualityRating.VERY_POOR
    assert result.completeness_rate == 0.0
    assert result.evidence_coverage_rate == 0.0
    assert "No workflow steps to evaluate" in result.issues


def test_evaluator_high_quality_corroborated_workflow() -> None:
    steps = [
        _step(
            step_id="step-1",
            step_number=1,
            action_title="Open Settings Menu",
            confidence=0.95,
            evidence_type="both",
            evidence_completeness="complete",
            action_type="corroborated",
            start_timestamp=1.0,
        ),
        _step(
            step_id="step-2",
            step_number=2,
            action_title="Enable Two-Factor Authentication",
            confidence=0.9,
            evidence_type="both",
            evidence_completeness="complete",
            action_type="corroborated",
            start_timestamp=5.2,
        ),
    ]
    evaluator = WorkflowQualityEvaluator(
        reference_timestamps={"step-1": 1.0, "step-2": 5.0},
    )
    result = evaluator.evaluate(steps)

    assert result.total_steps == 2
    assert result.complete_steps == 2
    assert result.overall_rating == QualityRating.EXCELLENT
    assert result.overall_score >= 0.9
    assert EvaluationDimension.OVERALL in result.dimension_scores
    assert result.dimension_scores[EvaluationDimension.OVERALL] == result.overall_score
    assert result.completeness_rate == 1.0
    assert result.evidence_coverage_rate == 1.0
    assert result.dimension_scores[EvaluationDimension.DUPLICATE_DETECTION] == 1.0
    assert result.dimension_scores[EvaluationDimension.UNSUPPORTED_INSTRUCTION] == 1.0


def test_evaluator_penalizes_missing_evidence_low_confidence_and_uncertainty() -> None:
    steps = [
        _step(
            step_id="s1",
            step_number=1,
            action_title="Unclear Background Action",
            confidence=0.35,
            evidence_type="uncertain",
            evidence_completeness="minimal",
            action_type="uncertain",
            start_timestamp=10.0,
            uncertainty_explanation="No matching visual frame found",
            missing_evidence=["No visual confirmation"],
            contradictory_evidence=["Audio conflicts with frame"],
        ),
        _step(
            step_id="s2",
            step_number=2,
            action_title="Inferred Step Without Evidence",
            confidence=0.4,
            evidence_type="inferred",
            evidence_completeness="minimal",
            action_type="inferred",
            start_timestamp=14.0,
            missing_evidence=["Transcript ambiguous"],
        ),
    ]
    evaluator = WorkflowQualityEvaluator(
        reference_timestamps={"s1": 1.0, "s2": 3.0},
    )
    result = evaluator.evaluate(steps)

    assert result.total_steps == 2
    assert result.complete_steps == 0
    assert result.overall_rating in (
        QualityRating.POOR,
        QualityRating.VERY_POOR,
        QualityRating.FAIR,
    )
    assert result.overall_score < 0.6
    assert result.dimension_scores[EvaluationDimension.UNSUPPORTED_INSTRUCTION] < 1.0
    assert result.dimension_scores[EvaluationDimension.TIMESTAMP_ACCURACY] < 0.5
    assert all(m.has_uncertainty for m in result.step_metrics)
    assert len(result.issues) >= 2
    assert len(result.recommendations) >= 1


def test_evaluator_detects_duplicates_and_partial_evidence() -> None:
    steps = [
        _step(
            step_id="d1",
            step_number=1,
            action_title="Click Save",
            confidence=0.85,
            evidence_type="audio",
            evidence_completeness="partial_audio",
            action_type="explicit_audio",
            start_timestamp=2.0,
        ),
        _step(
            step_id="d2",
            step_number=1,
            action_title="click save",
            confidence=0.85,
            evidence_type="visual",
            evidence_completeness="partial_visual",
            action_type="explicit_visual",
            start_timestamp=2.0,
        ),
    ]
    result = WorkflowQualityEvaluator().evaluate(steps)

    assert result.total_steps == 2
    # Both duplicate title and duplicate step_number reduce duplicate_detection score
    assert result.dimension_scores[EvaluationDimension.DUPLICATE_DETECTION] < 1.0
    assert result.evidence_coverage_rate == 1.0
    assert result.complete_steps == 0


def test_confidence_and_review_status_consistency() -> None:
    assert compute_confidence_level(0.95) == ConfidenceLevel.VERY_HIGH
    assert compute_confidence_level(0.75) == ConfidenceLevel.HIGH
    assert compute_confidence_level(0.55) == ConfidenceLevel.MODERATE
    assert compute_confidence_level(0.35) == ConfidenceLevel.LOW
    assert compute_confidence_level(0.15) == ConfidenceLevel.VERY_LOW

    assert compute_overall_review_status([]) == WorkflowStatus.DRAFT

    s_pending = WorkflowStep(
        workflow_id="wf-1",
        step_number=1,
        action_title="Step 1",
        start_timestamp=0.0,
        confidence_assessment=0.9,
        review_status=ReviewStatus.PENDING,
    )
    s_approved = WorkflowStep(
        workflow_id="wf-1",
        step_number=2,
        action_title="Step 2",
        start_timestamp=1.0,
        confidence_assessment=0.8,
        review_status=ReviewStatus.APPROVED,
        user_approved=True,
    )
    s_rejected = WorkflowStep(
        workflow_id="wf-1",
        step_number=3,
        action_title="Step 3",
        start_timestamp=2.0,
        confidence_assessment=0.3,
        review_status=ReviewStatus.REJECTED,
        user_approved=False,
    )

    assert compute_overall_review_status([s_pending, s_approved]) == WorkflowStatus.PENDING_REVIEW
    assert compute_overall_review_status([s_approved]) == WorkflowStatus.FULLY_APPROVED
    assert (
        compute_overall_review_status([s_approved, s_rejected]) == WorkflowStatus.PARTIALLY_APPROVED
    )
