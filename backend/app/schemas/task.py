from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.agent import AgentResult
from app.schemas.classification import ClassificationResult
from app.schemas.document import ProvidedFile
from app.schemas.execution import (
    ExecutionMode,
    OrchestrationStatus,
    WarningAttribution,
)
from app.schemas.routing import AgentName, RouteDecision


class TaskRequest(BaseModel):
    """Canonical incoming task contract."""

    model_config = ConfigDict(extra="forbid")

    task_id: str = Field(min_length=1, max_length=200)
    task_text: str = Field(min_length=1, max_length=50_000)
    execution_mode: ExecutionMode = ExecutionMode.EXECUTABLE_NOW
    provided_inputs: dict[str, Any] = Field(default_factory=dict, max_length=100)
    provided_files: list[ProvidedFile] = Field(default_factory=list, max_length=20)
    upload_ids: list[str] = Field(default_factory=list, max_length=20)
    metadata: dict[str, Any] = Field(default_factory=dict, max_length=100)

    @field_validator("upload_ids")
    @classmethod
    def validate_upload_ids(cls, value: list[str]) -> list[str]:
        import re
        if len(set(value)) != len(value) or any(not re.fullmatch(r"[a-f0-9]{32}", item) for item in value):
            raise ValueError("upload_ids must be unique opaque document identifiers")
        return value

    @field_validator("task_id", "task_text")
    @classmethod
    def reject_blank_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("must contain non-whitespace text")
        return value


class ExecutionStage(StrEnum):
    VALIDATION = "validation"
    CLASSIFICATION = "classification"
    ROUTING = "routing"
    ORCHESTRATION = "orchestration"
    DOCUMENT = "document"
    RESEARCH = "research"
    DRAFTING = "drafting"


class ExecutionErrorCode(StrEnum):
    INVALID_TASK_INPUT = "invalid_task_input"
    CLASSIFIER_UNAVAILABLE = "classifier_unavailable"
    CLASSIFICATION_FAILED = "classification_failed"
    ROUTER_PROVIDER_UNAVAILABLE = "router_provider_unavailable"
    ROUTING_FAILED = "routing_failed"
    INVALID_ROUTE = "invalid_route"
    MISSING_AGENT_IMPLEMENTATION = "missing_agent_implementation"
    DOCUMENT_FAILED = "document_failed"
    DOCUMENT_EXTRACTION_FAILED = "document_extraction_failed"
    DOCUMENT_RETRIEVAL_FAILED = "document_retrieval_failed"
    DOCUMENT_CONTEXT_PREPARATION_FAILED = "document_context_preparation_failed"
    DOCUMENT_PROVIDER_AUTHENTICATION = "document_provider_authentication"
    DOCUMENT_PROVIDER_RATE_LIMIT = "document_provider_rate_limit"
    DOCUMENT_PROVIDER_TIMEOUT = "document_provider_timeout"
    DOCUMENT_PROVIDER_UNAVAILABLE = "document_provider_unavailable"
    DOCUMENT_OUTPUT_LIMIT_EXCEEDED = "document_output_limit_exceeded"
    DOCUMENT_INVALID_MODEL_RESPONSE = "document_invalid_model_response"
    DOCUMENT_INTERNAL_ERROR = "document_internal_error"
    RESEARCH_FAILED = "research_failed"
    RESEARCH_PROVIDER_UNAVAILABLE = "research_provider_unavailable"
    RESEARCH_PROVIDER_AUTHENTICATION = "research_provider_authentication"
    RESEARCH_PROVIDER_RATE_LIMIT = "research_provider_rate_limit"
    RESEARCH_PROVIDER_TIMEOUT = "research_provider_timeout"
    RESEARCH_EVIDENCE_UNAVAILABLE = "research_evidence_unavailable"
    RESEARCH_OUTPUT_LIMIT_EXCEEDED = "research_output_limit_exceeded"
    RESEARCH_JSON_PARSE_FAILED = "research_json_parse_failed"
    RESEARCH_SCHEMA_VALIDATION_FAILED = "research_schema_validation_failed"
    RESEARCH_EVIDENCE_VALIDATION_FAILED = "research_evidence_validation_failed"
    RESEARCH_PARTIAL_EVIDENCE = "research_partial_evidence"
    RESEARCH_INVALID_MODEL_RESPONSE = "research_invalid_model_response"
    RESEARCH_CONTEXT_PREPARATION_FAILED = "research_context_preparation_failed"
    RESEARCH_INTERNAL_ERROR = "research_internal_error"
    DRAFTING_FAILED = "drafting_failed"
    DRAFTING_CONTEXT_PREPARATION_FAILED = "drafting_context_preparation_failed"
    DRAFTING_PROVIDER_AUTHENTICATION = "drafting_provider_authentication"
    DRAFTING_PROVIDER_RATE_LIMIT = "drafting_provider_rate_limit"
    DRAFTING_PROVIDER_TIMEOUT = "drafting_provider_timeout"
    DRAFTING_PROVIDER_UNAVAILABLE = "drafting_provider_unavailable"
    DRAFTING_OUTPUT_LIMIT_EXCEEDED = "drafting_output_limit_exceeded"
    DRAFTING_INVALID_MODEL_RESPONSE = "drafting_invalid_model_response"
    DRAFTING_INTERNAL_ERROR = "drafting_internal_error"
    UNEXPECTED_ORCHESTRATION_ERROR = "unexpected_orchestration_error"


class TaskExecutionError(BaseModel):
    """Public-safe description of a failed execution stage."""

    stage: ExecutionStage
    code: ExecutionErrorCode
    message: str = Field(max_length=500)
    retryable: bool = False
    agent: AgentName | None = None
    next_step: str | None = Field(default=None, max_length=500)
    diagnostic_id: str | None = Field(default=None, max_length=40)


class SafeExecutionMetadata(BaseModel):
    """Non-sensitive facts suitable for logs and API responses."""

    task_sha256: str
    selected_agents: list[AgentName] = Field(default_factory=list)
    executed_agents: list[AgentName] = Field(default_factory=list)
    supported_agents: list[AgentName] = Field(default_factory=list)
    provided_input_count: int = Field(ge=0)
    provided_file_count: int = Field(ge=0)
    external_action_taken: bool = False
    state_scope: str = "request"
    workflow_duration_ms: float | None = Field(default=None, ge=0)


class TaskExecutionResult(BaseModel):
    """Combined application response for the complete Weave backend pipeline."""

    task_id: str
    task_reference: str
    classification: ClassificationResult | None = None
    route: RouteDecision | None = None
    router_version: str
    execution_mode: ExecutionMode
    orchestration_status: OrchestrationStatus
    agent_results: list[AgentResult] = Field(default_factory=list)
    final_output: str | None = None
    human_review_required: bool = False
    warnings: list[str] = Field(default_factory=list)
    warning_details: list[WarningAttribution] = Field(default_factory=list)
    errors: list[TaskExecutionError] = Field(default_factory=list)
    safe_execution_metadata: SafeExecutionMetadata
