"""Lazy dependencies for the local HTTP application."""

from __future__ import annotations

import os
from functools import lru_cache

from fastapi import Request

from app.services.execution import WeaveExecutionService
from app.services.workflow_runtime import WorkflowRuntime
from app.services.document_storage import DocumentStorage


@lru_cache(maxsize=1)
def get_document_storage() -> DocumentStorage:
    root = os.environ.get("WEAVE_DOCUMENT_ROOT")
    if not root:
        raise RuntimeError("Controlled document storage is not configured")
    return DocumentStorage(root)


@lru_cache(maxsize=1)
def get_execution_service() -> WeaveExecutionService:
    """Build configured providers on the first execution request, never at import."""

    document_root = os.environ.get("WEAVE_DOCUMENT_ROOT")
    if not document_root:
        raise RuntimeError("The local execution service is not configured")
    return WeaveExecutionService.from_env(document_root)


async def get_workflow_runtime(request: Request) -> WorkflowRuntime:
    """Return the application-owned bounded workflow runtime."""

    runtime = getattr(request.app.state, "workflow_runtime", None)
    if not isinstance(runtime, WorkflowRuntime):
        raise RuntimeError("The workflow runtime is not started")
    return runtime
