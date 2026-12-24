"""Dependency-injection wiring.

Routers depend on functions here, never directly on repositories/sessions.
This keeps `api/` a thin HTTP layer and makes every service trivially
swappable in tests via FastAPI's `app.dependency_overrides`.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, Header, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings, get_settings
from app.core.exceptions import ForbiddenError, UnauthorizedError
from app.core.rate_limit import enforce_rate_limit
from app.database.session import get_db_session, get_session_factory
from app.models.user import ApiKey, User, UserRole
from app.repositories.job_repository import ProcessingJobRepository
from app.repositories.upload_repository import UploadRepository
from app.repositories.workflow_repository import WorkflowRepository
from app.services.auth_service import AuthService
from app.services.document_generation_service import GeminiDocumentGenerationService
from app.services.upload_service import UploadService

SettingsDep = Annotated[Settings, Depends(get_settings)]
DBSessionDep = Annotated[AsyncSession, Depends(get_db_session)]
SessionFactoryDep = Annotated[async_sessionmaker[AsyncSession], Depends(get_session_factory)]


def get_upload_repository(session: DBSessionDep) -> UploadRepository:
    return UploadRepository(session)


UploadRepositoryDep = Annotated[UploadRepository, Depends(get_upload_repository)]


def get_workflow_repository(session: DBSessionDep) -> WorkflowRepository:
    return WorkflowRepository(session)


WorkflowRepositoryDep = Annotated[WorkflowRepository, Depends(get_workflow_repository)]


def get_job_repository(session: DBSessionDep) -> ProcessingJobRepository:
    return ProcessingJobRepository(session)


ProcessingJobRepositoryDep = Annotated[ProcessingJobRepository, Depends(get_job_repository)]


def get_document_generation_service(settings: SettingsDep) -> GeminiDocumentGenerationService:
    return GeminiDocumentGenerationService(settings)


DocumentServiceDep = Annotated[
    GeminiDocumentGenerationService, Depends(get_document_generation_service)
]


def get_upload_service(
    repository: UploadRepositoryDep,
    settings: SettingsDep,
) -> UploadService:
    return UploadService(repository=repository, settings=settings)


UploadServiceDep = Annotated[UploadService, Depends(get_upload_service)]


def rate_limit_auth(request: Request, settings: SettingsDep) -> None:
    """Apply sliding-window rate limit to authentication endpoints."""
    enforce_rate_limit(
        request=request,
        settings=settings,
        scope="auth",
        max_requests=settings.auth_rate_limit_requests,
        window_seconds=settings.auth_rate_limit_window_seconds,
    )


def rate_limit_upload(request: Request, settings: SettingsDep) -> None:
    """Apply sliding-window rate limit to upload/retry endpoints."""
    enforce_rate_limit(
        request=request,
        settings=settings,
        scope="upload",
        max_requests=settings.upload_rate_limit_requests,
        window_seconds=settings.upload_rate_limit_window_seconds,
    )


# --- Authentication dependencies ---


def get_auth_service_dep(settings: SettingsDep) -> AuthService:
    """Get the authentication service bound to the active settings."""
    return AuthService(settings)


AuthServiceDep = Annotated[AuthService, Depends(get_auth_service_dep)]


async def get_current_user_from_token(
    auth_service: AuthServiceDep,
    session: DBSessionDep,
    authorization: Annotated[str | None, Header()] = None,
) -> User | None:
    """Get current user from JWT access token.

    Returns None if no valid token is provided (does not raise).
    """
    if not authorization or not authorization.startswith("Bearer "):
        return None

    token = authorization[7:]
    payload = auth_service.verify_access_token(token)
    if not payload:
        return None

    exp_datetime = datetime.fromtimestamp(payload.exp, tz=UTC)
    if exp_datetime < datetime.now(UTC):
        return None

    result = await session.execute(
        select(User).where(User.id == payload.sub, User.is_active.is_(True))
    )
    return result.scalar_one_or_none()


async def get_current_user_from_api_key(
    session: DBSessionDep,
    x_api_key: Annotated[str | None, Header()] = None,
) -> User | None:
    """Get current user from API key.

    Returns None if no valid API key is provided (does not raise).
    """
    if not x_api_key:
        return None

    key_hash = hashlib.sha256(x_api_key.encode()).hexdigest()
    now = datetime.now(UTC)

    result = await session.execute(
        select(ApiKey).where(
            ApiKey.key_hash == key_hash,
            ApiKey.is_active.is_(True),
            (ApiKey.expires_at.is_(None)) | (ApiKey.expires_at > now),
        )
    )
    api_key = result.scalar_one_or_none()

    if not api_key:
        return None

    api_key.last_used = now
    await session.flush()

    result = await session.execute(
        select(User).where(User.id == api_key.user_id, User.is_active.is_(True))
    )
    return result.scalar_one_or_none()


async def get_current_user(
    auth_service: AuthServiceDep,
    session: DBSessionDep,
    authorization: Annotated[str | None, Header()] = None,
    x_api_key: Annotated[str | None, Header()] = None,
) -> User:
    """Get the current authenticated user from JWT or API key.

    Fails closed with 401 when no valid credentials are provided or when an
    explicit `X-API-Key` header is present but invalid.
    """
    if x_api_key is not None:
        user = await get_current_user_from_api_key(session=session, x_api_key=x_api_key)
        if user is None:
            raise UnauthorizedError("Invalid or expired API key")
        return user

    user = await get_current_user_from_token(
        auth_service=auth_service,
        session=session,
        authorization=authorization,
    )
    if user is None:
        raise UnauthorizedError("Could not validate credentials")

    return user


async def get_current_active_user(
    current_user: Annotated[User, Depends(get_current_user)],
) -> User:
    """Get the current active user."""
    if not current_user.is_active:
        raise UnauthorizedError("Inactive user")
    return current_user


async def get_current_admin_user(
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> User:
    """Get the current admin user."""
    if current_user.role != UserRole.ADMIN:
        raise ForbiddenError("Admin privileges required")
    return current_user


async def get_current_user_required(
    current_user: Annotated[User, Depends(get_current_user)],
) -> User:
    """Required authentication dependency - raises 401 if not authenticated."""
    return current_user


async def get_current_user_optional(
    auth_service: AuthServiceDep,
    session: DBSessionDep,
    authorization: Annotated[str | None, Header()] = None,
    x_api_key: Annotated[str | None, Header()] = None,
) -> User | None:
    """Get current user if authenticated, otherwise None."""
    user = await get_current_user_from_api_key(session=session, x_api_key=x_api_key)

    if user is None:
        user = await get_current_user_from_token(
            auth_service=auth_service,
            session=session,
            authorization=authorization,
        )

    return user


async def get_current_user_development(
    auth_service: AuthServiceDep,
    session: DBSessionDep,
    authorization: Annotated[str | None, Header()] = None,
    x_api_key: Annotated[str | None, Header()] = None,
) -> User | None:
    """Get current user if authenticated, otherwise return system user (for development only).

    WARNING: This is only for local development. In production, use
    get_current_user_required or get_current_user_optional instead.
    """
    user = await get_current_user_optional(
        auth_service=auth_service,
        session=session,
        authorization=authorization,
        x_api_key=x_api_key,
    )

    if user is None:
        result = await session.execute(
            select(User).where(User.username == "system", User.is_active.is_(True))
        )
        return result.scalar_one_or_none()

    return user
