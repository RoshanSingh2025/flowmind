"""Canonical workflow models.

These models represent the structured workflow data that serves as the
source of truth for all documentation generation, user review, and export
functionality. They are format-independent and evidence-backed.

Key design principles:
- Evidence-backed: every step references transcript and screenshot evidence
- Confidence-scored: confidence assessment tracks certainty level
- Review-aware: review_status and user_approved flags track review state
- Format-independent: can be rendered to Markdown, PDF, HTML, etc.
- Edit-friendly: users can edit titles, descriptions, and reorder steps
- Supports versioning and change tracking
"""

from __future__ import annotations

import enum
import json
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    Enum as SQLEnum,
)
from sqlalchemy import (
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import (
    Mapped,
    Relationship,
    mapped_column,
)

from app.database.base import Base, TimestampMixin
from app.models.annotation import FrameAnnotation
from app.models.user import User

if TYPE_CHECKING:
    from app.services.multimodal_reasoning_service import InferredStep


# --- Enum: Evidence Type ---


class EvidenceType(str, enum.Enum):
    """Type of evidence supporting a workflow step."""

    AUDIO = "audio"  # Only transcript/audio evidence
    VISUAL = "visual"  # Only visual/screenshot evidence
    BOTH = "both"  # Both audio and visual evidence (corroborated)
    INFERRED = "inferred"  # Inferred from context, not directly observed
    UNCERTAIN = "uncertain"  # Conflicting or insufficient evidence


# --- Enum: Evidence Completeness ---


class EvidenceCompleteness(str, enum.Enum):
    """How complete is the evidence for a step."""

    COMPLETE = "complete"  # Both audio and visual, clear agreement
    PARTIAL_AUDIO = "partial_audio"  # Has audio, missing visual
    PARTIAL_VISUAL = "partial_visual"  # Has visual, missing audio
    MINIMAL = "minimal"  # Very limited evidence
    CONFLICTING = "conflicting"  # Audio and visual disagree


# --- Enum: Review Status ---


class ReviewStatus(str, enum.Enum):
    """Review status for a workflow step."""

    PENDING = "pending"  # AI-generated, not yet reviewed
    REVIEWING = "reviewing"  # User is currently reviewing
    APPROVED = "approved"  # User has approved this step
    REJECTED = "rejected"  # User has rejected this step
    EDITED = "edited"  # User has modified this step since last approval


# --- Enum: Action Type ---


class ActionType(str, enum.Enum):
    """Classification of how the action was determined."""

    EXPLICIT_AUDIO = "explicit_audio"  # Speaker explicitly instructed this
    EXPLICIT_VISUAL = "explicit_visual"  # Clearly visible in frame analysis
    CORROBORATED = "corroborated"  # Both audio and visual agree
    INFERRED = "inferred"  # Reasonable inference from context
    UNCERTAIN = "uncertain"  # Conflicting or missing evidence


# --- Enum: Confidence Level ---


class ConfidenceLevel(str, enum.Enum):
    """Confidence assessment numeric values stored as strings."""

    VERY_HIGH = "0.9"
    HIGH = "0.7"
    MODERATE = "0.5"
    LOW = "0.3"
    VERY_LOW = "0.1"


# --- Enum: Workflow Status ---


class WorkflowStatus(str, enum.Enum):
    """Overall workflow review status."""

    DRAFT = "draft"
    PENDING_REVIEW = "pending_review"
    PARTIALLY_APPROVED = "partially_approved"
    FULLY_APPROVED = "fully_approved"
    ARCHIVED = "archived"


# --- Workflow Model ---


class Workflow(TimestampMixin, Base):
    """Canonical workflow model representing a reconstructed user workflow.

    This is the source of truth for all documentation generation,
    user review, and export functionality. It is format-independent
    and evidence-backed.
    """

    __tablename__ = "workflows"

    workflow_id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    workflow_title: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )
    application_context: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
    )
    overview: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )
    prerequisites: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )
    required_permissions: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )
    status: Mapped[WorkflowStatus] = mapped_column(
        SQLEnum(WorkflowStatus, name="workflow_status", native_enum=False),
        default=WorkflowStatus.DRAFT,
        nullable=False,
    )
    # JSON-encoded workflow steps data (legacy, kept for backward compatibility)
    steps_data: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        default=None,
    )
    estimated_completion: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    # --- Ownership ---
    user_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    user: Mapped[User] = Relationship(
        back_populates="workflows",
        lazy="select",
    )

    # Relationship to steps (selectin-loaded so async property access stays sync-safe)
    steps: Mapped[list[WorkflowStep]] = Relationship(
        back_populates="workflow",
        cascade="all, delete-orphan",
        lazy="selectin",
        order_by="WorkflowStep.step_number",
    )

    __table_args__ = (Index("ix_workflows_user_status", "user_id", "status"),)

    def __repr__(self) -> str:
        return (
            f"<Workflow {self.workflow_id} title={self.workflow_title!r} " f"status={self.status}>"
        )

    @property
    def step_count(self) -> int:
        """Return the number of steps in this workflow."""
        return len(self.steps) if self.steps else 0

    @property
    def approved_step_count(self) -> int:
        """Return the number of approved steps."""
        if not self.steps:
            return 0
        return sum(1 for s in self.steps if s.review_status == ReviewStatus.APPROVED)

    @property
    def all_approved(self) -> bool:
        """Return True if all steps are approved."""
        return (
            all(s.review_status == ReviewStatus.APPROVED for s in self.steps)
            if self.steps
            else False
        )

    @property
    def all_reviewed(self) -> bool:
        """Return True if all steps have been reviewed (not PENDING)."""
        return (
            all(s.review_status != ReviewStatus.PENDING for s in self.steps) if self.steps else True
        )

    @property
    def evidence_coverage(self) -> float:
        """Return the proportion of steps with corroborated evidence."""
        if not self.steps:
            return 0.0
        corroborated = sum(1 for s in self.steps if s.evidence_type == EvidenceType.BOTH)
        return corroborated / len(self.steps)

    def to_dict(self) -> dict:
        """Convert workflow to dictionary representation."""
        return {
            "workflow_id": self.workflow_id,
            "workflow_title": self.workflow_title,
            "application_context": self.application_context,
            "overview": self.overview,
            "prerequisites": json.loads(self.prerequisites) if self.prerequisites else [],
            "required_permissions": (
                json.loads(self.required_permissions) if self.required_permissions else []
            ),
            "status": self.status.value,
            "step_count": self.step_count,
            "approved_step_count": self.approved_step_count,
            "all_approved": self.all_approved,
            "all_reviewed": self.all_reviewed,
            "evidence_coverage": round(self.evidence_coverage, 3),
            "estimated_completion": self.estimated_completion,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


# --- WorkflowStep Model ---


class WorkflowStep(TimestampMixin, Base):
    """Individual workflow step model.

    This is the canonical representation of a single workflow step,
    serving as the source of truth for all documentation generation,
    user review, and export functionality.
    """

    __tablename__ = "workflow_steps"

    step_id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    workflow_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("workflows.workflow_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    step_number: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )
    action_title: Mapped[str] = mapped_column(
        String(500),
        nullable=False,
    )
    detailed_instructions: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )
    interface_location: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
    )
    user_action: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
    )
    expected_result: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )
    start_timestamp: Mapped[float] = mapped_column(
        Float,
        nullable=False,
        default=0.0,
    )
    end_timestamp: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )
    transcript_evidence: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )
    screenshot_evidence: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )
    confidence_assessment: Mapped[float] = mapped_column(
        Float,
        nullable=False,
        default=0.5,
    )
    review_required: Mapped[bool] = mapped_column(
        default=True,
        nullable=False,
    )
    user_approved: Mapped[bool | None] = mapped_column(
        default=None,
        nullable=True,
    )
    review_status: Mapped[ReviewStatus] = mapped_column(
        SQLEnum(ReviewStatus, name="review_status", native_enum=False),
        default=ReviewStatus.PENDING,
        nullable=False,
    )
    review_notes: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    # --- Phase 3: Evidence-backed fields ---
    evidence_type: Mapped[EvidenceType] = mapped_column(
        SQLEnum(EvidenceType, name="evidence_type", native_enum=False),
        default=EvidenceType.UNCERTAIN,
        nullable=False,
    )
    evidence_completeness: Mapped[EvidenceCompleteness] = mapped_column(
        SQLEnum(EvidenceCompleteness, name="evidence_completeness", native_enum=False),
        default=EvidenceCompleteness.MINIMAL,
        nullable=False,
    )
    action_type: Mapped[ActionType] = mapped_column(
        SQLEnum(ActionType, name="action_type", native_enum=False),
        default=ActionType.UNCERTAIN,
        nullable=False,
    )
    uncertainty_explanation: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )
    missing_evidence: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )
    contradictory_evidence: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    # Relationship to parent workflow
    workflow: Mapped[Workflow] = Relationship(
        back_populates="steps",
        lazy="select",
    )

    # Relationship to annotations
    annotations: Mapped[list[FrameAnnotation]] = Relationship(
        back_populates="step",
        cascade="all, delete-orphan",
        lazy="select",
    )

    __table_args__ = (
        Index(
            "ix_workflow_steps_workflow_id_step_number",
            "workflow_id",
            "step_number",
            unique=True,
        ),
    )

    def __repr__(self) -> str:
        return (
            f"<WorkflowStep {self.step_id} number={self.step_number} "
            f"title={self.action_title[:30]!r} "
            f"evidence={self.evidence_type.value} "
            f"status={self.review_status}>"
        )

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

    @property
    def transcript_evidence_list(self) -> list[str]:
        """Return transcript evidence as a list."""
        import json

        if not self.transcript_evidence:
            return []
        try:
            return json.loads(self.transcript_evidence)
        except json.JSONDecodeError:
            return []

    @property
    def screenshot_evidence_list(self) -> list[str]:
        """Return screenshot evidence as a list."""
        import json

        if not self.screenshot_evidence:
            return []
        try:
            return json.loads(self.screenshot_evidence)
        except json.JSONDecodeError:
            return []

    @property
    def missing_evidence_list(self) -> list[str]:
        """Return missing evidence as a list."""
        import json

        if not self.missing_evidence:
            return []
        try:
            return json.loads(self.missing_evidence)
        except json.JSONDecodeError:
            return []

    @property
    def contradictory_evidence_list(self) -> list[str]:
        """Return contradictory evidence as a list."""
        import json

        if not self.contradictory_evidence:
            return []
        try:
            return json.loads(self.contradictory_evidence)
        except json.JSONDecodeError:
            return []

    def to_dict(self) -> dict:
        """Convert step to dictionary representation."""
        return {
            "step_id": self.step_id,
            "step_number": self.step_number,
            "action_title": self.action_title,
            "detailed_instructions": self.detailed_instructions,
            "interface_location": self.interface_location,
            "user_action": self.user_action,
            "expected_result": self.expected_result,
            "start_timestamp": self.start_timestamp,
            "end_timestamp": self.end_timestamp,
            "transcript_evidence": (
                json.loads(self.transcript_evidence) if self.transcript_evidence else []
            ),
            "screenshot_evidence": (
                json.loads(self.screenshot_evidence) if self.screenshot_evidence else []
            ),
            "confidence_assessment": self.confidence_assessment,
            "confidence_level": self.confidence_level.value,
            "review_required": self.review_required,
            "user_approved": self.user_approved,
            "review_status": self.review_status.value,
            "review_notes": self.review_notes,
            "evidence_type": self.evidence_type.value,
            "evidence_completeness": self.evidence_completeness.value,
            "action_type": self.action_type.value,
            "uncertainty_explanation": self.uncertainty_explanation,
            "missing_evidence": (
                json.loads(self.missing_evidence) if self.missing_evidence else []
            ),
            "contradictory_evidence": (
                json.loads(self.contradictory_evidence) if self.contradictory_evidence else []
            ),
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }

    def update_from_edit(
        self,
        edit_data: dict,
    ) -> None:
        """Update step fields from a user edit dict.

        Only updates fields that are present in the edit data,
        preserving existing values for fields that are omitted.
        """
        allowed_fields = {
            "action_title",
            "detailed_instructions",
            "interface_location",
            "user_action",
            "expected_result",
            "confidence_assessment",
            "review_required",
            "user_approved",
            "review_status",
            "review_notes",
            # Phase 3 fields that users might edit
            "uncertainty_explanation",
        }

        for field, value in edit_data.items():
            if field in allowed_fields:
                setattr(self, field, value)

        # If user edits an approved step, mark as EDITED
        if self.review_status == ReviewStatus.APPROVED:
            self.review_status = ReviewStatus.EDITED

        # Update timestamp
        self.updated_at = datetime.now(UTC)

    @classmethod
    def from_inferred_step(cls, inferred_step: InferredStep, workflow_id: str) -> WorkflowStep:
        """Create a WorkflowStep from an InferredStep (multimodal reasoning output).

        This is the primary factory method for creating steps from the pipeline.
        """
        import json

        step = cls(
            step_id=inferred_step.step_id,
            workflow_id=workflow_id,
            step_number=inferred_step.step_number,
            action_title=inferred_step.action_title,
            detailed_instructions=inferred_step.detailed_instructions,
            interface_location=inferred_step.interface_location,
            user_action=inferred_step.user_action,
            expected_result=inferred_step.expected_result,
            start_timestamp=inferred_step.start_timestamp,
            end_timestamp=inferred_step.end_timestamp,
            transcript_evidence=json.dumps(inferred_step.transcript_evidence),
            screenshot_evidence=json.dumps(inferred_step.screenshot_evidence),
            confidence_assessment=inferred_step.confidence_assessment,
            review_required=inferred_step.review_required,
            user_approved=inferred_step.user_approved,
            review_status=ReviewStatus.PENDING,
            evidence_type=cls._map_action_type_to_evidence(inferred_step.action_type),
            evidence_completeness=cls._compute_evidence_completeness(inferred_step),
            action_type=cls._map_action_type(inferred_step.action_type),
            uncertainty_explanation=inferred_step.uncertainty_explanation,
            missing_evidence=(
                json.dumps(inferred_step.missing_evidence)
                if inferred_step.missing_evidence
                else None
            ),
            contradictory_evidence=(
                json.dumps(inferred_step.contradictory_evidence)
                if inferred_step.contradictory_evidence
                else None
            ),
        )
        return step

    @staticmethod
    def _map_action_type_to_evidence(action_type: str) -> EvidenceType:
        """Map action type to evidence type."""
        mapping = {
            "explicit_audio": EvidenceType.AUDIO,
            "explicit_visual": EvidenceType.VISUAL,
            "corroborated": EvidenceType.BOTH,
            "inferred": EvidenceType.INFERRED,
            "uncertain": EvidenceType.UNCERTAIN,
            "both": EvidenceType.BOTH,
        }
        return mapping.get(action_type, EvidenceType.UNCERTAIN)

    @staticmethod
    def _map_action_type(action_type: str) -> ActionType:
        """Map string action type to ActionType enum."""
        try:
            return ActionType(action_type)
        except ValueError:
            return ActionType.UNCERTAIN

    @staticmethod
    def _compute_evidence_completeness(inferred_step: InferredStep) -> EvidenceCompleteness:
        """Compute evidence completeness from step data."""
        has_audio = bool(inferred_step.transcript_evidence)
        has_visual = bool(inferred_step.screenshot_evidence)

        if not has_audio and not has_visual:
            return EvidenceCompleteness.MINIMAL
        if has_audio and has_visual:
            if inferred_step.action_type == "corroborated":
                return EvidenceCompleteness.COMPLETE
            if inferred_step.action_type == "contradictory":
                return EvidenceCompleteness.CONFLICTING
            return EvidenceCompleteness.COMPLETE
        if has_audio:
            return EvidenceCompleteness.PARTIAL_AUDIO
        return EvidenceCompleteness.PARTIAL_VISUAL


# --- Helper Functions ---


def compute_confidence_level(
    confidence_score: float,
) -> ConfidenceLevel:
    """Convert a numeric confidence score to a ConfidenceLevel enum value."""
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


def evaluate_step_bulk_approval_eligibility(
    step: WorkflowStep,
) -> tuple[bool, str | None, str | None]:
    """Determine whether a workflow step is eligible for bulk approval.

    Returns ``(eligible, reason_code, reason)``. Uncertain steps, steps flagged
    as requiring manual review, rejected steps, conflicting steps, low-confidence
    steps, and already-approved steps are skipped with an explicit reason.
    """
    if step.review_status == ReviewStatus.APPROVED:
        return False, "already_approved", "Step is already approved"
    if step.review_status == ReviewStatus.REJECTED:
        return (
            False,
            "rejected",
            "Rejected steps require explicit individual review before approval",
        )
    if step.review_required:
        return False, "review_required", "Step is explicitly flagged as requiring manual review"
    if (
        step.action_type in (ActionType.UNCERTAIN, ActionType.INFERRED)
        or step.evidence_type in (EvidenceType.UNCERTAIN, EvidenceType.INFERRED)
        or step.evidence_completeness == EvidenceCompleteness.CONFLICTING
        or bool(step.uncertainty_explanation)
        or bool(step.contradictory_evidence_list)
    ):
        return (
            False,
            "uncertain",
            "Step has uncertain or conflicting evidence and requires manual review",
        )
    if step.confidence_assessment < 0.5:
        return (
            False,
            "low_confidence",
            "Step confidence is below the automatic approval threshold",
        )
    return True, None, None


def compute_overall_review_status(
    steps: list[WorkflowStep],
) -> WorkflowStatus:
    """Compute the overall workflow review status based on step statuses.

    Args:
        steps: List of WorkflowStep instances.

    Returns:
        The overall WorkflowStatus.
    """
    if not steps:
        return WorkflowStatus.DRAFT

    all_approved = all(s.review_status == ReviewStatus.APPROVED for s in steps)
    any_rejected = any(s.review_status == ReviewStatus.REJECTED for s in steps)
    all_reviewed = all(s.review_status != ReviewStatus.PENDING for s in steps)

    if all_approved:
        return WorkflowStatus.FULLY_APPROVED
    elif any_rejected or all_reviewed:
        return WorkflowStatus.PARTIALLY_APPROVED
    elif any(s.review_status == ReviewStatus.PENDING for s in steps):
        return WorkflowStatus.PENDING_REVIEW
    else:
        return WorkflowStatus.PENDING_REVIEW
