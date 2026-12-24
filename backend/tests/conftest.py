"""Shared pytest fixtures.

Uses an in-memory SQLite database (via aiosqlite) for fast, isolated tests and
overrides the `get_db_session` dependency so no real Postgres is required to
run the unit/integration test suite locally.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncGenerator
from pathlib import Path

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import get_settings
from app.database.base import Base
from app.database.session import get_db_session, get_session_factory
from app.main import create_app
from app.models.user import User, UserRole
from app.services.auth_service import AuthService

TEST_DATABASE_URL = "sqlite+aiosqlite:///:memory:"


@pytest_asyncio.fixture
async def db_engine() -> AsyncGenerator[AsyncEngine, None]:
    engine = create_async_engine(TEST_DATABASE_URL, future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def db_session(db_engine: AsyncEngine) -> AsyncGenerator[AsyncSession, None]:
    session_factory = async_sessionmaker(bind=db_engine, expire_on_commit=False)
    async with session_factory() as session:
        yield session


@pytest_asyncio.fixture
async def test_user(db_session: AsyncSession) -> User:
    user = User(
        id=str(uuid.uuid4()),
        email="conftest-user@example.com",
        username="conftestuser",
        role=UserRole.USER,
        is_active=True,
    )
    user.set_password("testpassword123")
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


@pytest.fixture
def auth_headers(test_user: User) -> dict[str, str]:
    token = AuthService(get_settings()).create_access_token(
        user_id=test_user.id,
        username=test_user.username,
        role=test_user.role.value,
    )
    return {"Authorization": f"Bearer {token}"}


@pytest_asyncio.fixture
async def test_app(
    db_engine: AsyncEngine, db_session: AsyncSession, tmp_path: Path
) -> AsyncGenerator[FastAPI, None]:
    app = create_app()
    base_settings = get_settings()
    test_upload_dir = tmp_path / "uploads"
    test_upload_dir.mkdir(parents=True, exist_ok=True)
    isolated_settings = base_settings.model_copy(update={"upload_dir": str(test_upload_dir)})

    def _override_get_settings():
        return isolated_settings

    async def _override_get_db_session() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    def _override_get_session_factory() -> async_sessionmaker[AsyncSession]:
        # Background tasks (e.g. the processing pipeline) open their own
        # session via this factory — bind it to the same engine as
        # `db_session` so both the request path and any background task
        # triggered by it see the same in-memory test database, not the
        # real configured one.
        return async_sessionmaker(bind=db_engine, expire_on_commit=False)

    app.dependency_overrides[get_settings] = _override_get_settings
    app.dependency_overrides[get_db_session] = _override_get_db_session
    app.dependency_overrides[get_session_factory] = _override_get_session_factory
    yield app


@pytest_asyncio.fixture
async def client(
    test_app: FastAPI, auth_headers: dict[str, str]
) -> AsyncGenerator[AsyncClient, None]:
    transport = ASGITransport(app=test_app)
    async with AsyncClient(
        transport=transport,
        base_url="http://testserver",
        headers=auth_headers,
    ) as ac:
        yield ac


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"
