"""Local-development HTTP routes for task execution."""

from __future__ import annotations

import json
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict

from app.api.dependencies import get_execution_service, get_workflow_runtime, get_document_storage
from app.api.upload_routes import upload_http_error
from app.services.document_storage import COOKIE, UploadError
from app.schemas.task import TaskExecutionResult, TaskRequest
from app.services.execution import WeaveExecutionService
from app.services.workflow_runtime import (
    WorkflowOverloadedError,
    WorkflowRuntime,
    WorkflowRuntimeUnavailableError,
)


MAX_HTTP_INLINE_JSON_BYTES = 5 * 1024 * 1024


class HealthResponse(BaseModel):
    """Application-process liveness only; not a provider readiness signal."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["ok"] = "ok"


router = APIRouter()


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Check local application liveness",
)
async def health() -> HealthResponse:
    """Report only that the FastAPI process can serve a request."""

    return HealthResponse()


@router.post(
    "/api/tasks/execute",
    response_model=TaskExecutionResult,
    summary="Execute one local Weave task",
    responses={
        422: {"description": "The HTTP request failed boundary validation."},
        503: {"description": "Workflow admission capacity is unavailable."},
        500: {"description": "The HTTP layer failed unexpectedly."},
    },
)
async def execute_task(
    request: TaskRequest,
    service: Annotated[WeaveExecutionService, Depends(get_execution_service)],
    runtime: Annotated[WorkflowRuntime, Depends(get_workflow_runtime)],
    http_request: Request = None,
) -> TaskExecutionResult:
    """Run a validated request without authorizing filesystem references."""

    if request.provided_files:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                "provided_files are not accepted by the local HTTP API; "
                "use opaque upload_ids or bounded JSON provided_inputs"
            ),
        )
    if request.upload_ids:
        if http_request is None:
            raise HTTPException(422, detail="Upload association requires the local HTTP browser scope")
        try:
            files = await run_in_threadpool(get_document_storage().resolve,
                http_request.cookies.get(COOKIE, ""), request.upload_ids)
        except UploadError as exc: raise upload_http_error(exc) from None
        request = request.model_copy(update={"provided_files": files, "upload_ids": []})
    try:
        inline_size = len(
            json.dumps(
                {
                    "provided_inputs": request.provided_inputs,
                    "metadata": request.metadata,
                },
                ensure_ascii=False,
                allow_nan=False,
                separators=(",", ":"),
            ).encode("utf-8")
        )
    except (TypeError, ValueError, RecursionError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="provided_inputs and metadata must contain safe JSON values",
        ) from None
    if inline_size > MAX_HTTP_INLINE_JSON_BYTES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                "combined provided_inputs and metadata exceed the "
                f"{MAX_HTTP_INLINE_JSON_BYTES}-byte HTTP limit"
            ),
        )
    try:
        return await runtime.run(service.execute_task, request)
    except (WorkflowOverloadedError, WorkflowRuntimeUnavailableError):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "service_overloaded",
                "message": "Workflow execution capacity is temporarily unavailable",
            },
            headers={"Retry-After": "1"},
        ) from None
