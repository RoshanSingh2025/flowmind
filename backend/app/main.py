"""FlowMind API entrypoint.

Application factory pattern: `create_app()` builds and wires the FastAPI
instance (middleware, routers, exception handlers) so tests can construct
fresh, isolated app instances instead of importing a module-level singleton.
"""

from __future__ import annotations

import asyncio
import sys

# Windows only: SelectorEventLoop (which asyncio can default to depending on
# how the process is started, e.g. under uvicorn --reload) does not support
# subprocesses at all (asyncio.create_subprocess_exec raises
# NotImplementedError). ffmpeg.py's probe_video/generate_thumbnail/
# extract_audio all shell out via subprocesses, so this must be
# ProactorEventLoop on Windows. Set before anything else runs, since the
# policy has to be in place before uvicorn creates its event loop.
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.exc import SQLAlchemyError

from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.error_handlers import register_exception_handlers
from app.core.logging import configure_logging, get_logger
from app.core.middleware import LoggingMiddleware, RequestIDMiddleware
from app.core.rate_limit import InMemoryRateLimiter
from app.database.session import get_session_factory
from app.repositories.job_repository import ProcessingJobRepository
from app.repositories.upload_repository import UploadRepository

settings = get_settings()
configure_logging(settings)
logger = get_logger(__name__)


async def _recover_orphaned_uploads(app: FastAPI) -> None:
    """Recover uploads and processing jobs left active after an unclean shutdown."""
    factory_provider = app.dependency_overrides.get(get_session_factory, get_session_factory)
    session_factory = factory_provider()
    try:
        async with session_factory() as session:
            recovered_uploads = await UploadRepository(session).recover_stale_processing_uploads()
            recovered_jobs = await ProcessingJobRepository(session).recover_stale_jobs()
            await session.commit()
            if recovered_uploads or recovered_jobs:
                logger.warning(
                    "stale_processing_uploads_recovered",
                    count=recovered_uploads,
                    jobs_count=recovered_jobs,
                )
    except SQLAlchemyError as exc:
        logger.warning("startup_recovery_skipped", error=str(exc))


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    import asyncio

    loop = asyncio.get_running_loop()

    logger.info(
        "event_loop",
        loop_type=type(loop).__name__,
        loop_module=type(loop).__module__,
    )

    await _recover_orphaned_uploads(app)

    logger.info(
        "application_startup",
        environment=settings.environment.value,
        version=settings.version,
    )

    yield

    logger.info("application_shutdown")


def create_app() -> FastAPI:
    app = FastAPI(
        title=settings.project_name,
        version=settings.version,
        docs_url=settings.docs_url,
        redoc_url=settings.redoc_url,
        openapi_url=settings.openapi_url,
        lifespan=lifespan,
    )
    app.state.rate_limiter = InMemoryRateLimiter(max_keys=settings.rate_limit_max_keys)

    # --- Middleware (order matters: outermost added last executes first) ---
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[str(origin).rstrip("/") for origin in settings.backend_cors_origins],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID"],
    )
    app.add_middleware(LoggingMiddleware)
    app.add_middleware(RequestIDMiddleware)

    # --- Exception handling ---
    register_exception_handlers(app)

    # --- Routers ---
    app.include_router(api_router, prefix=settings.api_v1_prefix)

    return app


app = create_app()
