"""Mission 2 regression tests: documentation regeneration, durable jobs, and security fixes."""

from __future__ import annotations

import asyncio
import json
import uuid
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.deps import get_document_generation_service
from app.core.config import get_settings
from app.models.job import ProcessingJob, ProcessingJobStatus
from app.models.upload import Upload, UploadStatus
from app.models.user import User, UserRole
from app.models.workflow import (
    ActionType,
    EvidenceCompleteness,
    EvidenceType,
    ReviewStatus,
    Workflow,
    WorkflowStatus,
    WorkflowStep,
)
from app.repositories.job_repository import ProcessingJobRepository
from app.repositories.upload_repository import UploadRepository
from app.services.auth_service import AuthService
from app.services.document_generation_service import (
    DocumentGenerationError,
    GeneratedDocuments,
)
from app.services.upload_service import UploadService


class _FakeDocService:
    def __init__(self, result: GeneratedDocuments | Exception) -> None:
        self.result = result
        self.calls: list[tuple[str, str | None]] = []

    async def generate(
        self, transcript: str, *, workflow_context: str | None = None
    ) -> GeneratedDocuments:
        self.calls.append((transcript, workflow_context))
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


async def _seed_upload_with_workflow(
    db_session: AsyncSession,
    user: User,
    *,
    with_docs: bool = True,
) -> tuple[Upload, Workflow]:
    upload_id = uuid.uuid4()
    workflow = Workflow(
        workflow_id=str(uuid.uuid4()),
        workflow_title="Billing Export Walkthrough",
        application_context="Admin Console",
        overview="Export invoice CSV",
        status=WorkflowStatus.PARTIALLY_APPROVED,
        user_id=user.id,
    )
    db_session.add(workflow)
    await db_session.flush()

    step1 = WorkflowStep(
        step_id=str(uuid.uuid4()),
        workflow_id=workflow.workflow_id,
        step_number=1,
        action_title="Open Reports menu",
        detailed_instructions="Click Reports in the left sidebar (edited by reviewer).",
        interface_location="Left Sidebar",
        user_action="Click Reports",
        expected_result="Reports panel opens",
        start_timestamp=1.5,
        end_timestamp=3.5,
        transcript_evidence=json.dumps(["Click Reports on the left."]),
        screenshot_evidence=json.dumps(["frame_000001"]),
        confidence_assessment=0.92,
        review_required=False,
        user_approved=True,
        review_status=ReviewStatus.APPROVED,
        review_notes="Confirmed UI label matches screenshot.",
        evidence_type=EvidenceType.BOTH,
        evidence_completeness=EvidenceCompleteness.COMPLETE,
        action_type=ActionType.CORROBORATED,
    )
    step2 = WorkflowStep(
        step_id=str(uuid.uuid4()),
        workflow_id=workflow.workflow_id,
        step_number=2,
        action_title="Select CSV format",
        detailed_instructions="Choose CSV in the export dropdown.",
        interface_location="Export Modal",
        user_action="Select CSV",
        expected_result="CSV selected",
        start_timestamp=4.0,
        end_timestamp=6.5,
        transcript_evidence=json.dumps(["Then pick CSV."]),
        screenshot_evidence=json.dumps([]),
        confidence_assessment=0.52,
        review_required=True,
        user_approved=None,
        review_status=ReviewStatus.EDITED,
        review_notes="Confirm dropdown label visually.",
        evidence_type=EvidenceType.AUDIO,
        evidence_completeness=EvidenceCompleteness.PARTIAL_AUDIO,
        action_type=ActionType.UNCERTAIN,
        uncertainty_explanation="Visual frame did not capture dropdown open state.",
        missing_evidence=json.dumps(["Screenshot of open dropdown"]),
        contradictory_evidence=json.dumps(["Audio mentions CSV while frame shows PDF button"]),
    )
    db_session.add_all([step1, step2])

    upload = Upload(
        id=upload_id,
        original_filename="billing.mp4",
        stored_filename=f"{upload_id}.mp4",
        mime_type="video/mp4",
        file_size=1234,
        checksum="deadbeef" * 8,
        status=UploadStatus.COMPLETED,
        user_id=user.id,
        workflow_id=workflow.workflow_id,
        transcript="Click Reports on the left. Then pick CSV.",
        documentation_markdown="# Old Doc" if with_docs else None,
        sop_markdown="1. Old SOP" if with_docs else None,
        faq_markdown="- Old FAQ" if with_docs else None,
        summary_markdown="Old summary." if with_docs else None,
    )
    db_session.add(upload)
    await db_session.commit()
    return upload, workflow


@pytest.mark.asyncio
async def test_regenerate_documentation_requires_confirm_and_uses_canonical_steps(
    test_app,
    client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
) -> None:
    upload, workflow = await _seed_upload_with_workflow(db_session, test_user, with_docs=True)
    fake_docs = _FakeDocService(
        GeneratedDocuments(
            documentation="# New Canonical Documentation",
            sop="1. Open Reports menu\n2. Select CSV format",
            faq="- Q: What needs review?\n  A: Dropdown label in Step 2.",
            summary="Regenerated summary preserving step uncertainty.",
        )
    )
    test_app.dependency_overrides[get_document_generation_service] = lambda: fake_docs

    # Missing confirm_overwrite must fail with 409 without calling Gemini
    conflict = await client.post(
        f"/api/v1/uploads/{upload.id}/documentation/regenerate",
        json={"confirm_overwrite": False},
    )
    assert conflict.status_code == 409
    assert fake_docs.calls == []

    # Confirmed regeneration succeeds and passes full canonical metadata
    response = await client.post(
        f"/api/v1/uploads/{upload.id}/documentation/regenerate",
        json={"confirm_overwrite": True},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["workflow_id"] == workflow.workflow_id
    assert body["steps_used"] == 2
    assert body["approved_steps_count"] == 1
    assert body["uncertain_steps_count"] == 1
    assert body["documentation"] == "# New Canonical Documentation"

    assert len(fake_docs.calls) == 1
    transcript_arg, context_arg = fake_docs.calls[0]
    assert "Click Reports" in transcript_arg
    assert context_arg is not None
    assert "edited by reviewer" in context_arg
    assert "Review status: approved (user_approved: approved)" in context_arg
    assert "Confirmed UI label matches screenshot." in context_arg
    assert "Review status: edited (user_approved: unreviewed)" in context_arg
    assert "frame_000001" in context_arg
    assert "Visual frame did not capture dropdown open state." in context_arg
    assert "Screenshot of open dropdown" in context_arg
    assert "Audio mentions CSV while frame shows PDF button" in context_arg

    await db_session.refresh(upload)
    assert upload.documentation_markdown == "# New Canonical Documentation"
    assert "Open Reports menu" in (upload.sop_markdown or "")
    assert "Select CSV format" in (upload.sop_markdown or "")
    assert "Confirmed UI label matches screenshot." in (upload.sop_markdown or "")
    assert "Visual frame did not capture dropdown open state." in (upload.sop_markdown or "")
    assert upload.faq_markdown == "- Q: What needs review?\n  A: Dropdown label in Step 2."
    assert upload.summary_markdown == "Regenerated summary preserving step uncertainty."


@pytest.mark.asyncio
async def test_regenerate_documentation_preserves_existing_on_gemini_failure_and_checks_ownership(
    test_app,
    client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
) -> None:
    upload, _ = await _seed_upload_with_workflow(db_session, test_user, with_docs=True)
    failing_docs = _FakeDocService(DocumentGenerationError("503 upstream overloaded"))
    test_app.dependency_overrides[get_document_generation_service] = lambda: failing_docs

    failed = await client.post(
        f"/api/v1/uploads/{upload.id}/documentation/regenerate",
        json={"confirm_overwrite": True},
    )
    assert failed.status_code == 502

    await db_session.refresh(upload)
    assert upload.documentation_markdown == "# Old Doc"
    assert upload.sop_markdown == "1. Old SOP"
    assert upload.faq_markdown == "- Old FAQ"
    assert upload.summary_markdown == "Old summary."

    # Cross-user access must return 404
    other_user = User(
        id=str(uuid.uuid4()),
        email="other-regen@example.com",
        username="otherregen",
        role=UserRole.USER,
        is_active=True,
    )
    other_user.set_password("StrongPassword123!")
    db_session.add(other_user)
    await db_session.commit()

    other_token = AuthService(get_settings()).create_access_token(
        user_id=other_user.id,
        username=other_user.username,
        role=other_user.role.value,
    )
    transport = ASGITransport(app=test_app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as anon:
        unauth = await anon.post(
            f"/api/v1/uploads/{upload.id}/documentation/regenerate",
            json={"confirm_overwrite": True},
        )
        assert unauth.status_code == 401
        cross = await anon.post(
            f"/api/v1/uploads/{upload.id}/documentation/regenerate",
            headers={"Authorization": f"Bearer {other_token}"},
            json={"confirm_overwrite": True},
        )
        assert cross.status_code == 404


@pytest.mark.asyncio
async def test_processing_job_atomic_claim_dedup_retry_and_recovery(
    db_session: AsyncSession,
    test_user: User,
) -> None:
    upload_id = uuid.uuid4()
    upload = Upload(
        id=upload_id,
        original_filename="job-test.mp4",
        stored_filename=f"{upload_id}.mp4",
        mime_type="video/mp4",
        file_size=500,
        checksum="abcd1234" * 8,
        status=UploadStatus.UPLOADED,
        user_id=test_user.id,
    )
    db_session.add(upload)
    await db_session.commit()

    repo = ProcessingJobRepository(db_session)

    # First enqueue creates job; second enqueue returns existing active job (duplicate guard)
    job1, created1 = await repo.enqueue_for_upload(
        upload_id=upload_id, user_id=test_user.id, max_attempts=2
    )
    job2, created2 = await repo.enqueue_for_upload(
        upload_id=upload_id, user_id=test_user.id, max_attempts=2
    )
    assert created1 is True
    assert created2 is False
    assert job1.job_id == job2.job_id

    # First claim succeeds; second claim fails
    assert await repo.claim_job(job1.job_id, worker_id="worker-a") is True
    assert await repo.claim_job(job1.job_id, worker_id="worker-b") is False

    # Stage update clamps bounds
    await repo.update_stage(job1.job_id, stage="transcription", progress_percent=145)
    updated = await repo.get_by_id(job1.job_id)
    assert updated is not None
    assert updated.current_stage == "transcription"
    assert updated.progress_percent == 100
    assert updated.attempt_count == 1

    # Retryable failure re-queues when attempts remain
    status_after_fail1 = await repo.mark_failed(
        job1.job_id, error="transient ffmpeg error", requeue_if_retryable=True
    )
    assert status_after_fail1 == ProcessingJobStatus.QUEUED

    # Second claim uses claim_next_queued and reaches max_attempts=2
    reclaimed = await repo.claim_next_queued(worker_id="worker-c")
    assert reclaimed is not None
    assert reclaimed.job_id == job1.job_id
    assert reclaimed.attempt_count == 2

    # Crash recovery with requeue=True marks exhausted job FAILED cleanly
    recovered = await repo.recover_stale_jobs(requeue=True)
    assert recovered == 1
    after_recovery = await repo.get_by_id(job1.job_id)
    assert after_recovery is not None
    assert after_recovery.status == ProcessingJobStatus.FAILED

    # After terminal failure, a fresh job can be enqueued cleanly
    job3, created3 = await repo.enqueue_for_upload(
        upload_id=upload_id, user_id=test_user.id, max_attempts=2
    )
    assert created3 is True
    assert job3.job_id != job1.job_id

    # Non-requeue startup recovery transitions queued job to FAILED
    assert await repo.recover_stale_jobs(requeue=False) == 1
    final_job3 = await repo.get_by_id(job3.job_id)
    assert final_job3 is not None
    assert final_job3.status == ProcessingJobStatus.FAILED


@pytest.mark.asyncio
async def test_upload_creates_processing_job_and_job_endpoint_enforces_ownership(
    test_app,
    client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from app.api.v1.endpoints import upload as upload_endpoint

    async def _noop_pipeline(*args, **kwargs) -> None:
        return None

    monkeypatch.setattr(upload_endpoint, "run_pipeline_in_background", _noop_pipeline)

    settings = get_settings().model_copy(update={"upload_dir": tmp_path})
    from app.core.config import get_settings as orig_get_settings

    test_app.dependency_overrides[orig_get_settings] = lambda: settings

    res = await client.post(
        "/api/v1/uploads",
        files={"file": ("sample.mp4", b"fake mp4 video bytes", "video/mp4")},
    )
    assert res.status_code == 201
    upload_id = res.json()["upload_id"]

    job_res = await client.get(f"/api/v1/uploads/{upload_id}/job")
    assert job_res.status_code == 200
    job_body = job_res.json()
    assert job_body["upload_id"] == upload_id
    assert job_body["status"] == "queued"
    assert job_body["current_stage"] == "queued"
    assert job_body["progress_percent"] == 0

    rows = (
        (
            await db_session.execute(
                select(ProcessingJob).where(ProcessingJob.upload_id == uuid.UUID(upload_id))
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == 1

    # Unowned access returns 404
    other_user = User(
        id=str(uuid.uuid4()),
        email="other-job@example.com",
        username="otherjob",
        role=UserRole.USER,
        is_active=True,
    )
    other_user.set_password("StrongPassword123!")
    db_session.add(other_user)
    await db_session.commit()
    other_token = AuthService(settings).create_access_token(
        user_id=other_user.id,
        username=other_user.username,
        role=other_user.role.value,
    )
    transport = ASGITransport(app=test_app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as other_client:
        denied = await other_client.get(
            f"/api/v1/uploads/{upload_id}/job",
            headers={"Authorization": f"Bearer {other_token}"},
        )
        assert denied.status_code == 404


@pytest.mark.asyncio
async def test_refresh_token_rotation_is_atomic_and_rejects_reuse(
    test_app,
    tmp_path: Path,
) -> None:
    from collections.abc import AsyncGenerator

    from sqlalchemy.ext.asyncio import create_async_engine

    from app.database.base import Base
    from app.database.session import get_db_session

    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'rotate.db').as_posix()}"
    file_engine = create_async_engine(db_url, future=True)
    async with file_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(bind=file_engine, expire_on_commit=False)

    async def _fresh_session() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as session:
            yield session

    # Match production request isolation with independent connections per request
    test_app.dependency_overrides[get_db_session] = _fresh_session

    try:
        transport = ASGITransport(app=test_app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
            reg = await ac.post(
                "/api/v1/auth/register",
                json={
                    "email": "rotate@example.com",
                    "username": "rotateuser",
                    "password": "StrongPassword123!",
                },
            )
            assert reg.status_code == 201
            refresh_token = reg.json()["refresh_token"]

            # Sequential reuse check + concurrent refresh race check
            results = await asyncio.gather(
                ac.post("/api/v1/auth/refresh", json={"refresh_token": refresh_token}),
                ac.post("/api/v1/auth/refresh", json={"refresh_token": refresh_token}),
                return_exceptions=True,
            )
            statuses = sorted(r.status_code for r in results if not isinstance(r, Exception))
            # In SQLite concurrent writers either serialize ([200, 401]) or one raises locked
            assert statuses.count(200) == 1
            assert all(code == 401 for code in statuses if code != 200)

            # Subsequent reuse of the old token MUST be rejected
            replay = await ac.post("/api/v1/auth/refresh", json={"refresh_token": refresh_token})
            assert replay.status_code == 401

            # Timing-safe unknown user vs wrong password both return 401
            unknown = await ac.post(
                "/api/v1/auth/login",
                json={"username_or_email": "nobody@example.com", "password": "wrong"},
            )
            wrong_pw = await ac.post(
                "/api/v1/auth/login",
                json={"username_or_email": "rotate@example.com", "password": "wrong"},
            )
            assert unknown.status_code == 401
            assert wrong_pw.status_code == 401
    finally:
        await file_engine.dispose()


@pytest.mark.asyncio
async def test_reset_for_retry_cleans_up_orphaned_workflow_records(
    db_session: AsyncSession,
    test_user: User,
    tmp_path: Path,
) -> None:
    upload, workflow = await _seed_upload_with_workflow(db_session, test_user, with_docs=True)
    upload.status = UploadStatus.FAILED
    upload.processing_error = "Failed mid-way"
    db_session.add(upload)
    await db_session.commit()

    repo = UploadRepository(db_session)
    service = UploadService(repo, get_settings().model_copy(update={"upload_dir": tmp_path}))
    retried = await service.retry_processing(upload.id, user_id=test_user.id)
    assert retried is not None
    assert retried.status == UploadStatus.UPLOADED
    assert retried.workflow_id is None

    orphan_wf = await db_session.execute(
        select(Workflow).where(Workflow.workflow_id == workflow.workflow_id)
    )
    assert orphan_wf.scalar_one_or_none() is None
    orphan_steps = (
        (
            await db_session.execute(
                select(WorkflowStep).where(WorkflowStep.workflow_id == workflow.workflow_id)
            )
        )
        .scalars()
        .all()
    )
    assert orphan_steps == []
