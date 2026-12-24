"""Workflow repository — persistence access for workflow steps.

Manages storage and retrieval of canonical workflow data, including
steps, evidence, and review states. Uses SQLAlchemy for database
operations following the same patterns as the upload repository.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.models.workflow import (
    ActionType,
    EvidenceCompleteness,
    EvidenceType,
    ReviewStatus,
    Workflow,
    WorkflowStatus,
    WorkflowStep,
    compute_overall_review_status,
    evaluate_step_bulk_approval_eligibility,
)
from app.schemas.workflow_step import BulkApproveResponse, BulkApproveStepSummary


class WorkflowRepository:
    """Repository for workflow and workflow step data."""

    def __init__(self, session) -> None:
        self.session = session

    async def create_workflow(
        self,
        *,
        title: str,
        application_context: str | None = None,
        overview: str | None = None,
        prerequisites: list[str] | None = None,
        required_permissions: list[str] | None = None,
        user_id: str | None = None,
    ) -> Workflow:
        """Create a new workflow record."""
        workflow = Workflow(
            workflow_id=str(uuid.uuid4()),
            workflow_title=title,
            application_context=application_context,
            overview=overview,
            prerequisites=json.dumps(prerequisites) if prerequisites else None,
            required_permissions=json.dumps(required_permissions) if required_permissions else None,
            user_id=user_id or "system",
        )
        self.session.add(workflow)
        await self.session.commit()
        await self.session.refresh(workflow)
        return workflow

    async def get_workflow(self, workflow_id: str) -> Workflow | None:
        """Get a workflow by ID."""
        result = await self.session.execute(
            select(Workflow)
            .options(selectinload(Workflow.steps))
            .where(Workflow.workflow_id == workflow_id)
        )
        return result.scalar_one_or_none()

    async def list_workflows(
        self,
        *,
        limit: int = 100,
        offset: int = 0,
        status: WorkflowStatus | None = None,
        user_id: str | None = None,
    ) -> tuple[list[Workflow], int]:
        """List workflows with pagination."""
        count_query = select(func.count(Workflow.workflow_id))
        query = (
            select(Workflow)
            .options(selectinload(Workflow.steps))
            .order_by(Workflow.updated_at.desc(), Workflow.created_at.desc())
        )
        if status is not None:
            count_query = count_query.where(Workflow.status == status)
            query = query.where(Workflow.status == status)
        if user_id is not None:
            count_query = count_query.where(Workflow.user_id == user_id)
            query = query.where(Workflow.user_id == user_id)

        count_result = await self.session.execute(count_query)
        total = int(count_result.scalar() or 0)

        result = await self.session.execute(query.limit(limit).offset(offset))
        workflows = list(result.scalars().all())

        return workflows, total

    async def add_step(
        self,
        *,
        workflow_id: str,
        step_data: dict,
    ) -> WorkflowStep:
        """Add a step to a workflow.

        Args:
            workflow_id: The workflow UUID.
            step_data: Dictionary with step data.

        Returns:
            The created WorkflowStep instance.
        """
        step_number = step_data.get("step_number", 1)

        step = WorkflowStep(
            step_id=step_data.get("step_id") or str(uuid.uuid4()),
            workflow_id=workflow_id,
            step_number=step_number,
            action_title=step_data.get("action_title", ""),
            detailed_instructions=step_data.get("detailed_instructions", ""),
            interface_location=step_data.get("interface_location"),
            user_action=step_data.get("user_action", ""),
            expected_result=step_data.get("expected_result", ""),
            start_timestamp=step_data.get("start_timestamp", 0.0),
            end_timestamp=step_data.get("end_timestamp"),
            transcript_evidence=json.dumps(step_data.get("transcript_evidence", [])),
            screenshot_evidence=json.dumps(step_data.get("screenshot_evidence", [])),
            confidence_assessment=step_data.get("confidence_assessment", 0.5),
            review_required=step_data.get("review_required", True),
            user_approved=step_data.get("user_approved"),
            review_status=ReviewStatus(step_data.get("review_status", ReviewStatus.PENDING)),
            review_notes=step_data.get("review_notes"),
            # Phase 3 fields
            evidence_type=EvidenceType(step_data.get("evidence_type", EvidenceType.UNCERTAIN)),
            evidence_completeness=EvidenceCompleteness(
                step_data.get("evidence_completeness", EvidenceCompleteness.MINIMAL)
            ),
            action_type=ActionType(step_data.get("action_type", ActionType.UNCERTAIN)),
            uncertainty_explanation=step_data.get("uncertainty_explanation"),
            missing_evidence=(
                json.dumps(step_data.get("missing_evidence", []))
                if step_data.get("missing_evidence")
                else None
            ),
            contradictory_evidence=(
                json.dumps(step_data.get("contradictory_evidence", []))
                if step_data.get("contradictory_evidence")
                else None
            ),
        )

        self.session.add(step)
        await self.session.commit()
        await self.session.refresh(step)
        parent_workflow = await self.session.get(Workflow, workflow_id)
        if parent_workflow is not None:
            await self.session.refresh(parent_workflow, attribute_names=["steps"])
        return step

    async def get_workflow_steps(
        self,
        workflow_id: str,
        *,
        include_review_status: bool = True,
    ) -> tuple[list[WorkflowStep], int]:
        """Get all steps for a workflow, ordered by step number.

        Args:
            workflow_id: The workflow UUID.
            include_review_status: Whether to include review status information.

        Returns:
            Tuple of (steps list, total count).
        """
        # Verify workflow exists
        workflow_result = await self.session.execute(
            select(Workflow).where(Workflow.workflow_id == workflow_id)
        )
        workflow = workflow_result.scalar_one_or_none()
        if workflow is None:
            return [], 0

        # Query steps ordered by step number
        result = await self.session.execute(
            select(WorkflowStep)
            .where(WorkflowStep.workflow_id == workflow_id)
            .order_by(WorkflowStep.step_number.asc(), WorkflowStep.step_id.asc())
        )
        steps = list(result.scalars().all())

        return steps, len(steps)

    async def update_step(
        self,
        workflow_id: str,
        step_id: str,
        step_update: Any,
        *,
        auto_commit: bool = True,
    ) -> WorkflowStep | None:
        """Update a workflow step with user edits, supporting explicit null clearing.

        When `auto_commit=False`, flushes changes without committing so callers
        can atomically update parent workflow status and timestamps in one transaction.
        """
        workflow_result = await self.session.execute(
            select(Workflow).where(Workflow.workflow_id == workflow_id)
        )
        workflow = workflow_result.scalar_one_or_none()
        if workflow is None:
            return None

        result = await self.session.execute(
            select(WorkflowStep).where(
                WorkflowStep.workflow_id == workflow_id,
                WorkflowStep.step_id == step_id,
            )
        )
        step = result.scalar_one_or_none()
        if step is None:
            return None

        if hasattr(step_update, "model_dump"):
            # Preserve explicitly provided nulls for nullable fields so edits can clear values.
            update_data = step_update.model_dump(exclude_unset=True)
        elif isinstance(step_update, dict):
            update_data = dict(step_update)
        else:
            update_data = {
                k: getattr(step_update, k)
                for k in dir(step_update)
                if not k.startswith("_")
                and not callable(getattr(step_update, k))
                and getattr(step_update, k) is not None
            }

        json_list_fields = {
            "transcript_evidence",
            "screenshot_evidence",
            "missing_evidence",
            "contradictory_evidence",
        }
        nullable_fields = {
            "detailed_instructions",
            "interface_location",
            "user_action",
            "expected_result",
            "end_timestamp",
            "user_approved",
            "review_notes",
            "uncertainty_explanation",
            "missing_evidence",
            "contradictory_evidence",
        }
        editable_content_fields = {
            "action_title",
            "detailed_instructions",
            "interface_location",
            "user_action",
            "expected_result",
        }

        applied_fields: set[str] = set()
        for field, value in update_data.items():
            if not hasattr(step, field):
                continue
            if value is None and field not in nullable_fields:
                continue
            if field in json_list_fields:
                value = json.dumps(value) if isinstance(value, list) else None
            elif field == "review_status" and isinstance(value, str):
                value = ReviewStatus(value)
            setattr(step, field, value)
            applied_fields.add(field)

        if (
            "review_status" not in applied_fields
            and update_data.get("user_approved") is True
            and update_data.get("review_required") is False
        ):
            step.review_status = ReviewStatus.APPROVED
        elif (
            "review_status" not in applied_fields
            and step.review_status == ReviewStatus.APPROVED
            and any(f in applied_fields for f in editable_content_fields)
        ):
            step.review_status = ReviewStatus.EDITED
            step.user_approved = None
            step.review_required = True

        now = datetime.now(UTC)
        step.updated_at = now
        workflow.updated_at = now

        if auto_commit:
            await self.session.commit()
            await self.session.refresh(step)
        else:
            await self.session.flush()
        return step

    async def reorder_steps(
        self,
        workflow_id: str,
        step_ids: list[str],
    ) -> list[WorkflowStep]:
        """Reorder workflow steps.

        Args:
            workflow_id: The workflow UUID.
            step_ids: List of step IDs in the new order.

        Returns:
            Updated list of steps in new order.
        """
        for new_order, step_id in enumerate(step_ids, start=1):
            result = await self.session.execute(
                select(WorkflowStep).where(
                    WorkflowStep.workflow_id == workflow_id,
                    WorkflowStep.step_id == step_id,
                )
            )
            step = result.scalar_one_or_none()
            if step:
                step.step_number = new_order

        await self.session.commit()

        # Return steps in new order
        steps, _ = await self.get_workflow_steps(workflow_id)
        return steps

    async def bulk_update_review_status(
        self,
        workflow_id: str,
        step_updates: list[dict],
    ) -> list[WorkflowStep]:
        """Bulk update review status for multiple steps.

        Args:
            workflow_id: The workflow UUID.
            step_updates: List of dicts with step_id and new review_status.

        Returns:
            List of updated steps.
        """
        updated_steps = []
        for update in step_updates:
            step_id = update.get("step_id")
            new_status = update.get("review_status")
            if not step_id or not new_status:
                continue

            result = await self.session.execute(
                select(WorkflowStep).where(
                    WorkflowStep.workflow_id == workflow_id,
                    WorkflowStep.step_id == step_id,
                )
            )
            step = result.scalar_one_or_none()
            if step:
                step.review_status = ReviewStatus(new_status)
                if "review_notes" in update:
                    step.review_notes = update["review_notes"]
                if "user_approved" in update:
                    step.user_approved = update["user_approved"]
                step.updated_at = datetime.now(UTC)
                updated_steps.append(step)

        await self.session.commit()

        for step in updated_steps:
            await self.session.refresh(step)

        return updated_steps

    async def bulk_approve_eligible_steps(
        self,
        workflow_id: str,
        *,
        review_notes: str | None = None,
    ) -> BulkApproveResponse | None:
        """Atomically approve all eligible steps in a workflow in one transaction."""
        workflow_result = await self.session.execute(
            select(Workflow).where(Workflow.workflow_id == workflow_id)
        )
        workflow = workflow_result.scalar_one_or_none()
        if workflow is None:
            return None

        steps_result = await self.session.execute(
            select(WorkflowStep)
            .where(WorkflowStep.workflow_id == workflow_id)
            .order_by(WorkflowStep.step_number.asc(), WorkflowStep.step_id.asc())
        )
        steps = list(steps_result.scalars().all())

        eligible_steps: list[WorkflowStep] = []
        skipped_summaries: list[BulkApproveStepSummary] = []
        already_approved_count = 0
        requires_review_count = 0

        for step in steps:
            eligible, reason_code, reason = evaluate_step_bulk_approval_eligibility(step)
            if eligible:
                eligible_steps.append(step)
            else:
                if reason_code == "already_approved":
                    already_approved_count += 1
                else:
                    requires_review_count += 1
                skipped_summaries.append(
                    BulkApproveStepSummary(
                        step_id=step.step_id,
                        step_number=step.step_number,
                        action_title=step.action_title,
                        status=step.review_status,
                        reason_code=reason_code,
                        reason=reason,
                    )
                )

        now = datetime.now(UTC)
        try:
            for step in eligible_steps:
                step.review_status = ReviewStatus.APPROVED
                step.user_approved = True
                if review_notes is not None:
                    step.review_notes = review_notes
                step.updated_at = now

            workflow.status = compute_overall_review_status(steps)
            workflow.updated_at = now

            await self.session.flush()
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise

        await self.session.refresh(workflow)
        for step in eligible_steps:
            await self.session.refresh(step)

        approved_summaries = [
            BulkApproveStepSummary(
                step_id=step.step_id,
                step_number=step.step_number,
                action_title=step.action_title,
                status=step.review_status,
            )
            for step in eligible_steps
        ]

        total_steps = len(steps)
        approved_count = len(approved_summaries)
        skipped_count = len(skipped_summaries)

        if total_steps == 0:
            message = "Workflow has no steps to approve."
        elif approved_count > 0 and requires_review_count == 0:
            message = f"Approved {approved_count} step(s). Workflow is now fully approved."
        elif approved_count > 0 and requires_review_count > 0:
            message = (
                f"Approved {approved_count} eligible step(s); "
                f"{requires_review_count} step(s) require manual review."
            )
        elif already_approved_count == total_steps:
            message = "All steps in this workflow are already approved."
        elif requires_review_count > 0:
            message = (
                f"No eligible steps approved; "
                f"{requires_review_count} step(s) require manual review."
            )
        else:
            message = "No eligible steps available for approval."

        return BulkApproveResponse(
            workflow_id=workflow.workflow_id,
            overall_review_status=workflow.status,
            total_steps=total_steps,
            approved_count=approved_count,
            skipped_count=skipped_count,
            requires_review_count=requires_review_count,
            already_approved_count=already_approved_count,
            approved_step_ids=[s.step_id for s in approved_summaries],
            approved_steps=approved_summaries,
            skipped_steps=skipped_summaries,
            message=message,
        )

    def _serialize_steps_for_storage(self, steps: list[object]) -> str:
        """Serialize workflow steps to JSON string for storage.

        Args:
            steps: List of step objects or dictionaries.

        Returns:
            JSON string representation.
        """
        data = []
        for step in steps:
            if hasattr(step, "model_dump"):
                # Pydantic model
                d = step.model_dump()
            elif isinstance(step, dict):
                d = step
            else:
                continue

            # Convert datetime objects to ISO strings
            if "created_at" in d and isinstance(d["created_at"], datetime):
                d["created_at"] = d["created_at"].isoformat()
            if "updated_at" in d and isinstance(d["updated_at"], datetime):
                d["updated_at"] = d["updated_at"].isoformat()

            data.append(d)

        return json.dumps(data, default=str)
