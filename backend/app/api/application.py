"""FastAPI application factory for Weave's local-development interface."""

from __future__ import annotations

import logging
import asyncio
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Depends
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.api.task_routes import router as task_router
from app.services.task_storage import TaskStorage
from app.artifacts.service import ArtifactService
from app.artifacts.routes import router as artifact_router
from pathlib import Path
from app.api.routes import router
from app.api.upload_routes import router as upload_router
from app.api.research_routes import router as research_router
from app.api.request_limits import LocalRequestBoundary
from app.api.dependencies import get_document_storage
from app.services.workflow_runtime import WorkflowRuntime


from app.api.auth_routes import router as auth_router, require_session
from app.services.authentication import AuthStore

logger = logging.getLogger(__name__)


def create_app(*, workflow_runtime: WorkflowRuntime | None = None) -> FastAPI:
    """Create the local API without constructing or contacting live providers."""

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        encoded = os.getenv("WEAVE_PASSWORD_HASH")
        auth_path = os.getenv("WEAVE_AUTH_DB", str(Path(os.getenv("WEAVE_TASK_DB", str(Path(__file__).resolve().parents[2] / ".local-tasks" / "tasks.sqlite3"))).with_name("auth.sqlite3")))
        application.state.auth_store = AuthStore(auth_path, encoded) if encoded else None
        runtime = workflow_runtime or WorkflowRuntime()
        application.state.workflow_runtime = runtime
        # Initialise the cached upload store before worker threads can race its first construction.
        if os.getenv("WEAVE_DOCUMENT_ROOT"):
            get_document_storage()
        application.state.task_storage = TaskStorage(os.getenv("WEAVE_TASK_DB", str(Path(__file__).resolve().parents[2] / ".local-tasks" / "tasks.sqlite3")))
        application.state.artifacts = ArtifactService(application.state.task_storage.path)
        async def periodic_cleanup():
            while True:
                await asyncio.to_thread(application.state.task_storage.prune)
                await asyncio.to_thread(application.state.artifacts.cleanup)
                if os.getenv("WEAVE_DOCUMENT_ROOT"):
                    try: await asyncio.to_thread(get_document_storage().cleanup)
                    except Exception: logger.warning("Controlled document cleanup could not complete")
                await asyncio.sleep(3600)
        cleanup = asyncio.create_task(periodic_cleanup())
        try:
            yield
        finally:
            cleanup.cancel()
            try: await cleanup
            except asyncio.CancelledError: pass
            await runtime.shutdown()
            application.state.task_storage.close()
            if application.state.auth_store: application.state.auth_store.close()

    application = FastAPI(
        title="Weave Local Task API",
        description=(
            "Local-development interface for controlled Weave task execution. "
            "Bind only to 127.0.0.1; sensitive APIs require a password session."
        ),
        version="1.0.0",
        lifespan=lifespan,
        dependencies=[Depends(require_session)],
    )
    application.include_router(auth_router)
    application.include_router(router)
    application.include_router(task_router)
    application.include_router(artifact_router)
    application.include_router(upload_router)
    application.include_router(research_router)
    application.add_middleware(LocalRequestBoundary)

    @application.exception_handler(RequestValidationError)
    async def validation_error_handler(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        # Deliberately omit rejected input values and validator context from the
        # response because either can contain user or provider-sensitive data.
        errors = [
            {
                "loc": list(error["loc"]),
                "type": error["type"],
                "msg": error["msg"],
            }
            for error in exc.errors()
        ]
        return JSONResponse(status_code=422, content={"detail": errors})

    @application.exception_handler(Exception)
    async def unexpected_error_handler(
        request: Request, exc: Exception
    ) -> JSONResponse:
        logger.error(
            "Unexpected local API failure for %s %s (%s)",
            request.method,
            request.url.path,
            type(exc).__name__,
        )
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal server error"},
        )

    return application


app = create_app()
