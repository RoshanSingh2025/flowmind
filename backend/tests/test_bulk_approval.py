"""Tests for bulk workflow step approval endpoint, eligibility, atomicity, and status."""

from __future__ import annotations

import hashlib
import uuid

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.upload import Upload, UploadStatus
from app.models.user import User, UserRole
from app.models.workflow import (
    ActionType,
    EvidenceCompleteness,
    EvidenceType,
    ReviewStatus,
    WorkflowStatus,
)
from app.repositories.workflow_repository import WorkflowRepository
from app.services.auth_service import AuthService

pytestmark = pytest.mark.asyncio


async def _seed_upload_with_workflow(
    db_session: AsyncSession,
    owner: User,
    step_configs: list[dict],
) -> tuple[Upload, str]:
    repo = WorkflowRepository(db_session)
    workflow = await repo.create_workflow(
        title="Bulk Approval Test Workflow",
        application_context="TestApp",
        user_id=owner.id,
    )

    for idx, cfg in enumerate(step_configs, start=1):
        await repo.add_step(
            workflow_id=workflow.workflow_id,
            step_data={
                "step_id": cfg.get("step_id", f"step_{idx:03d}_{uuid.uuid4().hex[:6]}"),
                "step_number": idx,
                "action_title": cfg.get("action_title", f"Step {idx}"),
                "detailed_instructions": cfg.get("detailed_instructions", f"Instructions {idx}"),
                "interface_location": cfg.get("interface_location", "Main Menu"),
                "user_action": cfg.get("user_action", f"Click item {idx}"),
                "expected_result": cfg.get("expected_result", f"Screen updates {idx}"),
                "start_timestamp": float(idx * 2),
                "end_timestamp": float(idx * 2 + 1),
                "transcript_evidence": [f"Transcript line {idx}"],
                "screenshot_evidence": ["frame_0"],
                "confidence_assessment": cfg.get("confidence_assessment", 0.9),
                "review_required": cfg.get("review_required", False),
                "user_approved": cfg.get("user_approved"),
                "review_status": cfg.get("review_status", ReviewStatus.PENDING),
                "evidence_type": cfg.get("evidence_type", EvidenceType.BOTH),
                "evidence_completeness": cfg.get(
                    "evidence_completeness", EvidenceCompleteness.COMPLETE
                ),
                "action_type": cfg.get("action_type", ActionType.CORROBORATED),
                "uncertainty_explanation": cfg.get("uncertainty_explanation"),
                "contradictory_evidence": cfg.get("contradictory_evidence", []),
            },
        )

    upload = Upload(
        id=uuid.uuid4(),
        original_filename="bulk_demo.mp4",
        stored_filename=f"{uuid.uuid4()}.mp4",
        mime_type="video/mp4",
        file_size=1024,
        checksum=hashlib.sha256(uuid.uuid4().bytes).hexdigest(),
        status=UploadStatus.COMPLETED,
        user_id=owner.id,
        workflow_id=workflow.workflow_id,
    )
    db_session.add(upload)
    await db_session.commit()
    await db_session.refresh(upload)
    return upload, workflow.workflow_id


async def test_bulk_approve_requires_authentication(
    test_app: FastAPI,
    db_session: AsyncSession,
    test_user: User,
) -> None:
    from httpx import ASGITransport

    upload, _ = await _seed_upload_with_workflow(db_session, test_user, [{}])

    async with AsyncClient(
        transport=ASGITransport(app=test_app), base_url="http://testserver"
    ) as anon:
        resp = await anon.put(f"/api/v1/uploads/{upload.id}/workflow/approve-all")
        assert resp.status_code == 401

        bad_resp = await anon.put(
            f"/api/v1/uploads/{upload.id}/workflow/approve-all",
            headers={"Authorization": "Bearer invalid.jwt.token"},
        )
        assert bad_resp.status_code == 401


async def test_bulk_approve_enforces_ownership_and_missing_resources(
    test_app: FastAPI,
    client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
) -> None:
    from httpx import ASGITransport

    other_user = User(
        id=str(uuid.uuid4()),
        email=f"other-{uuid.uuid4().hex[:6]}@example.com",
        username=f"other_{uuid.uuid4().hex[:6]}",
        role=UserRole.USER,
        is_active=True,
    )
    other_user.set_password("StrongPassword123!")
    db_session.add(other_user)
    await db_session.commit()
    await db_session.refresh(other_user)

    upload, wf_id = await _seed_upload_with_workflow(
        db_session, test_user, [{"action_title": "Owner Step"}]
    )

    other_token = AuthService(get_settings()).create_access_token(
        user_id=other_user.id,
        username=other_user.username,
        role=other_user.role.value,
    )
    async with AsyncClient(
        transport=ASGITransport(app=test_app),
        base_url="http://testserver",
        headers={"Authorization": f"Bearer {other_token}"},
    ) as other_client:
        res = await other_client.put(f"/api/v1/uploads/{upload.id}/workflow/approve-all")
        assert res.status_code == 404

    # Verify owner's step was untouched
    steps, _ = await WorkflowRepository(db_session).get_workflow_steps(wf_id)
    assert steps[0].review_status == ReviewStatus.PENDING

    # Non-existent upload ID also returns 404
    missing_res = await client.put(f"/api/v1/uploads/{uuid.uuid4()}/workflow/approve-all")
    assert missing_res.status_code == 404


async def test_bulk_approve_skips_ineligible_steps_with_reasons(
    client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
) -> None:
    upload, wf_id = await _seed_upload_with_workflow(
        db_session,
        test_user,
        [
            {"step_id": "eligible_1", "action_title": "Click Open", "review_required": False},
            {
                "step_id": "eligible_2",
                "action_title": "Click Save",
                "review_required": False,
                "action_type": ActionType.EXPLICIT_AUDIO,
                "evidence_type": EvidenceType.AUDIO,
                "confidence_assessment": 0.78,
            },
            {
                "step_id": "flagged_review",
                "action_title": "Flagged Step",
                "review_required": True,
                "confidence_assessment": 0.9,
            },
            {
                "step_id": "uncertain_type",
                "action_title": "Uncertain Action",
                "review_required": False,
                "action_type": ActionType.UNCERTAIN,
                "uncertainty_explanation": "No visual match",
                "confidence_assessment": 0.72,
            },
            {
                "step_id": "inferred_type",
                "action_title": "Inferred Action",
                "review_required": False,
                "action_type": ActionType.INFERRED,
                "evidence_type": EvidenceType.INFERRED,
                "confidence_assessment": 0.75,
            },
            {
                "step_id": "low_conf",
                "action_title": "Low Confidence Step",
                "review_required": False,
                "confidence_assessment": 0.4,
            },
            {
                "step_id": "rejected_step",
                "action_title": "Rejected Step",
                "review_required": False,
                "review_status": ReviewStatus.REJECTED,
                "confidence_assessment": 0.95,
            },
        ],
    )

    resp = await client.put(
        f"/api/v1/uploads/{upload.id}/workflow/approve-all",
        json={"review_notes": "Bulk verified high-confidence steps"},
    )
    assert resp.status_code == 200
    body = resp.json()

    assert body["workflow_id"] == wf_id
    assert body["total_steps"] == 7
    assert body["approved_count"] == 2
    assert body["skipped_count"] == 5
    assert body["requires_review_count"] == 5
    assert body["already_approved_count"] == 0
    assert body["approved_step_ids"] == ["eligible_1", "eligible_2"]
    assert body["overall_review_status"] == WorkflowStatus.PARTIALLY_APPROVED.value

    skipped_by_id = {s["step_id"]: s for s in body["skipped_steps"]}
    assert skipped_by_id["flagged_review"]["reason_code"] == "review_required"
    assert skipped_by_id["uncertain_type"]["reason_code"] == "uncertain"
    assert skipped_by_id["inferred_type"]["reason_code"] == "uncertain"
    assert skipped_by_id["low_conf"]["reason_code"] == "low_confidence"
    assert skipped_by_id["rejected_step"]["reason_code"] == "rejected"
    assert all(s["reason"] for s in body["skipped_steps"])

    # Verify DB state persisted cleanly
    wf_repo = WorkflowRepository(db_session)
    steps, _ = await wf_repo.get_workflow_steps(wf_id)
    by_id = {s.step_id: s for s in steps}
    assert by_id["eligible_1"].review_status == ReviewStatus.APPROVED
    assert by_id["eligible_1"].user_approved is True
    assert by_id["eligible_1"].review_notes == "Bulk verified high-confidence steps"
    assert by_id["eligible_2"].review_status == ReviewStatus.APPROVED
    assert by_id["flagged_review"].review_status == ReviewStatus.PENDING
    assert by_id["uncertain_type"].review_status == ReviewStatus.PENDING
    assert by_id["rejected_step"].review_status == ReviewStatus.REJECTED


async def test_bulk_approve_atomicity_rolls_back_on_transaction_error(
    db_session: AsyncSession,
    test_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    upload, wf_id = await _seed_upload_with_workflow(
        db_session,
        test_user,
        [
            {"step_id": "atom_1", "action_title": "Step 1", "review_required": False},
            {"step_id": "atom_2", "action_title": "Step 2", "review_required": False},
        ],
    )

    repo = WorkflowRepository(db_session)

    async def _failing_flush(*args, **kwargs):
        raise RuntimeError("Simulated database failure during flush")

    monkeypatch.setattr(db_session, "flush", _failing_flush)

    with pytest.raises(RuntimeError, match="Simulated database failure"):
        await repo.bulk_approve_eligible_steps(wf_id, review_notes="Should rollback")

    # Verify zero partial approvals leaked after rollback
    wf = await repo.get_workflow(wf_id)
    assert wf is not None
    assert wf.status == WorkflowStatus.DRAFT  # Initial status preserved
    steps, _ = await repo.get_workflow_steps(wf_id)
    assert all(s.review_status == ReviewStatus.PENDING for s in steps)
    assert all(s.user_approved is None for s in steps)
    assert all(s.review_notes is None for s in steps)


async def test_bulk_approve_idempotent_on_repeated_requests_and_status_transitions(
    client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
) -> None:
    upload, wf_id = await _seed_upload_with_workflow(
        db_session,
        test_user,
        [
            {"step_id": "all_1", "action_title": "Click File", "review_required": False},
            {"step_id": "all_2", "action_title": "Select Export", "review_required": True},
        ],
    )

    # First bulk call approves only eligible all_1; all_2 stays pending review
    res1 = await client.put(f"/api/v1/uploads/{upload.id}/workflow/approve-all")
    assert res1.status_code == 200
    body1 = res1.json()
    assert body1["approved_count"] == 1
    assert body1["requires_review_count"] == 1
    assert body1["overall_review_status"] == WorkflowStatus.PENDING_REVIEW.value

    # Repeated bulk call immediately after does not re-approve or fail
    res2 = await client.put(f"/api/v1/uploads/{upload.id}/workflow/approve-all")
    assert res2.status_code == 200
    body2 = res2.json()
    assert body2["approved_count"] == 0
    assert body2["already_approved_count"] == 1
    assert body2["requires_review_count"] == 1
    assert body2["overall_review_status"] == WorkflowStatus.PENDING_REVIEW.value

    # Individually approve the review-required step -> workflow transitions to FULLY_APPROVED
    single_res = await client.put(
        f"/api/v1/uploads/{upload.id}/workflow/all_2/approve",
        json={"approved": True, "review_notes": "Manually checked"},
    )
    assert single_res.status_code == 200

    wf_res = await client.get(f"/api/v1/uploads/{upload.id}/workflow")
    assert wf_res.status_code == 200
    assert wf_res.json()["overall_review_status"] == WorkflowStatus.FULLY_APPROVED.value


async def test_bulk_approve_reaches_fully_approved_when_all_steps_eligible(
    client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
) -> None:
    upload, _ = await _seed_upload_with_workflow(
        db_session,
        test_user,
        [
            {"step_id": "e1", "action_title": "Open App", "review_required": False},
            {"step_id": "e2", "action_title": "Click Save", "review_required": False},
        ],
    )

    res = await client.put(f"/api/v1/uploads/{upload.id}/workflow/approve-all", json={})
    assert res.status_code == 200
    data = res.json()
    assert data["approved_count"] == 2
    assert data["skipped_count"] == 0
    assert data["overall_review_status"] == WorkflowStatus.FULLY_APPROVED.value

    # Subsequent GET confirms persisted workflow state
    wf = (await client.get(f"/api/v1/uploads/{upload.id}/workflow")).json()
    assert wf["overall_review_status"] == WorkflowStatus.FULLY_APPROVED.value
    assert all(step["review_status"] == "approved" for step in wf["steps"])
