"""Canonical structured workflow step schemas.

These schemas define the canonical representation of workflow steps that
serves as the source of truth for all documentation generation, user review,
and export functionality. They are independent of any particular output format.

Key design principles:
- Evidence-backed: every step references transcript and screenshot evidence
- Confidence-scored: confidence assessment tracks certainty level
- Review-aware: review_required and user_approved flags track review state
- Format-independent: can be rendered to Markdown, PDF, HTML, etc.
- Edit-friendly: users can edit titles, descriptions, and reorder steps
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, computed_field

from app.models.workflow import (
    ActionType,
    ConfidenceLevel,
    EvidenceCompleteness,
    EvidenceType,
    ReviewStatus,
    WorkflowStatus,
)

# --- Canonical Workflow Step Schema ---


class WorkflowStepBase(BaseModel):
    """Base schema for workflow step with common fields."""

    action_title: str = Field(
        description="Concise title describing the action (e.g., 'Open the File menu')"
    )
    detailed_instructions: str | None = Field(
        default=None,
        description="Numbered, actionable instructions for reproducing this step",
    )
    interface_location: str | None = Field(
        default=None,
        description="UI location where this action occurs (e.g., 'File > Open menu')",
    )
    user_action: str | None = Field(
        default=None,
        description="Description of the user action (e.g., 'click the Open button')",
    )
    expected_result: str | None = Field(
        default=None,
        description="What the user should see/occur after completing this step",
    )
    start_timestamp: float = Field(
        description="Start time of this step in the video (seconds)",
        ge=0,
    )
    end_timestamp: float | None = Field(
        default=None,
        description="End time of this step in the video (seconds)",
        ge=0,
    )
    transcript_evidence: list[str] = Field(
        default_factory=list,
        description="References to transcript segments supporting this step",
    )
    screenshot_evidence: list[str] = Field(
        default_factory=list,
        description="References to frame indices or image paths supporting this step",
    )
    confidence_assessment: float = Field(
        ge=0.0,
        le=1.0,
        description="Confidence that this step is correct (1.0 = certain)",
        default=0.5,
    )
    review_required: bool = Field(
        default=True,
        description="Whether this step requires user review before approval",
    )
    user_approved: bool | None = Field(
        default=None,
        description="Whether the user has approved this step (None = not yet reviewed)",
    )
    review_status: ReviewStatus = Field(
        default=ReviewStatus.PENDING,
        description="Current review status",
    )
    review_notes: str | None = Field(
        default=None,
        description="User notes from the review process",
    )

    # --- Phase 3: Evidence-backed fields ---
    evidence_type: EvidenceType = Field(
        default=EvidenceType.UNCERTAIN,
        description="Type of evidence supporting this step",
    )
    evidence_completeness: EvidenceCompleteness = Field(
        default=EvidenceCompleteness.MINIMAL,
        description="How complete the evidence is for this step",
    )
    action_type: ActionType = Field(
        default=ActionType.UNCERTAIN,
        description="Classification of how the action was determined",
    )
    uncertainty_explanation: str | None = Field(
        default=None,
        description="Explanation of any uncertainty in this step",
    )
    missing_evidence: list[str] = Field(
        default_factory=list,
        description="List of missing evidence descriptions",
    )
    contradictory_evidence: list[str] = Field(
        default_factory=list,
        description="List of contradictory evidence descriptions",
    )


class WorkflowStepCreate(WorkflowStepBase):
    """Schema for creating a workflow step (user or AI-generated)."""


class WorkflowStepUpdate(BaseModel):
    """Schema for updating a workflow step (user edits)."""

    action_title: str | None = Field(default=None, description="Updated action title")
    detailed_instructions: str | None = Field(
        default=None, description="Updated detailed instructions"
    )
    interface_location: str | None = Field(default=None, description="Updated interface location")
    user_action: str | None = Field(default=None, description="Updated user action description")
    expected_result: str | None = Field(default=None, description="Updated expected result")
    start_timestamp: float | None = Field(default=None, ge=0, description="Updated start timestamp")
    end_timestamp: float | None = Field(default=None, ge=0, description="Updated end timestamp")
    transcript_evidence: list[str] | None = Field(
        default=None, description="Updated transcript evidence"
    )
    screenshot_evidence: list[str] | None = Field(
        default=None, description="Updated screenshot evidence"
    )
    confidence_assessment: float | None = Field(
        default=None, ge=0.0, le=1.0, description="Updated confidence"
    )
    review_required: bool | None = Field(
        default=None, description="Whether review is still required"
    )
    user_approved: bool | None = Field(
        default=None, description="Whether user has approved after edit"
    )
    review_status: ReviewStatus | None = Field(default=None, description="Updated review status")
    review_notes: str | None = Field(default=None, description="Updated review notes")
    # Phase 3 fields that can be updated
    uncertainty_explanation: str | None = Field(
        default=None, description="Updated uncertainty explanation"
    )
    missing_evidence: list[str] | None = Field(default=None, description="Updated missing evidence")
    contradictory_evidence: list[str] | None = Field(
        default=None, description="Updated contradictory evidence"
    )


# --- Canonical Workflow Schema ---


class WorkflowStepResponse(WorkflowStepBase):
    """Schema for a workflow step returned in API responses."""

    step_id: str = Field(description="Unique step identifier")
    step_number: int = Field(description="Order number in the workflow")
    review_status: ReviewStatus = Field(description="Current review status")
    created_at: datetime | str | None = Field(default=None, description="When the step was created")
    updated_at: datetime | str | None = Field(
        default=None, description="When the step was last updated"
    )

    model_config = ConfigDict(from_attributes=True)

    @computed_field
    @property
    def confidence_level(self) -> ConfidenceLevel:
        """Return the confidence level enum based on the numeric value."""
        if self.confidence_assessment >= 0.9:
            return ConfidenceLevel.VERY_HIGH
        elif self.confidence_assessment >= 0.7:
            return ConfidenceLevel.HIGH
        elif self.confidence_assessment >= 0.5:
            return ConfidenceLevel.MODERATE
        elif self.confidence_assessment >= 0.3:
            return ConfidenceLevel.LOW
        else:
            return ConfidenceLevel.VERY_LOW

    @property
    def is_editable(self) -> bool:
        """Determine whether this step can be edited based on review status."""
        return self.review_status in (
            ReviewStatus.PENDING,
            ReviewStatus.REJECTED,
        )

    @property
    def is_approved(self) -> bool:
        """Return True if this step is approved."""
        return self.review_status == ReviewStatus.APPROVED

    @property
    def is_corroborated(self) -> bool:
        """Return True if this step has corroborated audio-visual evidence."""
        return self.evidence_type == EvidenceType.BOTH

    @property
    def has_uncertainty(self) -> bool:
        """Return True if this step has an uncertainty explanation."""
        return bool(self.uncertainty_explanation)


class WorkflowResponse(BaseModel):
    """Schema for a complete workflow returned in API responses."""

    workflow_id: str = Field(description="Unique workflow identifier")
    workflow_title: str = Field(description="Title/name of the workflow")
    overview: str | None = Field(
        default=None,
        description="Brief overview/summary of the workflow",
    )
    application_context: str | None = Field(
        default=None,
        description="Application/software context",
    )
    prerequisites: list[str] = Field(
        default_factory=list,
        description="Prerequisites for this workflow",
    )
    required_permissions: list[str] = Field(
        default_factory=list,
        description="Required permissions or access",
    )
    steps: list[WorkflowStepResponse] = Field(
        description="Ordered workflow steps",
    )
    estimated_completion: float | None = Field(
        default=None,
        description="Estimated completion time in minutes",
    )
    overall_review_status: WorkflowStatus = Field(
        default=WorkflowStatus.PENDING_REVIEW,
        description="Overall workflow review status",
    )
    evidence_coverage: float = Field(
        default=0.0,
        description="Proportion of steps with corroborated evidence",
    )
    created_at: datetime | str | None = Field(
        default=None, description="When the workflow was created"
    )
    updated_at: datetime | str | None = Field(
        default=None, description="When the workflow was last updated"
    )


# --- Workflow Collection Schema ---


class WorkflowCollectionResponse(BaseModel):
    """Schema for a collection of workflows."""

    workflows: list[WorkflowResponse] = Field(description="List of workflows")
    total: int = Field(description="Total number of workflows")
    page: int = Field(default=1, description="Current page number")
    page_size: int = Field(default=20, description="Items per page")
    has_next: bool = Field(
        default=False,
        description="Whether there are more pages",
    )


# --- Evidence Reference Schema ---


class EvidenceReference(BaseModel):
    """Schema for referencing evidence supporting a workflow step."""

    evidence_type: str = Field(
        description="Type of evidence: 'transcript' or 'screenshot'",
    )
    evidence_id: str = Field(description="Identifier of the evidence item")
    timestamp: float | None = Field(
        default=None,
        description="Timestamp in seconds (for transcript evidence)",
    )
    frame_index: int | None = Field(
        default=None,
        description="Frame index (for screenshot evidence)",
    )
    confidence: float = Field(
        ge=0.0,
        le=1.0,
        description="Confidence in this evidence",
    )


# --- Step Editing Schema ---


class StepEdit(BaseModel):
    """Schema for editing a workflow step."""

    step_id: str = Field(description="The step being edited")
    field: str = Field(description="The field being edited")
    new_value: Any = Field(description="The new value for the field")
    reason: str | None = Field(
        default=None,
        description="Why the user made this edit (for audit trail)",
    )


class StepApproveRequest(BaseModel):
    """Request body for approving/rejecting a workflow step."""

    approved: bool
    review_notes: str | None = None


class BulkApproveRequest(BaseModel):
    """Request body for bulk-approving all eligible steps in a workflow."""

    review_notes: str | None = Field(
        default=None,
        description="Optional review notes attached to steps approved in this batch",
    )


class BulkApproveStepSummary(BaseModel):
    """Per-step outcome summary for a bulk-approval operation."""

    step_id: str = Field(description="Step identifier")
    step_number: int = Field(description="Order number in the workflow")
    action_title: str = Field(description="Step title")
    status: ReviewStatus = Field(description="Step review status after the operation")
    reason_code: str | None = Field(
        default=None,
        description="Machine-readable skip reason code when skipped",
    )
    reason: str | None = Field(
        default=None,
        description="Human-readable explanation when skipped",
    )


class BulkApproveResponse(BaseModel):
    """Summary returned after atomically bulk-approving eligible steps."""

    workflow_id: str = Field(description="Workflow identifier")
    overall_review_status: WorkflowStatus = Field(
        description="Updated workflow review status after bulk approval"
    )
    total_steps: int = Field(description="Total number of steps in the workflow")
    approved_count: int = Field(description="Number of steps newly approved in this request")
    skipped_count: int = Field(
        description="Total number of steps skipped (including already approved)"
    )
    requires_review_count: int = Field(
        description="Number of non-approved steps skipped because they require manual review"
    )
    already_approved_count: int = Field(
        description="Number of steps skipped because they were already approved"
    )
    approved_step_ids: list[str] = Field(
        default_factory=list,
        description="IDs of steps approved by this request",
    )
    approved_steps: list[BulkApproveStepSummary] = Field(
        default_factory=list,
        description="Details of steps approved by this request",
    )
    skipped_steps: list[BulkApproveStepSummary] = Field(
        default_factory=list,
        description="Details and reasons for steps skipped by this request",
    )
    message: str = Field(description="Human-readable summary of the bulk approval result")


# --- Confidence Calculation Helpers ---


def compute_confidence_level(
    confidence_score: float,
) -> ConfidenceLevel:
    """Convert a numeric confidence score to a ConfidenceLevel enum."""
    if confidence_score >= 0.9:
        return ConfidenceLevel.VERY_HIGH
    elif confidence_score >= 0.7:
        return ConfidenceLevel.HIGH
    elif confidence_score >= 0.5:
        return ConfidenceLevel.MODERATE
    elif confidence_score >= 0.3:
        return ConfidenceLevel.LOW
    else:
        return ConfidenceLevel.VERY_LOW


def can_be_edited(
    step: WorkflowStepResponse,
) -> bool:
    """Determine whether a step can be edited based on its review status.

    Steps can be edited if they are PENDING or REJECTED.
    Approved steps cannot be directly edited — they must be
    reverted to PENDING status first.
    """
    return step.review_status in (
        ReviewStatus.PENDING,
        ReviewStatus.REJECTED,
    )


def compute_overall_review_status(
    steps: list[WorkflowStepResponse],
) -> WorkflowStatus:
    """Compute the overall review status based on individual step statuses.

    Returns the most conservative status that accurately reflects
    the workflow's review state.
    """
    if not steps:
        return WorkflowStatus.DRAFT

    # Check if all steps are approved
    all_approved = all(s.review_status == ReviewStatus.APPROVED for s in steps)

    # Check if any steps are rejected
    any_rejected = any(s.review_status == ReviewStatus.REJECTED for s in steps)

    # Check if all steps have been reviewed (not pending)
    all_reviewed = all(s.review_status != ReviewStatus.PENDING for s in steps)

    if all_approved:
        return WorkflowStatus.FULLY_APPROVED
    elif any_rejected:
        return WorkflowStatus.PARTIALLY_APPROVED  # Has rejections
    elif all_reviewed:
        # All steps reviewed but not all approved
        return WorkflowStatus.PARTIALLY_APPROVED
    elif not any(s.review_status == ReviewStatus.PENDING for s in steps):
        # Some are in review, none pending
        return WorkflowStatus.PENDING_REVIEW
    else:
        # Some steps still pending review
        return WorkflowStatus.PENDING_REVIEW
