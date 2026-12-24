"""User authentication and authorization models."""

from __future__ import annotations

import enum
import hashlib
import hmac
import secrets
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from sqlalchemy import Boolean, DateTime, ForeignKey, Index, String
from sqlalchemy import Enum as SQLEnum
from sqlalchemy.orm import Mapped, Relationship, mapped_column

from app.database.base import Base, TimestampMixin

if TYPE_CHECKING:
    from app.models.upload import Upload
    from app.models.workflow import Workflow


class UserRole(str, enum.Enum):
    """User roles for access control."""

    USER = "user"
    ADMIN = "admin"


class User(TimestampMixin, Base):
    """User account model."""

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )

    email: Mapped[str] = mapped_column(
        String(255),
        unique=True,
        nullable=False,
        index=True,
    )
    username: Mapped[str] = mapped_column(
        String(100),
        unique=True,
        nullable=False,
        index=True,
    )
    password_hash: Mapped[str] = mapped_column(
        String(256),  # Argon2 hashes are longer
        nullable=False,
    )
    role: Mapped[UserRole] = mapped_column(
        SQLEnum(UserRole, name="user_role", native_enum=False),
        default=UserRole.USER,
        nullable=False,
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        nullable=False,
    )
    last_login: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # Relationships
    uploads: Mapped[list[Upload]] = Relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        lazy="select",
    )
    workflows: Mapped[list[Workflow]] = Relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        lazy="select",
    )
    api_keys: Mapped[list[ApiKey]] = Relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        lazy="select",
    )

    def __repr__(self) -> str:
        return f"<User {self.id} username={self.username!r} email={self.email!r} role={self.role}>"

    def set_password(self, password: str) -> None:
        """Hash and set password using Argon2."""
        ph = PasswordHasher()
        self.password_hash = ph.hash(password)

    def check_password(self, password: str) -> bool:
        """Verify password against Argon2 hash."""
        ph = PasswordHasher()
        try:
            ph.verify(self.password_hash, password)
            return True
        except VerifyMismatchError:
            return False
        except Exception:
            # Handle potential hash format changes or corrupted hashes
            return False


class ApiKey(TimestampMixin, Base):
    """API key for programmatic access."""

    __tablename__ = "api_keys"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )

    name: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )
    key_hash: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        index=True,
    )
    key_prefix: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
    )
    user_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    last_used: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        nullable=False,
    )

    user: Mapped[User] = Relationship(
        back_populates="api_keys",
        lazy="select",
    )

    __table_args__ = (Index("ix_api_keys_user_active", "user_id", "is_active"),)

    def __repr__(self) -> str:
        return f"<ApiKey {self.id} name={self.name!r} user={self.user_id}>"

    @classmethod
    def generate(cls) -> tuple[str, str]:
        """Generate a new API key. Returns (raw_key, key_hash)."""
        prefix = "fm_"
        raw_key = prefix + secrets.token_urlsafe(32)
        key_hash = hashlib.sha256(raw_key.encode()).hexdigest()
        return raw_key, key_hash

    @classmethod
    def verify(cls, raw_key: str, key_hash: str) -> bool:
        """Verify an API key against its hash using constant-time comparison."""
        computed = hashlib.sha256(raw_key.encode()).hexdigest()
        return hmac.compare_digest(computed, key_hash)


class Session(TimestampMixin, Base):
    """User session for JWT refresh tokens."""

    __tablename__ = "sessions"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )

    user_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    refresh_token_hash: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        index=True,
    )
    user_agent: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
    )
    ip_address: Mapped[str | None] = mapped_column(
        String(45),
        nullable=True,
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    user: Mapped[User] = Relationship(
        lazy="select",
    )

    __table_args__ = (Index("ix_sessions_user_active", "user_id", "revoked_at"),)

    def is_valid(self) -> bool:
        """Check if session is still valid."""
        expires = (
            self.expires_at
            if self.expires_at.tzinfo is not None
            else self.expires_at.replace(tzinfo=UTC)
        )
        return self.revoked_at is None and datetime.now(UTC) < expires
