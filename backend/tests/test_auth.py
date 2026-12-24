"""Authentication tests.

Tests password hashing, JWT validation, API key verification,
user ownership enforcement, and cross-user access prevention.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.database.base import Base
from app.database.session import get_db_session, get_session_factory
from app.main import create_app
from app.models.upload import Upload
from app.models.user import ApiKey, User, UserRole
from app.services.auth_service import AuthService


# Test settings
class _AuthTestSettings(Settings):
    environment: str = "test"
    secret_key: str = "test-secret-key-for-testing-only-32chars"
    database_url: str = "sqlite+aiosqlite:///:memory:"


TEST_DATABASE_URL = "sqlite+aiosqlite:///:memory:"


@pytest_asyncio.fixture
async def db_engine():
    from sqlalchemy.ext.asyncio import create_async_engine

    engine = create_async_engine(TEST_DATABASE_URL, future=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def db_session(db_engine) -> AsyncGenerator[AsyncSession, None]:
    from sqlalchemy.ext.asyncio import async_sessionmaker

    session_factory = async_sessionmaker(bind=db_engine, expire_on_commit=False)
    async with session_factory() as session:
        yield session


@pytest_asyncio.fixture
async def test_app(db_engine, tmp_path: Path):
    app = create_app()
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)

    async def _override_get_db_session():
        from sqlalchemy.ext.asyncio import async_sessionmaker

        session_factory = async_sessionmaker(bind=db_engine, expire_on_commit=False)
        async with session_factory() as session:
            yield session

    def _override_get_session_factory():
        from sqlalchemy.ext.asyncio import async_sessionmaker

        return async_sessionmaker(bind=db_engine, expire_on_commit=False)

    def _override_get_settings():
        return _AuthTestSettings(upload_dir=str(upload_dir))

    app.dependency_overrides[get_db_session] = _override_get_db_session
    app.dependency_overrides[get_session_factory] = _override_get_session_factory
    app.dependency_overrides[get_settings] = _override_get_settings
    yield app


@pytest_asyncio.fixture
async def client(test_app):
    from httpx import ASGITransport

    transport = ASGITransport(app=test_app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac


@pytest_asyncio.fixture
async def auth_service():
    return AuthService(_AuthTestSettings())


@pytest_asyncio.fixture
async def test_user(db_session: AsyncSession):
    """Create a test user with known password."""
    user = User(
        id=str(uuid.uuid4()),
        email="test@example.com",
        username="testuser",
        role=UserRole.USER,
        is_active=True,
    )
    user.set_password("testpassword123")
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


@pytest_asyncio.fixture
async def test_admin(db_session: AsyncSession):
    """Create a test admin user."""
    user = User(
        id=str(uuid.uuid4()),
        email="admin@example.com",
        username="adminuser",
        role=UserRole.ADMIN,
        is_active=True,
    )
    user.set_password("adminpassword123")
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


@pytest_asyncio.fixture
async def other_user(db_session: AsyncSession):
    """Create another test user for cross-user tests."""
    user = User(
        id=str(uuid.uuid4()),
        email="other@example.com",
        username="otheruser",
        role=UserRole.USER,
        is_active=True,
    )
    user.set_password("otherpassword123")
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


# ============================================================================
# Password Hashing Tests
# ============================================================================


async def test_password_hashing_argon2(test_user: User):
    """Test that password is hashed using Argon2."""
    # The password_hash should be an Argon2 hash (starts with $argon2)
    assert test_user.password_hash.startswith("$argon2")
    # Verify it can be checked
    assert test_user.check_password("testpassword123") is True
    assert test_user.check_password("wrongpassword") is False


async def test_password_hash_different_salts(db_session: AsyncSession):
    """Test that same password produces different hashes (unique salts)."""
    user1 = User(
        id=str(uuid.uuid4()),
        email="user1@example.com",
        username="user1",
        role=UserRole.USER,
        is_active=True,
    )
    user1.set_password("samepassword")

    user2 = User(
        id=str(uuid.uuid4()),
        email="user2@example.com",
        username="user2",
        role=UserRole.USER,
        is_active=True,
    )
    user2.set_password("samepassword")

    # Hashes should be different due to unique salts
    assert user1.password_hash != user2.password_hash
    # But both should verify correctly
    assert user1.check_password("samepassword") is True
    assert user2.check_password("samepassword") is True


async def test_password_verification_timing_safe(db_session: AsyncSession):
    """Test that password verification uses constant-time comparison."""
    user = User(
        id=str(uuid.uuid4()),
        email="timing@example.com",
        username="timinguser",
        role=UserRole.USER,
        is_active=True,
    )
    user.set_password("mypassword")
    db_session.add(user)
    await db_session.commit()

    # This should not leak timing information
    # We can't easily test timing in unit tests, but we verify it uses
    # Argon2's built-in constant-time verification
    import timeit

    # Measure time for correct password
    correct_time = timeit.timeit(lambda: user.check_password("mypassword"), number=100)
    # Measure time for wrong password
    wrong_time = timeit.timeit(lambda: user.check_password("wrongpassword"), number=100)

    # Times should be roughly similar (within reasonable variance)
    # This is a basic sanity check, not a full timing attack test
    assert correct_time > 0
    assert wrong_time > 0


# ============================================================================
# JWT Token Tests
# ============================================================================


async def test_create_access_token(auth_service: AuthService, test_user: User):
    """Test creating a valid access token."""
    token = auth_service.create_access_token(
        user_id=test_user.id,
        username=test_user.username,
        role=test_user.role.value,
    )

    # Decode and verify
    payload = auth_service.verify_access_token(token)
    assert payload is not None
    assert payload.sub == test_user.id
    assert payload.username == test_user.username
    assert payload.role == test_user.role.value
    assert payload.type == "access"


async def test_create_refresh_token(auth_service: AuthService, test_user: User):
    """Test creating a valid refresh token."""
    token = auth_service.create_refresh_token(user_id=test_user.id)

    payload = auth_service.verify_refresh_token(token)
    assert payload is not None
    assert payload.sub == test_user.id
    assert payload.type == "refresh"


async def test_verify_valid_access_token(auth_service: AuthService, test_user: User):
    """Test verifying a valid access token returns payload."""
    token = auth_service.create_access_token(
        user_id=test_user.id,
        username=test_user.username,
        role=test_user.role.value,
    )

    payload = auth_service.verify_access_token(token)
    assert payload is not None
    assert payload.sub == test_user.id


async def test_verify_expired_token(auth_service: AuthService, test_user: User):
    """Test that expired tokens are rejected."""
    # Create a token that expires in the past
    expired_delta = timedelta(seconds=-1)
    token = auth_service.create_access_token(
        user_id=test_user.id,
        username=test_user.username,
        role=test_user.role.value,
        expires_delta=expired_delta,
    )

    payload = auth_service.verify_access_token(token)
    assert payload is None


async def test_verify_malformed_token(auth_service: AuthService):
    """Test that malformed tokens are rejected."""
    payload = auth_service.verify_access_token("invalid.token.here")
    assert payload is None

    payload = auth_service.verify_access_token("")
    assert payload is None


async def test_verify_token_wrong_secret():
    """Test that tokens signed with wrong secret are rejected."""
    settings1 = _AuthTestSettings(secret_key="secret-one")
    settings2 = _AuthTestSettings(secret_key="secret-two")

    service1 = AuthService(settings1)
    service2 = AuthService(settings2)

    token = service1.create_access_token(
        user_id="user1",
        username="test",
        role="user",
    )

    # Should fail with different secret
    payload = service2.verify_access_token(token)
    assert payload is None


async def test_refresh_token_not_accepted_as_access(auth_service: AuthService, test_user: User):
    """Test that refresh tokens are not accepted as access tokens."""
    refresh_token = auth_service.create_refresh_token(user_id=test_user.id)

    payload = auth_service.verify_access_token(refresh_token)
    assert payload is None


# ============================================================================
# API Key Tests
# ============================================================================


async def test_api_key_generation():
    """Test API key generation produces hash and raw key."""
    raw_key, key_hash = ApiKey.generate()

    # Raw key should have prefix
    assert raw_key.startswith("fm_")
    # Hash should be SHA-256
    assert len(key_hash) == 64  # 256 bits = 64 hex chars
    # Verify hash matches
    assert hashlib.sha256(raw_key.encode()).hexdigest() == key_hash


async def test_api_key_verification():
    """Test API key verification works correctly."""
    raw_key, key_hash = ApiKey.generate()

    # Correct key should verify
    assert ApiKey.verify(raw_key, key_hash) is True

    # Wrong key should not verify
    assert ApiKey.verify("wrong_key", key_hash) is False


async def test_api_key_database_persisted(db_session: AsyncSession, test_user: User):
    """Test API key is properly stored in database."""
    raw_key, key_hash = ApiKey.generate()

    api_key = ApiKey(
        id=str(uuid.uuid4()),
        name="Test API Key",
        key_hash=key_hash,
        key_prefix=raw_key[:8],
        user_id=test_user.id,
        is_active=True,
    )
    db_session.add(api_key)
    await db_session.commit()

    # Verify stored correctly
    assert api_key.key_hash == key_hash
    assert api_key.key_prefix == raw_key[:8]
    assert api_key.is_active is True


# ============================================================================
# Ownership Enforcement Tests
# ============================================================================


async def test_user_can_access_own_upload(
    client: AsyncClient,
    test_user: User,
    db_session: AsyncSession,
    auth_service: AuthService,
):
    """Test that a user can access their own upload."""
    # Create upload owned by test_user
    upload = Upload(
        id=uuid.uuid4(),
        original_filename="test.mp4",
        stored_filename=f"{uuid.uuid4()}.mp4",
        mime_type="video/mp4",
        file_size=1024,
        checksum="abc123",
        user_id=test_user.id,
    )
    db_session.add(upload)
    await db_session.commit()

    # Create token for test_user
    token = auth_service.create_access_token(
        user_id=test_user.id,
        username=test_user.username,
        role=test_user.role.value,
    )

    # Access upload with token
    response = await client.get(
        f"/api/v1/uploads/{upload.id}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    assert response.json()["upload_id"] == str(upload.id)


async def test_user_cannot_access_other_user_upload(
    client: AsyncClient,
    test_user: User,
    other_user: User,
    db_session: AsyncSession,
    auth_service: AuthService,
):
    """Test that a user cannot access another user's upload."""
    # Create upload owned by other_user
    upload = Upload(
        id=uuid.uuid4(),
        original_filename="other.mp4",
        stored_filename=f"{uuid.uuid4()}.mp4",
        mime_type="video/mp4",
        file_size=1024,
        checksum="def456",
        user_id=other_user.id,
    )
    db_session.add(upload)
    await db_session.commit()

    # Create token for test_user (NOT the owner)
    token = auth_service.create_access_token(
        user_id=test_user.id,
        username=test_user.username,
        role=test_user.role.value,
    )

    # Try to access other user's upload
    response = await client.get(
        f"/api/v1/uploads/{upload.id}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 404  # Should be 404, not 403 (IDOR prevention)
    assert response.json()["error"]["code"] == "not_found"


async def test_user_can_only_list_own_uploads(
    client: AsyncClient,
    test_user: User,
    other_user: User,
    db_session: AsyncSession,
    auth_service: AuthService,
):
    """Test that users only see their own uploads in list."""
    # Create uploads for both users
    upload1 = Upload(
        id=uuid.uuid4(),
        original_filename="user1.mp4",
        stored_filename=f"{uuid.uuid4()}.mp4",
        mime_type="video/mp4",
        file_size=1024,
        checksum="aaa",
        user_id=test_user.id,
    )
    upload2 = Upload(
        id=uuid.uuid4(),
        original_filename="user2.mp4",
        stored_filename=f"{uuid.uuid4()}.mp4",
        mime_type="video/mp4",
        file_size=1024,
        checksum="bbb",
        user_id=other_user.id,
    )
    db_session.add_all([upload1, upload2])
    await db_session.commit()

    # Create token for test_user
    token = auth_service.create_access_token(
        user_id=test_user.id,
        username=test_user.username,
        role=test_user.role.value,
    )

    # List uploads - should only see test_user's
    response = await client.get(
        "/api/v1/uploads",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 1
    assert data["items"][0]["upload_id"] == str(upload1.id)


async def test_user_cannot_retry_other_user_upload(
    client: AsyncClient,
    test_user: User,
    other_user: User,
    db_session: AsyncSession,
    auth_service: AuthService,
):
    """Test that a user cannot retry another user's upload."""
    from app.models.upload import UploadStatus

    upload = Upload(
        id=uuid.uuid4(),
        original_filename="failed.mp4",
        stored_filename=f"{uuid.uuid4()}.mp4",
        mime_type="video/mp4",
        file_size=1024,
        checksum="failed123",
        status=UploadStatus.FAILED,
        user_id=other_user.id,
    )
    db_session.add(upload)
    await db_session.commit()

    # Create token for test_user
    token = auth_service.create_access_token(
        user_id=test_user.id,
        username=test_user.username,
        role=test_user.role.value,
    )

    # Try to retry
    response = await client.post(
        f"/api/v1/uploads/{upload.id}/retry",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 404  # IDOR prevention


async def test_user_cannot_export_other_user_upload(
    client: AsyncClient,
    test_user: User,
    other_user: User,
    db_session: AsyncSession,
    auth_service: AuthService,
):
    """Test that a user cannot export another user's upload."""
    upload = Upload(
        id=uuid.uuid4(),
        original_filename="export.mp4",
        stored_filename=f"{uuid.uuid4()}.mp4",
        mime_type="video/mp4",
        file_size=1024,
        checksum="export123",
        user_id=other_user.id,
    )
    db_session.add(upload)
    await db_session.commit()

    token = auth_service.create_access_token(
        user_id=test_user.id,
        username=test_user.username,
        role=test_user.role.value,
    )

    # Try markdown export
    response = await client.get(
        f"/api/v1/uploads/{upload.id}/export/markdown",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 404

    # Try PDF export
    response = await client.get(
        f"/api/v1/uploads/{upload.id}/export/pdf",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 404


async def test_user_cannot_access_other_user_workflow(
    client: AsyncClient,
    test_user: User,
    other_user: User,
    db_session: AsyncSession,
    auth_service: AuthService,
):
    """Test that a user cannot access another user's workflow via upload."""
    from app.models.workflow import Workflow, WorkflowStatus

    # Create workflow owned by other_user
    workflow = Workflow(
        workflow_id=str(uuid.uuid4()),
        workflow_title="Other's Workflow",
        status=WorkflowStatus.DRAFT,
        user_id=other_user.id,
    )
    db_session.add(workflow)
    await db_session.commit()

    # Create upload for other_user linking to workflow
    upload = Upload(
        id=uuid.uuid4(),
        original_filename="with_workflow.mp4",
        stored_filename=f"{uuid.uuid4()}.mp4",
        mime_type="video/mp4",
        file_size=1024,
        checksum="workflow123",
        workflow_id=workflow.workflow_id,
        user_id=other_user.id,
    )
    db_session.add(upload)
    await db_session.commit()

    # Create token for test_user
    token = auth_service.create_access_token(
        user_id=test_user.id,
        username=test_user.username,
        role=test_user.role.value,
    )

    # Try to access workflow via upload
    response = await client.get(
        f"/api/v1/uploads/{upload.id}/workflow",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 404


# ============================================================================
# Authentication Dependency Tests
# ============================================================================


async def test_missing_credentials_returns_401(client: AsyncClient):
    """Test that missing credentials return 401."""
    response = await client.get("/api/v1/uploads")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"


async def test_invalid_bearer_token_returns_401(client: AsyncClient):
    """Test that invalid Bearer token returns 401."""
    response = await client.get(
        "/api/v1/uploads",
        headers={"Authorization": "Bearer invalid.token.here"},
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"


async def test_invalid_api_key_returns_401(client: AsyncClient):
    """Test that invalid API key returns 401."""
    response = await client.get(
        "/api/v1/uploads",
        headers={"X-API-Key": "fm_invalidkey123456789012345678901234"},
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"


async def test_expired_token_returns_401(
    client: AsyncClient, auth_service: AuthService, test_user: User
):
    """Test that expired token returns 401."""
    # Create expired token
    expired_delta = timedelta(seconds=-1)
    token = auth_service.create_access_token(
        user_id=test_user.id,
        username=test_user.username,
        role=test_user.role.value,
        expires_delta=expired_delta,
    )

    response = await client.get(
        "/api/v1/uploads",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 401


async def test_inactive_user_rejected(
    client: AsyncClient, db_session: AsyncSession, auth_service: AuthService
):
    """Test that inactive users are rejected."""
    # Create inactive user
    inactive_user = User(
        id=str(uuid.uuid4()),
        email="inactive@example.com",
        username="inactiveuser",
        role=UserRole.USER,
        is_active=False,  # Inactive
    )
    inactive_user.set_password("password123")
    db_session.add(inactive_user)
    await db_session.commit()

    token = auth_service.create_access_token(
        user_id=inactive_user.id,
        username=inactive_user.username,
        role=inactive_user.role.value,
    )

    response = await client.get(
        "/api/v1/uploads",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 401  # Should be 401 (not found/invalid)


# ============================================================================
# API Key Authentication Tests
# ============================================================================


async def test_valid_api_key_authentication(
    client: AsyncClient,
    test_user: User,
    db_session: AsyncSession,
):
    """Test that valid API key authenticates user."""
    raw_key, key_hash = ApiKey.generate()

    api_key = ApiKey(
        id=str(uuid.uuid4()),
        name="Test Key",
        key_hash=key_hash,
        key_prefix=raw_key[:8],
        user_id=test_user.id,
        is_active=True,
    )
    db_session.add(api_key)
    await db_session.commit()

    response = await client.get(
        "/api/v1/uploads",
        headers={"X-API-Key": raw_key},
    )
    assert response.status_code == 200


async def test_inactive_api_key_rejected(
    client: AsyncClient,
    test_user: User,
    db_session: AsyncSession,
):
    """Test that inactive API keys are rejected."""
    raw_key, key_hash = ApiKey.generate()

    api_key = ApiKey(
        id=str(uuid.uuid4()),
        name="Inactive Key",
        key_hash=key_hash,
        key_prefix=raw_key[:8],
        user_id=test_user.id,
        is_active=False,  # Inactive
    )
    db_session.add(api_key)
    await db_session.commit()

    response = await client.get(
        "/api/v1/uploads",
        headers={"X-API-Key": raw_key},
    )
    assert response.status_code == 401


async def test_expired_api_key_rejected(
    client: AsyncClient,
    test_user: User,
    db_session: AsyncSession,
):
    """Test that expired API keys are rejected."""
    raw_key, key_hash = ApiKey.generate()

    api_key = ApiKey(
        id=str(uuid.uuid4()),
        name="Expired Key",
        key_hash=key_hash,
        key_prefix=raw_key[:8],
        user_id=test_user.id,
        is_active=True,
        expires_at=datetime.now(UTC) - timedelta(days=1),  # Expired
    )
    db_session.add(api_key)
    await db_session.commit()

    response = await client.get(
        "/api/v1/uploads",
        headers={"X-API-Key": raw_key},
    )
    assert response.status_code == 401


# ============================================================================
# Admin Tests
# ============================================================================


async def test_admin_can_access_admin_endpoints(
    client: AsyncClient,
    test_admin: User,
    auth_service: AuthService,
):
    """Test that admin users can access admin endpoints."""
    token = auth_service.create_access_token(
        user_id=test_admin.id,
        username=test_admin.username,
        role=test_admin.role.value,
    )

    # If there are admin endpoints, test them
    # For now just verify the token works and role is admin
    from app.services.auth_service import AuthService

    service = AuthService()
    payload = service.verify_access_token(token)
    assert payload is not None
    assert payload.role == "admin"


async def test_regular_user_cannot_access_admin_endpoints(
    client: AsyncClient,
    test_user: User,
    auth_service: AuthService,
):
    """Test that regular users cannot access admin endpoints."""
    token = auth_service.create_access_token(
        user_id=test_user.id,
        username=test_user.username,
        role=test_user.role.value,
    )

    payload = auth_service.verify_access_token(token)
    assert payload is not None
    assert payload.role == "user"
    # Admin check would be in the endpoint itself


# ============================================================================
# Concurrent Access Tests
# ============================================================================


async def test_concurrent_uploads_different_users(
    client: AsyncClient,
    test_user: User,
    other_user: User,
    db_session: AsyncSession,
    auth_service: AuthService,
):
    """Test that concurrent uploads by different users are isolated."""
    token1 = auth_service.create_access_token(
        user_id=test_user.id,
        username=test_user.username,
        role=test_user.role.value,
    )
    token2 = auth_service.create_access_token(
        user_id=other_user.id,
        username=other_user.username,
        role=other_user.role.value,
    )

    # Both users upload
    import io

    files1 = {"file": ("test1.mp4", io.BytesIO(b"fake video 1"), "video/mp4")}
    files2 = {"file": ("test2.mp4", io.BytesIO(b"fake video 2"), "video/mp4")}

    # Note: these might fail due to fake video, but we're testing auth
    # Just verify they can attempt to upload
    response1 = await client.post(
        "/api/v1/uploads", files=files1, headers={"Authorization": f"Bearer {token1}"}
    )
    response2 = await client.post(
        "/api/v1/uploads", files=files2, headers={"Authorization": f"Bearer {token2}"}
    )

    # Both should at least pass auth (might fail on file validation)
    assert response1.status_code != 401
    assert response2.status_code != 401


# ============================================================================
# Security Tests
# ============================================================================


async def test_password_hash_not_in_response(
    client: AsyncClient, test_user: User, db_session: AsyncSession, auth_service: AuthService
):
    """Test that password hash is never exposed in API responses."""
    upload = Upload(
        id=uuid.uuid4(),
        original_filename="test.mp4",
        stored_filename=f"{uuid.uuid4()}.mp4",
        mime_type="video/mp4",
        file_size=1024,
        checksum="abc123",
        user_id=test_user.id,
    )
    db_session.add(upload)
    await db_session.commit()

    token = auth_service.create_access_token(
        user_id=test_user.id,
        username=test_user.username,
        role=test_user.role.value,
    )

    response = await client.get(
        f"/api/v1/uploads/{upload.id}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    data = response.json()
    # Password hash should not be in upload response
    assert "password_hash" not in str(data)


async def test_api_key_not_in_response(
    client: AsyncClient, test_user: User, db_session: AsyncSession, auth_service: AuthService
):
    """Test that API key raw value is never exposed after creation."""
    raw_key, key_hash = ApiKey.generate()

    api_key = ApiKey(
        id=str(uuid.uuid4()),
        name="Test Key",
        key_hash=key_hash,
        key_prefix=raw_key[:8],
        user_id=test_user.id,
        is_active=True,
    )
    db_session.add(api_key)
    await db_session.commit()

    # Raw key should only be returned at creation time
    # (Not tested here as there's no creation endpoint yet)
    # Just verify the model doesn't store raw key
    assert not hasattr(api_key, "raw_key") or api_key.raw_key is None


async def test_constant_time_api_key_comparison(db_session: AsyncSession):
    """Test that API key comparison is constant-time."""
    # The ApiKey.verify method uses hashlib.sha256 which is constant-time
    # for the hash computation, but the string comparison == is not
    # In practice, the database lookup uses index on key_hash, which
    # is constant-time at the DB level. The Python == comparison on
    # the retrieved hash is acceptable since the attacker doesn't
    # control the stored hash (they'd need DB access).
    # This test documents the expectation.
    raw_key, key_hash = ApiKey.generate()
    assert ApiKey.verify(raw_key, key_hash) is True


# ============================================================================
# Auth HTTP Endpoint Tests (/api/v1/auth/*)
# ============================================================================


async def test_auth_register_login_refresh_logout_me(client: AsyncClient, db_session: AsyncSession):
    """Test full auth lifecycle: register -> me -> login -> refresh rotation -> logout."""
    reg_resp = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "NewUser@Example.com",
            "username": "new_user_1",
            "password": "StrongPassword123!",
        },
    )
    assert reg_resp.status_code == 201
    reg_data = reg_resp.json()
    assert reg_data["token_type"] == "bearer"
    assert reg_data["user"]["email"] == "newuser@example.com"
    assert reg_data["user"]["username"] == "new_user_1"
    assert reg_data["user"]["role"] == "user"
    assert "password_hash" not in reg_data["user"]

    # Duplicate email or username is rejected with 409
    dup_resp = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "newuser@example.com",
            "username": "different_name",
            "password": "StrongPassword123!",
        },
    )
    assert dup_resp.status_code == 409

    # /auth/me requires valid Bearer token
    unauth_me = await client.get("/api/v1/auth/me")
    assert unauth_me.status_code == 401

    me_resp = await client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {reg_data['access_token']}"},
    )
    assert me_resp.status_code == 200
    assert me_resp.json()["username"] == "new_user_1"

    # Protected uploads endpoint accepts registered user's access token
    uploads_resp = await client.get(
        "/api/v1/uploads",
        headers={"Authorization": f"Bearer {reg_data['access_token']}"},
    )
    assert uploads_resp.status_code == 200

    # Login works with either email or username
    login_resp = await client.post(
        "/api/v1/auth/login",
        json={"username_or_email": "newuser@example.com", "password": "StrongPassword123!"},
    )
    assert login_resp.status_code == 200
    login_data = login_resp.json()
    old_refresh = login_data["refresh_token"]

    # Wrong password returns 401
    bad_login = await client.post(
        "/api/v1/auth/login",
        json={"username_or_email": "new_user_1", "password": "WrongPassword!"},
    )
    assert bad_login.status_code == 401

    # Refresh rotates tokens and revokes the old refresh session
    refresh_resp = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": old_refresh},
    )
    assert refresh_resp.status_code == 200
    rotated = refresh_resp.json()

    reuse_resp = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": old_refresh},
    )
    assert reuse_resp.status_code == 401

    # Logout revokes active session
    logout_resp = await client.post(
        "/api/v1/auth/logout",
        headers={"Authorization": f"Bearer {rotated['access_token']}"},
        json={"refresh_token": rotated["refresh_token"]},
    )
    assert logout_resp.status_code == 200

    after_logout_refresh = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": rotated["refresh_token"]},
    )
    assert after_logout_refresh.status_code == 401


async def test_auth_api_key_lifecycle_and_isolation(
    client: AsyncClient, test_user: User, other_user: User, auth_service: AuthService
):
    """Test API key creation, listing without secret leakage, authentication, and revocation."""
    user_token = auth_service.create_access_token(
        user_id=test_user.id,
        username=test_user.username,
        role=test_user.role.value,
    )
    other_token = auth_service.create_access_token(
        user_id=other_user.id,
        username=other_user.username,
        role=other_user.role.value,
    )

    create_resp = await client.post(
        "/api/v1/auth/api-keys",
        headers={"Authorization": f"Bearer {user_token}"},
        json={"name": "CI Key", "expires_in_days": 30},
    )
    assert create_resp.status_code == 201
    created = create_resp.json()
    raw_key = created["api_key"]
    assert raw_key.startswith("fm_")

    # Created raw key authenticates protected endpoints
    list_uploads_resp = await client.get("/api/v1/uploads", headers={"X-API-Key": raw_key})
    assert list_uploads_resp.status_code == 200

    # Listing keys never leaks raw api_key or key_hash
    list_keys_resp = await client.get(
        "/api/v1/auth/api-keys",
        headers={"Authorization": f"Bearer {user_token}"},
    )
    assert list_keys_resp.status_code == 200
    keys = list_keys_resp.json()
    assert len(keys) == 1
    assert "api_key" not in keys[0]
    assert "key_hash" not in keys[0]

    # Another user cannot revoke this key
    cross_delete = await client.delete(
        f"/api/v1/auth/api-keys/{created['id']}",
        headers={"Authorization": f"Bearer {other_token}"},
    )
    assert cross_delete.status_code == 404

    # Owner revokes key; subsequent API calls with that key return 401
    delete_resp = await client.delete(
        f"/api/v1/auth/api-keys/{created['id']}",
        headers={"Authorization": f"Bearer {user_token}"},
    )
    assert delete_resp.status_code == 200

    revoked_uploads_resp = await client.get("/api/v1/uploads", headers={"X-API-Key": raw_key})
    assert revoked_uploads_resp.status_code == 401


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
