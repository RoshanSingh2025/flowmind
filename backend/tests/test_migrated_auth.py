"""Regression tests for auth registration/login against a real Alembic-migrated SQLite DB."""

from __future__ import annotations

import asyncio
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.database.session import get_db_session, get_session_factory
from app.main import create_app
from app.models.user import ApiKey, Session, User


def _run_alembic_upgrade_sync(db_path: Path, revision: str = "head") -> None:
    backend_dir = Path(__file__).resolve().parent.parent
    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite+aiosqlite:///{db_path.as_posix()}"
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", revision],
        cwd=str(backend_dir),
        env=env,
        check=True,
        capture_output=True,
    )


async def _run_alembic_upgrade(db_path: Path, revision: str = "head") -> None:
    await asyncio.to_thread(_run_alembic_upgrade_sync, db_path, revision)


async def test_migrated_sqlite_schema_has_timestamp_server_defaults(tmp_path: Path) -> None:
    db_file = tmp_path / "migrated_defaults.db"
    await _run_alembic_upgrade(db_file, "head")

    conn = sqlite3.connect(db_file)
    try:
        for table in (
            "users",
            "api_keys",
            "sessions",
            "workflows",
            "workflow_steps",
            "frame_annotations",
            "uploads",
        ):
            cols = {r[1]: r for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
            assert cols["created_at"][3] == 1  # NOT NULL
            assert cols["created_at"][4] is not None  # server DEFAULT present
            assert cols["updated_at"][3] == 1
            assert cols["updated_at"][4] is not None

        # Verify raw SQL insert omitting created_at/updated_at succeeds via DB server default
        conn.execute(
            "INSERT INTO users (id, email, username, password_hash, role, is_active) "
            "VALUES ('raw-sql-1', 'raw@example.com', 'rawsql', 'hash', 'user', 1)"
        )
        row = conn.execute(
            "SELECT created_at, updated_at FROM users WHERE id = 'raw-sql-1'"
        ).fetchone()
        assert row is not None
        assert row[0] is not None and row[1] is not None
    finally:
        conn.close()


@pytest.mark.parametrize("target_rev", ["align_pg_timestamps_tz", "head"])
async def test_register_duplicate_login_and_timestamps_on_migrated_db(
    tmp_path: Path, target_rev: str
) -> None:
    """Reproduces the exact real-world migrated-DB flow:
    - Even on pre-patch migrated DB (`align_pg_timestamps_tz`) AND full `head`,
      ORM registration, duplicate rejection, login, API key creation, and
      timestamp persistence all succeed cleanly.
    """
    db_file = tmp_path / f"auth_{target_rev}.db"
    await _run_alembic_upgrade(db_file, target_rev)
    db_url = f"sqlite+aiosqlite:///{db_file.as_posix()}"

    engine = create_async_engine(db_url, future=True)
    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    app = create_app()

    async def _db_override():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = _db_override
    app.dependency_overrides[get_session_factory] = lambda: factory

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as ac:
            # 1. Register new user
            reg = await ac.post(
                "/api/v1/auth/register",
                json={
                    "email": "Alice@Example.com",
                    "username": "alice_user",
                    "password": "StrongPassword123!",
                },
            )
            assert reg.status_code == 201
            reg_body = reg.json()
            assert reg_body["user"]["email"] == "alice@example.com"
            assert reg_body["user"]["created_at"] is not None

            # 2. Duplicate email -> 409
            dup_email = await ac.post(
                "/api/v1/auth/register",
                json={
                    "email": "alice@example.com",
                    "username": "other_name",
                    "password": "StrongPassword123!",
                },
            )
            assert dup_email.status_code == 409

            # 3. Duplicate username -> 409
            dup_user = await ac.post(
                "/api/v1/auth/register",
                json={
                    "email": "other@example.com",
                    "username": "alice_user",
                    "password": "StrongPassword123!",
                },
            )
            assert dup_user.status_code == 409

            # 4. Login creates Session row with timestamps & updates last_login
            login = await ac.post(
                "/api/v1/auth/login",
                json={"username_or_email": "alice_user", "password": "StrongPassword123!"},
            )
            assert login.status_code == 200
            token = login.json()["access_token"]

            # 5. Create API key creates ApiKey row with timestamps
            key_res = await ac.post(
                "/api/v1/auth/api-keys",
                headers={"Authorization": f"Bearer {token}"},
                json={"name": "Migrated Test Key"},
            )
            assert key_res.status_code == 201
            assert key_res.json()["created_at"] is not None

        # 6. Inspect persisted ORM timestamps directly in migrated DB
        async with factory() as verify_session:
            user_row = (
                await verify_session.execute(select(User).where(User.username == "alice_user"))
            ).scalar_one()
            assert user_row.created_at is not None
            assert user_row.updated_at is not None
            assert user_row.last_login is not None

            sessions = (
                (
                    await verify_session.execute(
                        select(Session).where(Session.user_id == user_row.id)
                    )
                )
                .scalars()
                .all()
            )
            assert len(sessions) == 2
            assert all(s.created_at is not None and s.updated_at is not None for s in sessions)

            keys = (
                (await verify_session.execute(select(ApiKey).where(ApiKey.user_id == user_row.id)))
                .scalars()
                .all()
            )
            assert len(keys) == 1
            assert keys[0].created_at is not None and keys[0].updated_at is not None
    finally:
        await engine.dispose()
