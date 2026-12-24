"""Upload endpoint — Video Upload Service.

First stage of the FlowMind pipeline. Accepts an MP4 video, persists it to
`storage/uploads/`, and records its metadata. Deliberately does **not**
trigger Frame Extraction, Audio Extraction, OCR, Transcription, Workflow
Graph, Documentation, or RAG — those are separate, not-yet-implemented
stages. The router only validates the HTTP contract and delegates everything
else to `UploadService`.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Body, Depends, Query, UploadFile, status
from fastapi import Path as PathParam
from fastapi.responses import FileResponse, Response

from app.api.deps import (
    DocumentServiceDep,
    ProcessingJobRepositoryDep,
    SessionFactoryDep,
    SettingsDep,
    UploadServiceDep,
    WorkflowRepositoryDep,
    get_current_user_required,
    rate_limit_upload,
)
from app.core.exceptions import NotFoundError
from app.models.user import User
from app.models.workflow import ReviewStatus, Workflow, compute_overall_review_status
from app.schemas.upload import (
    BulkApproveRequest,
    BulkApproveResponse,
    ProcessingJobRead,
    RegenerateDocumentationRequest,
    RegenerateDocumentationResponse,
    ResultsResponse,
    StepApproveRequest,
    UploadCreateResponse,
    UploadListResponse,
    UploadRead,
    WorkflowStepResponse,
)
from app.schemas.workflow_step import (
    WorkflowResponse,
    WorkflowStepUpdate,
)
from app.services.pipeline_service import run_pipeline_in_background
from app.services.upload_service import step_to_response
from app.utils.export import build_markdown_bundle, build_pdf_bundle
from app.utils.files import iter_upload_file

router = APIRouter(tags=["uploads"])


async def _get_owned_upload_workflow(
    *,
    upload_id: uuid.UUID,
    user_id: str,
    service: UploadServiceDep,
    workflow_repo: WorkflowRepositoryDep,
) -> Workflow:
    """Verify upload & workflow exist and belong to `user_id`."""
    upload = await service.get_upload(upload_id)
    if upload is None or upload.user_id != user_id:
        raise NotFoundError(f"Upload {upload_id} was not found")

    if not upload.workflow_id:
        raise NotFoundError(f"No workflow associated with upload {upload_id}")

    workflow = await workflow_repo.get_workflow(upload.workflow_id)
    if workflow is None or workflow.user_id != user_id:
        raise NotFoundError(f"Workflow {upload.workflow_id} was not found")

    return workflow


@router.post(
    "/uploads",
    response_model=UploadCreateResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit_upload)],
    summary="Upload an MP4 video (max 500MB) and queue it for processing.",
)
async def create_upload(
    file: UploadFile,
    background_tasks: BackgroundTasks,
    service: UploadServiceDep,
    job_repo: ProcessingJobRepositoryDep,
    settings: SettingsDep,
    session_factory: SessionFactoryDep,
    current_user: Annotated[User, Depends(get_current_user_required)],
) -> UploadCreateResponse:
    result = await service.create_upload(
        filename=file.filename or "unnamed",
        content_type=file.content_type or "application/octet-stream",
        chunks=iter_upload_file(file),
        user_id=current_user.id,
    )
    job, _ = await job_repo.enqueue_for_upload(
        upload_id=result.upload_id,
        user_id=current_user.id,
    )
    background_tasks.add_task(
        run_pipeline_in_background,
        result.upload_id,
        settings,
        session_factory,
        job.job_id,
    )
    return result


@router.get(
    "/uploads",
    response_model=UploadListResponse,
    summary="List uploads, newest first (paginated)",
)
async def list_uploads(
    service: UploadServiceDep,
    current_user: Annotated[User, Depends(get_current_user_required)],
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> UploadListResponse:
    return await service.list_uploads(limit=limit, offset=offset, user_id=current_user.id)


@router.get(
    "/uploads/{upload_id}",
    response_model=UploadRead,
    summary="Fetch upload metadata by id",
)
async def get_upload(
    upload_id: uuid.UUID,
    service: UploadServiceDep,
    current_user: Annotated[User, Depends(get_current_user_required)],
) -> UploadRead:
    upload = await service.get_upload(upload_id)
    if upload is None or upload.user_id != current_user.id:
        raise NotFoundError(f"Upload {upload_id} was not found")
    return upload


@router.post(
    "/uploads/{upload_id}/retry",
    response_model=UploadRead,
    dependencies=[Depends(rate_limit_upload)],
    summary="Retry processing for a failed upload",
)
async def retry_upload(
    upload_id: uuid.UUID,
    background_tasks: BackgroundTasks,
    service: UploadServiceDep,
    job_repo: ProcessingJobRepositoryDep,
    settings: SettingsDep,
    session_factory: SessionFactoryDep,
    current_user: Annotated[User, Depends(get_current_user_required)],
) -> UploadRead:
    upload = await service.retry_processing(upload_id, user_id=current_user.id)
    if upload is None:
        raise NotFoundError(f"Upload {upload_id} was not found")
    job, created = await job_repo.enqueue_for_upload(
        upload_id=upload_id,
        user_id=current_user.id,
    )
    if created:
        background_tasks.add_task(
            run_pipeline_in_background,
            upload_id,
            settings,
            session_factory,
            job.job_id,
        )
    return upload


@router.get(
    "/uploads/{upload_id}/job",
    response_model=ProcessingJobRead,
    summary="Fetch the latest durable processing job state for an upload",
)
async def get_upload_job(
    upload_id: uuid.UUID,
    service: UploadServiceDep,
    job_repo: ProcessingJobRepositoryDep,
    current_user: Annotated[User, Depends(get_current_user_required)],
) -> ProcessingJobRead:
    upload = await service.get_upload(upload_id)
    if upload is None or upload.user_id != current_user.id:
        raise NotFoundError(f"Upload {upload_id} was not found")
    job = await job_repo.get_latest_for_upload(upload_id)
    if job is None:
        raise NotFoundError(f"No processing job found for upload {upload_id}")
    return ProcessingJobRead.model_validate(job)


@router.post(
    "/uploads/{upload_id}/documentation/regenerate",
    response_model=RegenerateDocumentationResponse,
    dependencies=[Depends(rate_limit_upload)],
    summary="Regenerate narrative documentation from the latest canonical workflow steps",
)
async def regenerate_documentation(
    upload_id: uuid.UUID,
    service: UploadServiceDep,
    workflow_repo: WorkflowRepositoryDep,
    document_service: DocumentServiceDep,
    current_user: Annotated[User, Depends(get_current_user_required)],
    request_body: Annotated[RegenerateDocumentationRequest | None, Body()] = None,
) -> RegenerateDocumentationResponse:
    return await service.regenerate_documentation(
        upload_id,
        user_id=current_user.id,
        workflow_repo=workflow_repo,
        document_service=document_service,
        confirm_overwrite=bool(request_body.confirm_overwrite) if request_body else False,
    )


@router.get(
    "/uploads/{upload_id}/results",
    response_model=ResultsResponse,
    summary="Fetch generated documentation/SOP/FAQ/summary for an upload",
)
async def get_results(
    upload_id: uuid.UUID,
    service: UploadServiceDep,
    current_user: Annotated[User, Depends(get_current_user_required)],
) -> ResultsResponse:
    results = await service.get_results(upload_id)
    if results is None or results.user_id != current_user.id:
        raise NotFoundError(f"Upload {upload_id} was not found")
    return results


@router.get(
    "/uploads/{upload_id}/thumbnail",
    summary="Fetch the generated thumbnail image for an upload",
    response_class=FileResponse,
)
async def get_thumbnail(
    upload_id: uuid.UUID,
    service: UploadServiceDep,
    current_user: Annotated[User, Depends(get_current_user_required)],
) -> FileResponse:
    upload = await service.get_upload(upload_id)
    if upload is None or upload.user_id != current_user.id:
        raise NotFoundError(f"Upload {upload_id} was not found")
    path = await service.get_thumbnail_path(upload_id)
    if path is None:
        raise NotFoundError(
            f"No thumbnail available for upload {upload_id} "
            "(either the upload doesn't exist, or metadata extraction failed)"
        )
    return FileResponse(
        path,
        media_type="image/jpeg",
        headers={"Cache-Control": "private, max-age=3600"},
    )


@router.get(
    "/uploads/{upload_id}/frames/{frame_index}",
    summary="Fetch a persisted extracted evidence keyframe image for an upload",
    response_class=FileResponse,
)
async def get_upload_frame(
    upload_id: uuid.UUID,
    frame_index: Annotated[int, PathParam(ge=0)],
    service: UploadServiceDep,
    current_user: Annotated[User, Depends(get_current_user_required)],
) -> FileResponse:
    upload = await service.get_upload(upload_id)
    if upload is None or upload.user_id != current_user.id:
        raise NotFoundError(f"Upload {upload_id} was not found")

    frame_path = service.get_frame_path(upload_id, frame_index)
    if frame_path is None:
        raise NotFoundError(f"Frame {frame_index} was not found for upload {upload_id}")

    return FileResponse(
        frame_path,
        media_type="image/png",
        headers={"Cache-Control": "private, max-age=3600"},
    )


@router.get(
    "/uploads/{upload_id}/export/markdown",
    summary="Export generated documents as a single Markdown file",
)
async def export_markdown(
    upload_id: uuid.UUID,
    service: UploadServiceDep,
    current_user: Annotated[User, Depends(get_current_user_required)],
) -> Response:
    results = await service.get_exportable_results(upload_id)
    if results is None or results.user_id != current_user.id:
        raise NotFoundError(f"Upload {upload_id} was not found")
    body = build_markdown_bundle(results)
    return Response(
        content=body,
        media_type="text/markdown",
        headers={"Content-Disposition": f'attachment; filename="{upload_id}.md"'},
    )


@router.get(
    "/uploads/{upload_id}/export/pdf",
    summary="Export generated documents as a PDF",
)
async def export_pdf(
    upload_id: uuid.UUID,
    service: UploadServiceDep,
    current_user: Annotated[User, Depends(get_current_user_required)],
) -> Response:
    results = await service.get_exportable_results(upload_id)
    if results is None or results.user_id != current_user.id:
        raise NotFoundError(f"Upload {upload_id} was not found")
    body = build_pdf_bundle(results)
    return Response(
        content=body,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{upload_id}.pdf"'},
    )


# --- Workflow endpoints ---


@router.get(
    "/uploads/{upload_id}/workflow",
    response_model=WorkflowResponse,
    summary="Fetch the workflow associated with an upload",
)
async def get_workflow(
    upload_id: uuid.UUID,
    service: UploadServiceDep,
    workflow_repo: WorkflowRepositoryDep,
    current_user: Annotated[User, Depends(get_current_user_required)],
) -> WorkflowResponse:
    """Get the complete workflow for an upload, including all steps."""
    workflow = await _get_owned_upload_workflow(
        upload_id=upload_id,
        user_id=current_user.id,
        service=service,
        workflow_repo=workflow_repo,
    )
    steps, _ = await workflow_repo.get_workflow_steps(workflow.workflow_id)
    workflow_steps = [step_to_response(step) for step in steps]

    return WorkflowResponse(
        workflow_id=workflow.workflow_id,
        workflow_title=workflow.workflow_title,
        overview=workflow.overview,
        application_context=workflow.application_context,
        prerequisites=json.loads(workflow.prerequisites) if workflow.prerequisites else [],
        required_permissions=(
            json.loads(workflow.required_permissions) if workflow.required_permissions else []
        ),
        steps=workflow_steps,
        estimated_completion=workflow.estimated_completion,
        overall_review_status=workflow.status,
        evidence_coverage=workflow.evidence_coverage,
        created_at=workflow.created_at,
        updated_at=workflow.updated_at,
    )


@router.put(
    "/uploads/{upload_id}/workflow/approve-all",
    response_model=BulkApproveResponse,
    summary="Bulk approve all eligible steps in a workflow",
)
async def bulk_approve_workflow_steps(
    upload_id: uuid.UUID,
    service: UploadServiceDep,
    workflow_repo: WorkflowRepositoryDep,
    current_user: Annotated[User, Depends(get_current_user_required)],
    bulk_request: Annotated[BulkApproveRequest | None, Body()] = None,
) -> BulkApproveResponse:
    """Atomically approve all eligible workflow steps in one transaction."""
    workflow = await _get_owned_upload_workflow(
        upload_id=upload_id,
        user_id=current_user.id,
        service=service,
        workflow_repo=workflow_repo,
    )

    result = await workflow_repo.bulk_approve_eligible_steps(
        workflow.workflow_id,
        review_notes=bulk_request.review_notes if bulk_request else None,
    )
    if result is None:
        raise NotFoundError(f"Workflow {workflow.workflow_id} was not found")

    return result


@router.put(
    "/uploads/{upload_id}/workflow/{step_id}",
    response_model=WorkflowStepResponse,
    summary="Update a workflow step",
)
async def update_workflow_step(
    upload_id: uuid.UUID,
    step_id: str,
    step_update: WorkflowStepUpdate,
    service: UploadServiceDep,
    workflow_repo: WorkflowRepositoryDep,
    current_user: Annotated[User, Depends(get_current_user_required)],
) -> WorkflowStepResponse:
    """Update a workflow step with user edits."""
    workflow = await _get_owned_upload_workflow(
        upload_id=upload_id,
        user_id=current_user.id,
        service=service,
        workflow_repo=workflow_repo,
    )

    step = await workflow_repo.update_step(
        workflow_id=workflow.workflow_id,
        step_id=step_id,
        step_update=step_update,
        auto_commit=False,
    )
    if step is None:
        raise NotFoundError(f"Step {step_id} not found in workflow {workflow.workflow_id}")

    all_steps, _ = await workflow_repo.get_workflow_steps(workflow.workflow_id)
    workflow.status = compute_overall_review_status(all_steps)
    workflow.updated_at = datetime.now(UTC)
    await workflow_repo.session.commit()
    await workflow_repo.session.refresh(step)

    return step_to_response(step)


@router.put(
    "/uploads/{upload_id}/workflow/{step_id}/approve",
    response_model=WorkflowStepResponse,
    summary="Approve or reject a workflow step",
)
async def approve_workflow_step(
    upload_id: uuid.UUID,
    step_id: str,
    approve_request: StepApproveRequest,
    service: UploadServiceDep,
    workflow_repo: WorkflowRepositoryDep,
    current_user: Annotated[User, Depends(get_current_user_required)],
) -> WorkflowStepResponse:
    """Approve or reject a workflow step."""
    workflow = await _get_owned_upload_workflow(
        upload_id=upload_id,
        user_id=current_user.id,
        service=service,
        workflow_repo=workflow_repo,
    )

    steps, _ = await workflow_repo.get_workflow_steps(workflow.workflow_id)
    step = next((s for s in steps if s.step_id == step_id), None)
    if step is None:
        raise NotFoundError(f"Step {step_id} not found in workflow {workflow.workflow_id}")

    step.review_status = (
        ReviewStatus.APPROVED if approve_request.approved else ReviewStatus.REJECTED
    )
    step.user_approved = approve_request.approved
    if approve_request.review_notes is not None:
        step.review_notes = approve_request.review_notes
    step.updated_at = datetime.now(UTC)

    workflow.status = compute_overall_review_status(steps)
    workflow.updated_at = datetime.now(UTC)
    await workflow_repo.session.commit()
    await workflow_repo.session.refresh(step)

    return step_to_response(step)
