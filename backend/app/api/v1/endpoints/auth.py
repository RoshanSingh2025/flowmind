"""Authentication endpoints — registration, login, token refresh, logout, and API keys."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from typing import Annotated

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import APIRouter, Body, Depends, Request, status
from sqlalchemy import func, or_, select, update

from app.api.deps import (
    AuthServiceDep,
    DBSessionDep,
    get_current_active_user,
    rate_limit_auth,
)
from app.core.exceptions import ConflictError, NotFoundError, UnauthorizedError
from app.core.logging import get_logger
from app.models.user import ApiKey, Session, User, UserRole
from app.schemas.auth import (
    ApiKeyCreateRequest,
    ApiKeyCreateResponse,
    ApiKeyResponse,
    LoginRequest,
    LogoutRequest,
    RefreshRequest,
    RegisterRequest,
    TokenResponse,
    UserResponse,
)

logger = get_logger(__name__)

router = APIRouter(prefix="/auth", tags=["auth"])

_REFRESH_TOKEN_DAYS = 7
_ACCESS_TOKEN_EXPIRES_SECONDS = 30 * 60
_DUMMY_HASHER = PasswordHasher()
_DUMMY_PASSWORD_HASH = _DUMMY_HASHER.hash("flowmind-timing-dummy-value")


def _dummy_verify_password(password: str) -> None:
    try:
        _DUMMY_HASHER.verify(_DUMMY_PASSWORD_HASH, password)
    except VerifyMismatchError:
        pass
    except Exception:  # noqa: BLE001 - best-effort timing normalization
        pass


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode()).hexdigest()


def _create_session_and_tokens(
    *,
    user: User,
    auth_service: AuthServiceDep,
    db: DBSessionDep,
    request: Request,
) -> TokenResponse:
    now = datetime.now(UTC)
    access_token = auth_service.create_access_token(
        user_id=user.id,
        username=user.username,
        role=user.role.value,
    )
    refresh_token = auth_service.create_refresh_token(
        user_id=user.id,
        expires_delta=timedelta(days=_REFRESH_TOKEN_DAYS),
    )

    session_row = Session(
        user_id=user.id,
        refresh_token_hash=_hash_token(refresh_token),
        user_agent=request.headers.get("user-agent", "")[:500] or None,
        ip_address=request.client.host if request.client else None,
        expires_at=now + timedelta(days=_REFRESH_TOKEN_DAYS),
    )
    db.add(session_row)

    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        expires_in=_ACCESS_TOKEN_EXPIRES_SECONDS,
        user=UserResponse.model_validate(user),
    )


@router.post(
    "/register",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit_auth)],
    summary="Register a new user account",
)
async def register(
    payload: RegisterRequest,
    request: Request,
    db: DBSessionDep,
    auth_service: AuthServiceDep,
) -> TokenResponse:
    existing = await db.execute(
        select(User).where(
            or_(
                func.lower(User.email) == payload.email.lower(),
                func.lower(User.username) == payload.username.lower(),
            )
        )
    )
    if existing.scalar_one_or_none() is not None:
        raise ConflictError("An account with that email or username already exists")

    user = User(
        email=payload.email,
        username=payload.username,
        role=UserRole.USER,
        is_active=True,
        last_login=datetime.now(UTC),
    )
    user.set_password(payload.password)
    db.add(user)
    await db.flush()
    await db.refresh(user)

    token_response = _create_session_and_tokens(
        user=user,
        auth_service=auth_service,
        db=db,
        request=request,
    )
    await db.commit()

    logger.info("user_registered", user_id=user.id, username=user.username)
    return token_response


@router.post(
    "/login",
    response_model=TokenResponse,
    dependencies=[Depends(rate_limit_auth)],
    summary="Authenticate with email or username and password",
)
async def login(
    payload: LoginRequest,
    request: Request,
    db: DBSessionDep,
    auth_service: AuthServiceDep,
) -> TokenResponse:
    identifier = payload.username_or_email.lower()
    result = await db.execute(
        select(User).where(
            or_(
                func.lower(User.email) == identifier,
                func.lower(User.username) == identifier,
            )
        )
    )
    user = result.scalar_one_or_none()

    if user is None:
        _dummy_verify_password(payload.password)
        raise UnauthorizedError("Invalid credentials")
    if not user.is_active:
        _dummy_verify_password(payload.password)
        raise UnauthorizedError("Invalid credentials")
    if not user.check_password(payload.password):
        raise UnauthorizedError("Invalid credentials")

    user.last_login = datetime.now(UTC)
    db.add(user)

    token_response = _create_session_and_tokens(
        user=user,
        auth_service=auth_service,
        db=db,
        request=request,
    )
    await db.commit()

    logger.info("user_logged_in", user_id=user.id, username=user.username)
    return token_response


@router.post(
    "/refresh",
    response_model=TokenResponse,
    dependencies=[Depends(rate_limit_auth)],
    summary="Rotate access and refresh tokens using a valid refresh token",
)
async def refresh_tokens(
    payload: RefreshRequest,
    request: Request,
    db: DBSessionDep,
    auth_service: AuthServiceDep,
) -> TokenResponse:
    token_payload = auth_service.verify_refresh_token(payload.refresh_token)
    if token_payload is None:
        raise UnauthorizedError("Invalid or expired refresh token")

    token_hash = _hash_token(payload.refresh_token)
    result = await db.execute(
        select(Session)
        .where(
            Session.refresh_token_hash == token_hash,
            Session.user_id == token_payload.sub,
        )
        .order_by(Session.created_at.desc())
    )
    session_row = result.scalars().first()
    if session_row is None or not session_row.is_valid():
        raise UnauthorizedError("Refresh session is invalid or revoked")

    user_result = await db.execute(
        select(User).where(User.id == token_payload.sub, User.is_active.is_(True))
    )
    user = user_result.scalar_one_or_none()
    if user is None:
        raise UnauthorizedError("User account is inactive or missing")

    now = datetime.now(UTC)
    revoke_result = await db.execute(
        update(Session)
        .where(
            Session.id == session_row.id,
            Session.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )
    if int(revoke_result.rowcount or 0) != 1:
        await db.rollback()
        raise UnauthorizedError("Refresh session is invalid or revoked")

    token_response = _create_session_and_tokens(
        user=user,
        auth_service=auth_service,
        db=db,
        request=request,
    )
    await db.commit()
    return token_response


@router.post(
    "/logout",
    summary="Revoke the active refresh session (or all sessions for the current user)",
)
async def logout(
    db: DBSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
    payload: Annotated[LogoutRequest | None, Body()] = None,
) -> dict[str, str]:
    now = datetime.now(UTC)

    if payload and payload.refresh_token:
        token_hash = _hash_token(payload.refresh_token)
        result = await db.execute(
            select(Session).where(
                Session.user_id == current_user.id,
                Session.refresh_token_hash == token_hash,
                Session.revoked_at.is_(None),
            )
        )
        sessions = list(result.scalars().all())
    else:
        result = await db.execute(
            select(Session).where(
                Session.user_id == current_user.id,
                Session.revoked_at.is_(None),
            )
        )
        sessions = list(result.scalars().all())

    for session_row in sessions:
        session_row.revoked_at = now
        db.add(session_row)

    await db.commit()
    logger.info("user_logged_out", user_id=current_user.id, revoked_count=len(sessions))
    return {"status": "logged_out"}


@router.get(
    "/me",
    response_model=UserResponse,
    summary="Return the currently authenticated user profile",
)
async def get_me(
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> UserResponse:
    return UserResponse.model_validate(current_user)


@router.post(
    "/api-keys",
    response_model=ApiKeyCreateResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a personal API key (secret returned only once)",
)
async def create_api_key(
    payload: ApiKeyCreateRequest,
    db: DBSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> ApiKeyCreateResponse:
    raw_key, key_hash = ApiKey.generate()
    expires_at = (
        datetime.now(UTC) + timedelta(days=payload.expires_in_days)
        if payload.expires_in_days is not None
        else None
    )

    api_key = ApiKey(
        name=payload.name,
        key_hash=key_hash,
        key_prefix=raw_key[:12],
        user_id=current_user.id,
        expires_at=expires_at,
        is_active=True,
    )
    db.add(api_key)
    await db.commit()
    await db.refresh(api_key)

    return ApiKeyCreateResponse(
        id=api_key.id,
        name=api_key.name,
        key_prefix=api_key.key_prefix,
        is_active=api_key.is_active,
        expires_at=api_key.expires_at,
        last_used=api_key.last_used,
        created_at=api_key.created_at,
        api_key=raw_key,
    )


@router.get(
    "/api-keys",
    response_model=list[ApiKeyResponse],
    summary="List API keys owned by the current user",
)
async def list_api_keys(
    db: DBSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> list[ApiKeyResponse]:
    result = await db.execute(
        select(ApiKey).where(ApiKey.user_id == current_user.id).order_by(ApiKey.created_at.desc())
    )
    return [ApiKeyResponse.model_validate(k) for k in result.scalars().all()]


@router.delete(
    "/api-keys/{key_id}",
    summary="Revoke an API key owned by the current user",
)
async def revoke_api_key(
    key_id: str,
    db: DBSessionDep,
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> dict[str, str]:
    result = await db.execute(
        select(ApiKey).where(ApiKey.id == key_id, ApiKey.user_id == current_user.id)
    )
    api_key = result.scalar_one_or_none()
    if api_key is None:
        raise NotFoundError(f"API key {key_id} was not found")

    api_key.is_active = False
    db.add(api_key)
    await db.commit()
    return {"status": "revoked"}
