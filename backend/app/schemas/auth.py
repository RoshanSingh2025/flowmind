"""Authentication and API key request/response schemas."""

from __future__ import annotations

import re
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.user import UserRole

_EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_USERNAME_PATTERN = re.compile(r"^[a-zA-Z0-9_.-]+$")


class RegisterRequest(BaseModel):
    """Request body for user registration."""

    email: str = Field(..., min_length=5, max_length=255)
    username: str = Field(..., min_length=3, max_length=100)
    password: str = Field(..., min_length=8, max_length=128)

    @field_validator("email")
    @classmethod
    def _validate_email(cls, value: str) -> str:
        normalized = value.strip().lower()
        if not _EMAIL_PATTERN.match(normalized):
            raise ValueError("Invalid email address format")
        return normalized

    @field_validator("username")
    @classmethod
    def _validate_username(cls, value: str) -> str:
        stripped = value.strip()
        if not _USERNAME_PATTERN.match(stripped):
            raise ValueError(
                "Username may only contain letters, numbers, underscores, hyphens, and dots"
            )
        return stripped


class LoginRequest(BaseModel):
    """Request body for password-based login."""

    username_or_email: str = Field(..., min_length=1, max_length=255)
    password: str = Field(..., min_length=1, max_length=128)

    @field_validator("username_or_email")
    @classmethod
    def _strip_identifier(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("username_or_email cannot be blank")
        return stripped


class RefreshRequest(BaseModel):
    """Request body for rotating access and refresh tokens."""

    refresh_token: str = Field(..., min_length=1)


class LogoutRequest(BaseModel):
    """Optional request body for revoking a specific session or all sessions."""

    refresh_token: str | None = None


class UserResponse(BaseModel):
    """Public representation of an authenticated user (never exposes password hashes)."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    email: str
    username: str
    role: UserRole
    is_active: bool
    created_at: datetime
    last_login: datetime | None = None


class TokenResponse(BaseModel):
    """Access + refresh token bundle returned by register/login/refresh."""

    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int = 1800
    user: UserResponse


class ApiKeyCreateRequest(BaseModel):
    """Request body for creating a personal API key."""

    name: str = Field(..., min_length=1, max_length=100)
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("API key name cannot be blank")
        return stripped


class ApiKeyResponse(BaseModel):
    """Public metadata for an API key (never exposes raw key or key hash)."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    key_prefix: str
    is_active: bool
    expires_at: datetime | None = None
    last_used: datetime | None = None
    created_at: datetime


class ApiKeyCreateResponse(ApiKeyResponse):
    """Response returned once upon API key creation; includes raw secret key."""

    api_key: str
