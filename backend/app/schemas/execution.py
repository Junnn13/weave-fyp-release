"""Typed contracts for one task-scoped orchestration run."""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field, PrivateAttr

from app.schemas.agent import AgentResult
from app.schemas.classification import ClassificationResult
from app.schemas.document import ProvidedFile
from app.schemas.routing import AgentName, RouteDecision


class ExecutionMode(StrEnum):
    EXECUTABLE_NOW = "executable_now"
    INTEGRATION_REQUIRED = "integration_required"
    HUMAN_REQUIRED = "human_required"
    OUTSIDE_SCOPE = "outside_scope"


class OrchestrationStatus(StrEnum):
    SUCCESS = "success"
    BLOCKED = "blocked"
    ERROR = "error"
    OUTSIDE_SCOPE = "outside_scope"


WarningOrigin = Literal["orchestration", "document", "research", "drafting"]


class WarningAttribution(BaseModel):
    """Deterministic warning lineage without interpreting warning semantics."""

    message: str
    origin: WarningOrigin
    reported_by: list[WarningOrigin] = Field(default_factory=list)


class ExecutionContext(BaseModel):
    """Mutable state owned by exactly one task execution."""

    task_id: str = Field(min_length=1)
    task_text: str = Field(min_length=1)
    classification: ClassificationResult | None = None
    route: RouteDecision
    execution_mode: ExecutionMode
    provided_inputs: dict[str, Any] = Field(default_factory=dict)
    provided_files: list[ProvidedFile] = Field(default_factory=list)
    agent_outputs: dict[AgentName, str] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    _document_reasoning_cache: dict[str, str] = PrivateAttr(default_factory=dict)
    _research_cache: dict[str, Any] = PrivateAttr(default_factory=dict)
    _drafting_cache: dict[str, Any] = PrivateAttr(default_factory=dict)


class OrchestrationResult(BaseModel):
    task_id: str
    route: RouteDecision
    execution_mode: ExecutionMode
    agent_results: list[AgentResult]
    final_output: str | None = None
    status: OrchestrationStatus
    human_review_required: bool
    warnings: list[str] = Field(default_factory=list)
    warning_details: list[WarningAttribution] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
