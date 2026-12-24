"""Aggregates all v1 endpoint routers into a single APIRouter."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.v1.endpoints import auth, health, upload, version

api_router = APIRouter()

api_router.include_router(health.router)
api_router.include_router(version.router)
api_router.include_router(auth.router)
api_router.include_router(upload.router)
