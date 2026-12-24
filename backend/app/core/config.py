"""Application configuration.

Settings are loaded from environment variables / a `.env` file via
`pydantic-settings`. A single `Settings` class defines every configurable value;
environment-specific behaviour (e.g. docs enabled, CORS strictness, echo SQL) is
derived from the `environment` field rather than duplicated across classes, so
there is exactly one source of truth per key.

Usage:
    from app.core.config import get_settings
    settings = get_settings()
"""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache

from pydantic import AnyHttpUrl, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Insecure placeholder values. Fine for local development (zero-setup), but
# `Settings` refuses to start in production if either is still in effect —
# see `_forbid_insecure_production_defaults` below.
_INSECURE_DEV_SECRET_KEY = "dev-only-insecure-secret-key"
_DEV_DATABASE_URL_PREFIX = "sqlite"


class Environment(StrEnum):
    DEVELOPMENT = "development"
    STAGING = "staging"
    PRODUCTION = "production"
    TEST = "test"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # --- App ---
    environment: Environment = Environment.DEVELOPMENT
    project_name: str = "FlowMind"
    version: str = "0.1.0"
    api_v1_prefix: str = "/api/v1"
    secret_key: str = Field(default=_INSECURE_DEV_SECRET_KEY)

    # --- CORS ---
    backend_cors_origins: list[AnyHttpUrl] | list[str] = ["http://localhost:3000"]

    # --- Database ---
    database_url: str = "sqlite+aiosqlite:///./flowmind.db"
    database_echo: bool = False

    # --- Redis ---
    redis_url: str = "redis://localhost:6379/0"

    # --- Qdrant ---
    qdrant_url: str = "http://localhost:6333"
    qdrant_api_key: str | None = None

    # --- Logging ---
    log_level: str = "INFO"
    log_json: bool = True

    # --- Uploads ---
    upload_dir: str = "./storage/uploads"
    max_upload_size_mb: int = 500
    allowed_upload_extensions: list[str] = [".mp4"]
    allowed_upload_mime_types: list[str] = ["video/mp4"]

    # --- FFmpeg ---
    ffmpeg_path: str = "ffmpeg"
    ffprobe_path: str = "ffprobe"
    ffmpeg_timeout: int = 30

    # --- Transcription (faster-whisper, local, free) ---
    whisper_model_size: str = "base"
    whisper_device: str = "cpu"
    whisper_compute_type: str = "int8"
    whisper_language: str | None = None
    whisper_initial_prompt: str | None = (
        "Software walkthrough and technical tutorial covering web UI controls, "
        "settings, navigation menus, dialogs, forms, buttons, dashboards, "
        "API keys, tokens, webhooks, OAuth, SDKs, CLI commands, Git, pull requests, "
        "CI/CD pipelines, deployments, environment variables, databases, SQL, JSON, and REST APIs."
    )
    whisper_vad_filter: bool = True
    whisper_condition_on_previous_text: bool = False
    whisper_compression_ratio_threshold: float = 2.4
    whisper_no_speech_threshold: float = 0.6

    # --- Keyframe extraction ---
    keyframe_max_frames: int = Field(default=300, ge=1, le=2000)
    keyframe_max_analysis_frames: int = Field(default=300, ge=10, le=2000)
    keyframe_sampling_interval: float = Field(default=5.0, gt=0.0)
    keyframe_diff_threshold: int = Field(default=12, ge=1, le=64)
    keyframe_min_time_between_seconds: float = Field(default=0.5, gt=0.0)

    # --- Document generation & visual analysis (Gemini API, free tier) ---
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-2.5-flash"
    gemini_timeout: int = 60
    gemini_vision_max_frames: int = 30
    gemini_vision_min_interval_seconds: float = 0.25
    gemini_vision_max_image_dim: int = Field(default=1600, ge=320, le=4096)
    gemini_vision_dedup_hamming_threshold: int = Field(default=3, ge=0, le=16)
    gemini_vision_max_failure_ratio: float = Field(default=0.5, ge=0.0, le=1.0)

    # --- Rate limiting (in-memory per process) ---
    rate_limit_enabled: bool = True
    trust_proxy_headers: bool = False
    rate_limit_max_keys: int = Field(default=10_000, ge=100)
    auth_rate_limit_requests: int = 20
    auth_rate_limit_window_seconds: int = 60
    upload_rate_limit_requests: int = 30
    upload_rate_limit_window_seconds: int = 60

    @field_validator("backend_cors_origins", mode="before")
    @classmethod
    def _split_cors_origins(cls, value: str | list[str]) -> list[str]:
        if isinstance(value, str) and not value.startswith("["):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    @model_validator(mode="after")
    def _forbid_insecure_production_defaults(self) -> Settings:
        """Refuse to start in production with dev-only configuration.

        Checked here (rather than only at request time) so a misconfigured
        production deployment fails immediately at process startup — the
        first place `Settings()` is constructed — instead of serving traffic
        with an insecure secret key or against the local SQLite dev/test
        database. Development/staging/test are unaffected.
        """
        if self.environment != Environment.PRODUCTION:
            return self

        problems: list[str] = []
        if self.secret_key == _INSECURE_DEV_SECRET_KEY:
            problems.append("SECRET_KEY is still set to the insecure development default")
        if self.database_url.startswith(_DEV_DATABASE_URL_PREFIX):
            problems.append("DATABASE_URL points at the local SQLite development/test database")

        if problems:
            # Deliberately omit the actual secret_key/database_url values —
            # only names the problem, never the insecure value itself.
            raise ValueError(
                "Refusing to start with ENVIRONMENT=production: " + "; ".join(problems)
            )

        return self

    @property
    def is_production(self) -> bool:
        return self.environment == Environment.PRODUCTION

    @property
    def is_development(self) -> bool:
        return self.environment == Environment.DEVELOPMENT

    @property
    def is_test(self) -> bool:
        return self.environment == Environment.TEST

    @property
    def docs_url(self) -> str | None:
        return None if self.is_production else "/docs"

    @property
    def redoc_url(self) -> str | None:
        return None if self.is_production else "/redoc"

    @property
    def openapi_url(self) -> str | None:
        return None if self.is_production else "/openapi.json"


@lru_cache
def get_settings() -> Settings:
    return Settings()
