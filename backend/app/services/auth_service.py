"""Authentication service for JWT tokens and API keys."""

from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta

from jose import JWTError, jwt
from pydantic import BaseModel

from app.core.config import Settings, get_settings


class TokenPayload(BaseModel):
    """Decoded JWT token payload."""

    sub: str  # user_id
    username: str | None = None
    role: str | None = None
    exp: int
    iat: int
    type: str = "access"


class AuthService:
    """Handles JWT token creation and verification."""

    def __init__(self, settings: Settings | None = None):
        self._settings = settings or get_settings()
        self._secret_key = self._settings.secret_key
        self._algorithm = "HS256"
        self._access_token_expire_minutes = 30

    def create_access_token(
        self,
        *,
        user_id: str,
        username: str,
        role: str,
        expires_delta: timedelta | None = None,
    ) -> str:
        """Create a new JWT access token."""
        now = datetime.now(UTC)
        if expires_delta:
            expire = now + expires_delta
        else:
            expire = now + timedelta(minutes=self._access_token_expire_minutes)

        payload = {
            "sub": user_id,
            "username": username,
            "role": role,
            "exp": int(expire.timestamp()),
            "iat": int(now.timestamp()),
            "jti": secrets.token_urlsafe(16),
            "type": "access",
        }

        return jwt.encode(payload, self._secret_key, algorithm=self._algorithm)

    def create_refresh_token(
        self,
        *,
        user_id: str,
        expires_delta: timedelta | None = None,
    ) -> str:
        """Create a new JWT refresh token."""
        now = datetime.now(UTC)
        expire = now + expires_delta if expires_delta else now + timedelta(days=7)

        payload = {
            "sub": user_id,
            "exp": int(expire.timestamp()),
            "iat": int(now.timestamp()),
            "jti": secrets.token_urlsafe(16),
            "type": "refresh",
        }

        return jwt.encode(payload, self._secret_key, algorithm=self._algorithm)

    def verify_token(self, token: str) -> TokenPayload | None:
        """Verify a JWT token and return the payload if valid."""
        try:
            payload = jwt.decode(
                token,
                self._secret_key,
                algorithms=[self._algorithm],
            )
            return TokenPayload(**payload)
        except JWTError:
            return None

    def verify_access_token(self, token: str) -> TokenPayload | None:
        """Verify an access token specifically."""
        payload = self.verify_token(token)
        if payload and payload.type == "access":
            return payload
        return None

    def verify_refresh_token(self, token: str) -> TokenPayload | None:
        """Verify a refresh token specifically."""
        payload = self.verify_token(token)
        if payload and payload.type == "refresh":
            return payload
        return None


# Global instance for dependency injection
_auth_service: AuthService | None = None


def get_auth_service() -> AuthService:
    """Get the global AuthService instance."""
    global _auth_service
    if _auth_service is None:
        _auth_service = AuthService()
    return _auth_service
