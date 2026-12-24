"""Tests for keyframe evidence persistence and authenticated frame serving."""

from __future__ import annotations

import json
import uuid
from pathlib import Path

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.upload import Upload, UploadStatus
from app.models.user import User, UserRole
from app.services.auth_service import AuthService

_PNG_HEADER = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"


async def _seed_upload_with_frame(
    db_session: AsyncSession,
    upload_dir: Path,
    owner: User,
    *,
    frame_index: int = 0,
) -> Upload:
    upload_id = uuid.uuid4()
    upload = Upload(
        id=upload_id,
        original_filename="frames.mp4",
        stored_filename=f"{upload_id}.mp4",
        mime_type="video/mp4",
        file_size=512,
        checksum="f" * 64,
        status=UploadStatus.COMPLETED,
        user_id=owner.id,
    )
    db_session.add(upload)
    await db_session.commit()
    await db_session.refresh(upload)

    keyframes_dir = upload_dir / "keyframes" / str(upload.id)
    keyframes_dir.mkdir(parents=True, exist_ok=True)
    (keyframes_dir / f"frame_{frame_index:06d}.png").write_bytes(_PNG_HEADER)
    (keyframes_dir / "manifest.json").write_text(
        json.dumps(
            [
                {
                    "frame_index": frame_index,
                    "timestamp_seconds": 1.25,
                    "sha256_hash": "0" * 64,
                    "phash": "0" * 16,
                    "width": 160,
                    "height": 120,
                }
            ]
        ),
        encoding="utf-8",
    )
    return upload


async def test_get_upload_frame_returns_png_for_owner(
    test_app: FastAPI,
    client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    tmp_path: Path,
) -> None:
    test_app.dependency_overrides[get_settings] = lambda: get_settings().model_copy(
        update={"upload_dir": str(tmp_path)}
    )
    upload = await _seed_upload_with_frame(db_session, tmp_path, test_user, frame_index=2)

    resp = await client.get(f"/api/v1/uploads/{upload.id}/frames/2")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/png"
    assert resp.headers.get("cache-control") == "private, max-age=3600"
    assert resp.content.startswith(b"\x89PNG")

    results_resp = await client.get(f"/api/v1/uploads/{upload.id}/results")
    assert results_resp.status_code == 200
    frames = results_resp.json()["frames"]
    assert len(frames) == 1
    assert frames[0]["url"] == f"/api/v1/uploads/{upload.id}/frames/2"
    assert str(tmp_path) not in json.dumps(frames)


async def test_get_upload_frame_missing_and_invalid_identifiers(
    test_app: FastAPI,
    client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    tmp_path: Path,
) -> None:
    test_app.dependency_overrides[get_settings] = lambda: get_settings().model_copy(
        update={"upload_dir": str(tmp_path)}
    )
    upload = await _seed_upload_with_frame(db_session, tmp_path, test_user, frame_index=0)

    # Missing frame on valid upload
    missing = await client.get(f"/api/v1/uploads/{upload.id}/frames/999")
    assert missing.status_code == 404

    # Unknown upload UUID
    unknown_upload = await client.get(f"/api/v1/uploads/{uuid.uuid4()}/frames/0")
    assert unknown_upload.status_code == 404

    # Invalid negative frame index -> 422 validation error
    negative = await client.get(f"/api/v1/uploads/{upload.id}/frames/-1")
    assert negative.status_code == 422

    # Non-integer / path-traversal identifiers never serve filesystem paths (422 or 404)
    non_int = await client.get(f"/api/v1/uploads/{upload.id}/frames/notanint")
    assert non_int.status_code == 422

    traversal = await client.get(f"/api/v1/uploads/{upload.id}/frames/..%2Fsecret")
    assert traversal.status_code in (404, 422)

    bad_uuid = await client.get("/api/v1/uploads/not-a-uuid/frames/0")
    assert bad_uuid.status_code == 422


async def test_get_upload_frame_requires_auth_and_owner(
    test_app: FastAPI,
    db_session: AsyncSession,
    test_user: User,
    tmp_path: Path,
) -> None:
    test_app.dependency_overrides[get_settings] = lambda: get_settings().model_copy(
        update={"upload_dir": str(tmp_path)}
    )
    upload = await _seed_upload_with_frame(db_session, tmp_path, test_user, frame_index=0)

    other_user = User(
        id=str(uuid.uuid4()),
        email="other-frames@example.com",
        username="otherframes",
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

    async with AsyncClient(
        transport=ASGITransport(app=test_app), base_url="http://testserver"
    ) as ac:
        unauth = await ac.get(f"/api/v1/uploads/{upload.id}/frames/0")
        assert unauth.status_code == 401

        cross_user = await ac.get(
            f"/api/v1/uploads/{upload.id}/frames/0",
            headers={"Authorization": f"Bearer {other_token}"},
        )
        assert cross_user.status_code == 404
