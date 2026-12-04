"""End-to-end application service for one task-scoped Weave execution."""

from __future__ import annotations

import hashlib
import logging
import secrets
from collections.abc import Mapping
from pathlib import Path
from time import monotonic_ns
from typing import Any, Protocol

import httpx
from pydantic import ValidationError

from app.agents.base import Agent
from app.agents.registry import (
    build_production_agent_registry,
    validate_document_allowed_root,
)
from app.classifiers.base import BaseClassifier
from app.classifiers.deepseek import DeepSeekClassifier
from app.llm.base import LLMProvider
from app.llm.deepseek import DeepSeekConfig, DeepSeekProvider
from app.main import route_task
from app.orchestration import (
    CANONICAL_AGENT_ORDER,
    Orchestrator,
    validate_canonical_route,
)
from app.routing import DEFAULT_ROUTER_VERSION
from app.routing.router_v04 import CapabilityJudge, route_v04
from app.schemas.agent import AgentStatus
from app.schemas.classification import ClassificationResult
from app.schemas.execution import ExecutionContext, ExecutionMode, OrchestrationStatus
from app.schemas.routing import AgentName, RouteDecision
from app.schemas.task import (
    ExecutionErrorCode,
    ExecutionStage,
    SafeExecutionMetadata,
    TaskExecutionError,
    TaskExecutionResult,
    TaskRequest,
)


logger = logging.getLogger(__name__)


def _router_failure_category(exc: Exception) -> str:
    """Classify a frozen-router invocation failure without retaining its body."""

    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        if status in (401, 403):
            return "router_provider_authentication"
        if status == 429:
            return "router_provider_rate_limit"
        if status >= 500:
            return "router_provider_unavailable"
        return "router_provider_error"
    if isinstance(exc, (httpx.TimeoutException, TimeoutError)):
        return "router_provider_timeout"
    if isinstance(exc, (httpx.TransportError, ConnectionError, OSError)):
        return "router_provider_unavailable"
    if isinstance(exc, (ValidationError, ValueError)):
        return "invalid_capability_judgment"
    return "router_provider_error"


_AGENT_STAGES = {
    AgentName.DOCUMENT: ExecutionStage.DOCUMENT,
    AgentName.RESEARCH: ExecutionStage.RESEARCH,
    AgentName.DRAFTING: ExecutionStage.DRAFTING,
}
_AGENT_FAILURE_CODES = {
    AgentName.DOCUMENT: ExecutionErrorCode.DOCUMENT_FAILED,
    AgentName.RESEARCH: ExecutionErrorCode.RESEARCH_FAILED,
    AgentName.DRAFTING: ExecutionErrorCode.DRAFTING_FAILED,
}
_DOCUMENT_FAILURES = {
    "all_inputs_failed": (
        ExecutionErrorCode.DOCUMENT_EXTRACTION_FAILED,
        "No readable document content could be extracted from the attached file(s).",
        False,
        "Attach a readable PDF, DOCX, TXT, MD, CSV or JSON file. Scanned or image-only files need OCR, which Weave does not provide.",
    ),
    "provider_authentication": (
        ExecutionErrorCode.DOCUMENT_PROVIDER_AUTHENTICATION,
        "The configured Document reasoning provider rejected its credentials.",
        False,
        "Check the server's DeepSeek configuration before retrying. The attachment and extracted evidence are preserved.",
    ),
    "provider_rate_limit": (
        ExecutionErrorCode.DOCUMENT_PROVIDER_RATE_LIMIT,
        "The Document reasoning provider rate limit was reached.",
        True,
        "Wait briefly, then retry the task. The attachment and extracted evidence are preserved.",
    ),
    "provider_timeout": (
        ExecutionErrorCode.DOCUMENT_PROVIDER_TIMEOUT,
        "The Document reasoning provider timed out.",
        True,
        "Retry the task. If it repeatedly times out, use a shorter comparison or smaller documents.",
    ),
    "provider_unavailable": (
        ExecutionErrorCode.DOCUMENT_PROVIDER_UNAVAILABLE,
        "The Document reasoning provider is temporarily unavailable.",
        True,
        "Retry later. The attachment and extracted evidence are preserved.",
    ),
    "provider_error": (
        ExecutionErrorCode.DOCUMENT_PROVIDER_UNAVAILABLE,
        "The Document reasoning provider call failed.",
        True,
        "Retry the task. If the failure repeats, check the server's provider configuration and connection.",
    ),
    "output_limit_exceeded": (
        ExecutionErrorCode.DOCUMENT_OUTPUT_LIMIT_EXCEEDED,
        "The Document analysis response exceeded its configured output limit.",
        True,
        "Split the comparison into smaller groups of documents or ask for fewer issues per task, then retry.",
    ),
    "invalid_model_response": (
        ExecutionErrorCode.DOCUMENT_INVALID_MODEL_RESPONSE,
        "The Document reasoning provider returned malformed or unverifiable structured output.",
        True,
        "Retry the task. If it repeats, reduce the comparison scope or split the documents.",
    ),
    "context_preparation_failed": (
        ExecutionErrorCode.DOCUMENT_CONTEXT_PREPARATION_FAILED,
        "The extracted documents could not be assembled into a safe analysis context.",
        False,
        "Reduce the number or size of attachments and retry.",
    ),
    "retrieval_failed": (
        ExecutionErrorCode.DOCUMENT_RETRIEVAL_FAILED,
        "The documents were extracted, but relevant sections could not be assembled for analysis.",
        True,
        "Retry the task. If it repeats, split the documents or ask for a narrower section.",
    ),
    "unexpected_exception": (
        ExecutionErrorCode.DOCUMENT_INTERNAL_ERROR,
        "An unexpected internal error stopped Document analysis.",
        True,
        "Retry the task. If it repeats, quote the diagnostic reference when contacting the researcher.",
    ),
}
_DRAFTING_FAILURES = {
    "context_preparation_failure": (
        ExecutionErrorCode.DRAFTING_CONTEXT_PREPARATION_FAILED,
        "Drafting could not assemble the validated upstream evidence into a safe context.",
        False,
        "Reduce the number or size of attachments, or narrow the requested draft, then retry.",
    ),
    "provider_authentication": (
        ExecutionErrorCode.DRAFTING_PROVIDER_AUTHENTICATION,
        "The configured Drafting provider rejected its credentials.",
        False,
        "Check the server's DeepSeek configuration before retrying.",
    ),
    "provider_rate_limit": (
        ExecutionErrorCode.DRAFTING_PROVIDER_RATE_LIMIT,
        "The Drafting provider rate limit was reached.",
        True,
        "Wait briefly, then retry. The validated Document and Research results are preserved.",
    ),
    "provider_timeout": (
        ExecutionErrorCode.DRAFTING_PROVIDER_TIMEOUT,
        "The Drafting provider timed out.",
        True,
        "Retry the task. If it repeats, use a shorter or narrower draft.",
    ),
    "provider_unavailable": (
        ExecutionErrorCode.DRAFTING_PROVIDER_UNAVAILABLE,
        "The Drafting provider is temporarily unavailable.",
        True,
        "Retry later. The validated upstream results are preserved.",
    ),
    "provider_error": (
        ExecutionErrorCode.DRAFTING_PROVIDER_UNAVAILABLE,
        "The Drafting provider call failed.",
        True,
        "Retry the task. If it repeats, check the server's provider configuration and connection.",
    ),
    "output_limit_exceeded": (
        ExecutionErrorCode.DRAFTING_OUTPUT_LIMIT_EXCEEDED,
        "Drafting could not finish because the model response exceeded its configured output limit.",
        True,
        "Retry. If it repeats, request a shorter deliverable or split the work into smaller sections.",
    ),
    "invalid_model_response": (
        ExecutionErrorCode.DRAFTING_INVALID_MODEL_RESPONSE,
        "Drafting returned structured output that could not be validated.",
        True,
        "Retry. If it repeats, narrow the requested deliverable or reduce the comparison scope.",
    ),
    "unexpected_exception": (
        ExecutionErrorCode.DRAFTING_INTERNAL_ERROR,
        "An unexpected internal error stopped Drafting.",
        True,
        "Retry the task. If it repeats, quote the diagnostic reference when contacting the researcher.",
    ),
}


_RESEARCH_INVALID_RESPONSE_FAILURES = {
    "completion_truncated": (
        ExecutionErrorCode.RESEARCH_OUTPUT_LIMIT_EXCEEDED,
        "Research synthesis was cut off at the output limit before a complete structured result was available.",
        True,
        "The task already received one larger-budget recovery attempt. Retry later or narrow the research question; the validated Document result is preserved.",
    ),
    "json_parse_failure": (
        ExecutionErrorCode.RESEARCH_JSON_PARSE_FAILED,
        "Research returned malformed JSON instead of a complete structured result.",
        True,
        "Retry the task. No malformed Research output was accepted or passed to Drafting.",
    ),
    "schema_validation_failure": (
        ExecutionErrorCode.RESEARCH_SCHEMA_VALIDATION_FAILED,
        "Research returned structured output that did not match the required schema.",
        True,
        "Retry the task. If it repeats, narrow the research question. The validated Document result is preserved.",
    ),
    "provenance_validation_failure": (
        ExecutionErrorCode.RESEARCH_EVIDENCE_VALIDATION_FAILED,
        "Research returned citations or evidence references that did not match the retrieved sources.",
        True,
        "Retry the task. Unsupported citations were rejected and were not passed to Drafting.",
    ),
}


def _research_invalid_response_failure(category: object) -> tuple:
    if isinstance(category, str):
        known = _RESEARCH_INVALID_RESPONSE_FAILURES.get(category)
        if known is not None:
            return known
    return (
        ExecutionErrorCode.RESEARCH_INVALID_MODEL_RESPONSE,
        "Research returned structured output that could not be validated.",
        True,
        "Retry. If it repeats, narrow the research question.",
    )


_RESEARCH_FAILURES = {
    "reasoning_provider_authentication": (
        ExecutionErrorCode.RESEARCH_PROVIDER_AUTHENTICATION,
        "The configured Research reasoning provider rejected its credentials.",
        False,
        "Check the server's DeepSeek configuration before retrying. The validated Document result is preserved.",
    ),
    "reasoning_provider_rate_limit": (
        ExecutionErrorCode.RESEARCH_PROVIDER_RATE_LIMIT,
        "The Research reasoning provider rate limit was reached.",
        True,
        "Wait briefly, then retry. The validated Document result is preserved.",
    ),
    "reasoning_provider_timeout": (
        ExecutionErrorCode.RESEARCH_PROVIDER_TIMEOUT,
        "The Research reasoning provider timed out before returning a complete response.",
        True,
        "Retry the task. If it repeats, narrow the research question. The validated Document result is preserved.",
    ),
    "reasoning_provider_unavailable": (
        ExecutionErrorCode.RESEARCH_PROVIDER_UNAVAILABLE,
        "The Research reasoning provider is unavailable.",
        True,
        "Retry later. The validated Document result is preserved.",
    ),
    "partial_evidence": (
        ExecutionErrorCode.RESEARCH_PARTIAL_EVIDENCE,
        "Research retained only a validated subset of its evidence; unsupported findings and citations were excluded.",
        True,
        "Review the validated partial findings and unresolved coverage; the requested external verification is incomplete.",
    ),
    "reasoning_invalid_evidence_catalog": (
        ExecutionErrorCode.RESEARCH_EVIDENCE_VALIDATION_FAILED,
        "Research evidence references could not be mapped to a unique retrieved source.",
        False,
        "The retrieved source catalog was ambiguous; no synthesis was attempted. Retry later or narrow the search.",
    ),
    "planner_provider_authentication": (
        ExecutionErrorCode.RESEARCH_PROVIDER_AUTHENTICATION,
        "The configured Research planner provider rejected its credentials.",
        False,
        "Check the server's DeepSeek configuration before retrying. The validated Document result is preserved.",
    ),
    "planner_provider_rate_limit": (
        ExecutionErrorCode.RESEARCH_PROVIDER_RATE_LIMIT,
        "The Research planner provider rate limit was reached.",
        True,
        "Wait briefly, then retry. The validated Document result is preserved.",
    ),
    "planner_provider_timeout": (
        ExecutionErrorCode.RESEARCH_PROVIDER_TIMEOUT,
        "The Research planner provider timed out before returning a complete response.",
        True,
        "Retry the task. If it repeats, narrow the research question. The validated Document result is preserved.",
    ),
    "planner_provider_unavailable": (
        ExecutionErrorCode.RESEARCH_PROVIDER_UNAVAILABLE,
        "The Research planner provider is unavailable.",
        True,
        "Retry later. The validated Document result is preserved.",
    ),
    "search_provider_unavailable": (
        ExecutionErrorCode.RESEARCH_PROVIDER_UNAVAILABLE,
        "The external search provider is unavailable.",
        True,
        "Retry later. The validated Document result is preserved.",
    ),
    "no_usable_web_evidence": (
        ExecutionErrorCode.RESEARCH_EVIDENCE_UNAVAILABLE,
        "External research could not retrieve usable public evidence.",
        True,
        "Retry later or check the search provider. The validated Document result is preserved.",
    ),
    "no_search_queries": (
        ExecutionErrorCode.RESEARCH_EVIDENCE_UNAVAILABLE,
        "Research was requested but no usable search queries were produced.",
        True,
        "Rephrase the research question or retry. The validated Document result is preserved.",
    ),
    "context_preparation_failed": (
        ExecutionErrorCode.RESEARCH_CONTEXT_PREPARATION_FAILED,
        "Research could not assemble retrieved evidence into a safe context.",
        False,
        "Narrow the research question or retry with fewer attachments.",
    ),
    "upstream_context_exceeds_budget": (
        ExecutionErrorCode.RESEARCH_CONTEXT_PREPARATION_FAILED,
        "Research upstream context exceeded its bounded budget.",
        False,
        "Narrow the research question or reduce the supplied context.",
    ),
    "planner_upstream_context_exceeds_budget": (
        ExecutionErrorCode.RESEARCH_CONTEXT_PREPARATION_FAILED,
        "Research planner context exceeded its bounded budget.",
        False,
        "Narrow the research question or reduce the supplied context.",
    ),
    "unexpected_exception": (
        ExecutionErrorCode.RESEARCH_INTERNAL_ERROR,
        "An unexpected internal error stopped Research.",
        True,
        "Retry the task. If it repeats, quote the diagnostic reference when contacting the researcher.",
    ),
}


def _start_timer() -> int | None:
    try:
        return monotonic_ns()
    except Exception:
        return None


def _elapsed_ms(started_at: int | None) -> float | None:
    if started_at is None:
        return None
    try:
        elapsed_ns = monotonic_ns() - started_at
        return elapsed_ns / 1_000_000 if elapsed_ns >= 0 else None
    except Exception:
        return None


class TaskRouter(Protocol):
    def __call__(
        self, task_text: str, labels: ClassificationResult
    ) -> RouteDecision: ...


class WeaveExecutionService:
    """Validate, classify, route, and orchestrate one isolated task request."""

    def __init__(
        self,
        *,
        classifier: BaseClassifier | None,
        agents: Mapping[AgentName, Agent],
        router_provider: LLMProvider | None = None,
        router_judge: CapabilityJudge | None = None,
        router: TaskRouter | None = None,
    ) -> None:
        supplied_routers = sum(
            item is not None for item in (router_provider, router_judge, router)
        )
        if supplied_routers > 1:
            raise ValueError("Supply only one router dependency")
        self._classifier = classifier
        self._agents = dict(agents)
        self._router_provider = router_provider
        self._router_judge = router_judge
        self._router = router

    @classmethod
    def from_env(cls, document_allowed_root: str | Path) -> "WeaveExecutionService":
        """Construct real DeepSeek/Brave dependencies without making a live call."""

        allowed_root = validate_document_allowed_root(document_allowed_root)
        try:
            config = DeepSeekConfig.from_env()
        except (ValueError, TypeError):
            classifier = None
            router_provider = None
            agents: dict[AgentName, Agent] = {}
        else:
            classifier_provider = DeepSeekProvider(config)
            classifier = DeepSeekClassifier(classifier_provider)
            router_provider = DeepSeekProvider(config)
            agents = build_production_agent_registry(allowed_root)
        return cls(
            classifier=classifier,
            agents=agents,
            router_provider=router_provider,
        )

    def execute_task(self, request: TaskRequest | Mapping[str, Any]) -> TaskExecutionResult:
        """Execute the complete pipeline and return only controlled result data."""

        started_at = _start_timer()
        result = self._execute_task(request)
        duration_ms = _elapsed_ms(started_at)
        if duration_ms is not None:
            try:
                result.safe_execution_metadata.workflow_duration_ms = duration_ms
            except Exception:
                pass
        return result

    def _execute_task(
        self, request: TaskRequest | Mapping[str, Any]
    ) -> TaskExecutionResult:
        """Execute without allowing optional telemetry to affect control flow."""

        try:
            validated = (
                request
                if isinstance(request, TaskRequest)
                else TaskRequest.model_validate(request)
            )
        except (ValidationError, TypeError, ValueError):
            return self._invalid_request_result(request)

        base = self._result_base(validated)
        if self._classifier is None:
            return TaskExecutionResult(
                **base,
                errors=[self._error(
                    ExecutionStage.CLASSIFICATION,
                    ExecutionErrorCode.CLASSIFIER_UNAVAILABLE,
                    "TRIBE classification is currently unavailable",
                    retryable=True,
                )],
            )

        try:
            classification = ClassificationResult.model_validate(
                self._classifier.predict(validated.task_text)
            )
        except Exception:
            return TaskExecutionResult(
                **base,
                errors=[self._error(
                    ExecutionStage.CLASSIFICATION,
                    ExecutionErrorCode.CLASSIFICATION_FAILED,
                    "TRIBE classification could not be completed safely",
                    retryable=True,
                )],
            )

        if (
            self._router_provider is None
            and self._router_judge is None
            and self._router is None
        ):
            return TaskExecutionResult(
                **base,
                classification=classification,
                errors=[self._error(
                    ExecutionStage.ROUTING,
                    ExecutionErrorCode.ROUTER_PROVIDER_UNAVAILABLE,
                    "Router v0.4 provider is currently unavailable",
                    retryable=True,
                )],
            )

        try:
            if self._router is not None:
                route_candidate = self._router(validated.task_text, classification)
            elif self._router_judge is not None:
                route_candidate = route_v04(
                    validated.task_text, classification, self._router_judge
                )
            else:
                route_candidate = route_task(
                    validated.task_text,
                    classification,
                    provider=self._router_provider,
                )
        except Exception as exc:
            diagnostic_id = "route-" + secrets.token_hex(6)
            logger.warning(
                "routing_failed diagnostic_id=%s category=%s",
                diagnostic_id,
                _router_failure_category(exc),
            )
            return TaskExecutionResult(
                **base,
                classification=classification,
                errors=[self._error(
                    ExecutionStage.ROUTING,
                    ExecutionErrorCode.ROUTING_FAILED,
                    "Router v0.4 could not produce a route safely",
                    retryable=True,
                    next_step=(
                        "Retry the task. If it repeats, quote the diagnostic "
                        "reference when contacting the researcher."
                    ),
                    diagnostic_id=diagnostic_id,
                )],
            )

        try:
            route = RouteDecision.model_validate(route_candidate)
            if route.router_version != DEFAULT_ROUTER_VERSION:
                raise ValueError("Unexpected router version")
            validate_canonical_route(route)
        except Exception:
            safe_route = (
                route_candidate
                if isinstance(route_candidate, RouteDecision)
                else None
            )
            failed_base = {
                **base,
                "safe_execution_metadata": self._metadata(
                    validated, safe_route, []
                ),
            }
            return TaskExecutionResult(
                **failed_base,
                classification=classification,
                route=safe_route,
                errors=[self._error(
                    ExecutionStage.ROUTING,
                    ExecutionErrorCode.INVALID_ROUTE,
                    "Router v0.4 returned an invalid capability route",
                )],
            )

        attachment_warnings = []
        if validated.provided_files and AgentName.DOCUMENT not in route.agents:
            attachment_warnings.append(
                "Documents were attached, but Router v0.4 did not select Document. "
                "Attached contents were not analysed or supplied to downstream agents; "
                "revise the task if it requires these documents. The route was not overridden."
            )
        if not route.agents and validated.execution_mode != ExecutionMode.OUTSIDE_SCOPE:
            failed_base = {
                **base,
                "safe_execution_metadata": self._metadata(validated, route, []),
            }
            return TaskExecutionResult(
                **failed_base,
                classification=classification,
                route=route,
                warnings=attachment_warnings,
                errors=[self._error(
                    ExecutionStage.ROUTING,
                    ExecutionErrorCode.INVALID_ROUTE,
                    "Router v0.4 selected no executable capability; the task was not completed",
                )],
            )

        context = ExecutionContext(
            task_id=validated.task_id,
            task_text=validated.task_text,
            classification=classification,
            route=route,
            execution_mode=validated.execution_mode,
            provided_inputs=dict(validated.provided_inputs),
            provided_files=list(validated.provided_files),
            metadata=dict(validated.metadata),
        )
        try:
            orchestration = Orchestrator(self._agents).execute(context)
        except Exception:
            diagnostic_id = "orch-" + secrets.token_hex(6)
            logger.exception(
                "orchestration_failed diagnostic_id=%s task=%s",
                diagnostic_id,
                validated.task_id,
            )
            failed_base = {
                **base,
                "safe_execution_metadata": self._metadata(validated, route, []),
            }
            return TaskExecutionResult(
                **failed_base,
                classification=classification,
                route=route,
                errors=[self._error(
                    ExecutionStage.ORCHESTRATION,
                    ExecutionErrorCode.UNEXPECTED_ORCHESTRATION_ERROR,
                    "Task orchestration failed unexpectedly",
                    retryable=True,
                    next_step="Retry the task. If it repeats, quote the diagnostic reference when contacting the researcher.",
                    diagnostic_id=diagnostic_id,
                )],
            )

        stage_errors = self._agent_errors(orchestration.agent_results)
        return TaskExecutionResult(
            task_id=validated.task_id,
            task_reference=self._task_reference(validated.task_text),
            classification=classification,
            route=route,
            router_version=DEFAULT_ROUTER_VERSION,
            execution_mode=validated.execution_mode,
            orchestration_status=orchestration.status,
            agent_results=orchestration.agent_results,
            final_output=orchestration.final_output,
            human_review_required=orchestration.human_review_required,
            warnings=[*orchestration.warnings, *attachment_warnings],
            warning_details=orchestration.warning_details,
            errors=stage_errors,
            safe_execution_metadata=self._metadata(
                validated,
                route,
                self._executed_agents(orchestration.agent_results),
            ),
        )

    def _result_base(self, request: TaskRequest) -> dict[str, Any]:
        return {
            "task_id": request.task_id,
            "task_reference": self._task_reference(request.task_text),
            "router_version": DEFAULT_ROUTER_VERSION,
            "execution_mode": request.execution_mode,
            "orchestration_status": OrchestrationStatus.ERROR,
            "safe_execution_metadata": self._metadata(request, None, []),
        }

    def _invalid_request_result(self, request: object) -> TaskExecutionResult:
        task_id = "invalid-task"
        task_text = ""
        if isinstance(request, Mapping):
            raw_id = request.get("task_id")
            raw_text = request.get("task_text")
            if isinstance(raw_id, str) and 0 < len(raw_id.strip()) <= 200:
                task_id = raw_id.strip()
            if isinstance(raw_text, str):
                task_text = raw_text
        metadata = SafeExecutionMetadata(
            task_sha256=hashlib.sha256(task_text.encode()).hexdigest(),
            supported_agents=self._supported_agents(),
            provided_input_count=0,
            provided_file_count=0,
        )
        return TaskExecutionResult(
            task_id=task_id,
            task_reference=self._task_reference(task_text),
            router_version=DEFAULT_ROUTER_VERSION,
            execution_mode=ExecutionMode.EXECUTABLE_NOW,
            orchestration_status=OrchestrationStatus.ERROR,
            errors=[self._error(
                ExecutionStage.VALIDATION,
                ExecutionErrorCode.INVALID_TASK_INPUT,
                "Task request validation failed",
            )],
            safe_execution_metadata=metadata,
        )

    def _metadata(
        self,
        request: TaskRequest,
        route: RouteDecision | None,
        executed: list[AgentName],
    ) -> SafeExecutionMetadata:
        return SafeExecutionMetadata(
            task_sha256=hashlib.sha256(request.task_text.encode()).hexdigest(),
            selected_agents=list(route.agents) if route else [],
            executed_agents=executed,
            supported_agents=self._supported_agents(),
            provided_input_count=len(request.provided_inputs),
            provided_file_count=len(request.provided_files),
        )

    @staticmethod
    def _task_reference(task_text: str) -> str:
        return "sha256:" + hashlib.sha256(task_text.encode()).hexdigest()

    def _supported_agents(self) -> list[AgentName]:
        return [
            identity for identity in CANONICAL_AGENT_ORDER if identity in self._agents
        ]

    @staticmethod
    def _error(
        stage: ExecutionStage,
        code: ExecutionErrorCode,
        message: str,
        *,
        retryable: bool = False,
        agent: AgentName | None = None,
        next_step: str | None = None,
        diagnostic_id: str | None = None,
    ) -> TaskExecutionError:
        return TaskExecutionError(
            stage=stage,
            code=code,
            message=message,
            retryable=retryable,
            agent=agent,
            next_step=next_step,
            diagnostic_id=diagnostic_id,
        )

    def _agent_errors(self, results: list) -> list[TaskExecutionError]:
        errors: list[TaskExecutionError] = []
        for result in results:
            if result.status == AgentStatus.SUCCESS:
                continue
            if result.metadata.get("blocked_by"):
                # A downstream agent blocked by an upstream failure is a
                # consequence, not an independent root cause.
                continue
            reason = result.metadata.get("reason")
            missing = reason == "agent_unavailable"
            diagnostic_id = result.metadata.get("diagnostic_id")
            if not isinstance(diagnostic_id, str):
                diagnostic_id = f"{result.agent.value}-" + secrets.token_hex(6)
            if missing:
                code = ExecutionErrorCode.MISSING_AGENT_IMPLEMENTATION
                message = f"No {result.agent.value} agent implementation is available"
                next_step = "Check the server's agent configuration."
                retryable = False
            elif result.agent == AgentName.DOCUMENT and reason in _DOCUMENT_FAILURES:
                code, message, retryable, next_step = _DOCUMENT_FAILURES[reason]
            elif result.agent == AgentName.DRAFTING and reason in _DRAFTING_FAILURES:
                code, message, retryable, next_step = _DRAFTING_FAILURES[reason]
            elif result.agent == AgentName.RESEARCH and reason in _RESEARCH_FAILURES:
                code, message, retryable, next_step = _RESEARCH_FAILURES[reason]
                if reason == "no_usable_web_evidence":
                    failure_counts = result.metadata.get("fetch_failure_counts")
                    if isinstance(failure_counts, dict) and any(
                        failure_counts.get(label, 0)
                        for label in ("http_forbidden", "http_unauthorized", "http_rate_limited")
                    ):
                        message = (
                            "Research found candidate sources, but the selected pages "
                            "refused access (HTTP 401/403/429) and no usable public evidence "
                            "could be retrieved."
                        )
                        next_step = (
                            "Retry later or check the configured search/fetch provider. "
                            "The validated Document result is preserved."
                        )
            elif result.agent == AgentName.RESEARCH and isinstance(reason, str) and reason.endswith("_provider_error"):
                code = ExecutionErrorCode.RESEARCH_PROVIDER_UNAVAILABLE
                message = "The Research provider call failed."
                retryable = True
                next_step = "Retry the task. The validated Document result is preserved."
            elif result.agent == AgentName.RESEARCH and isinstance(reason, str) and reason.endswith("_invalid_model_response"):
                code, message, retryable, next_step = _research_invalid_response_failure(
                    result.metadata.get("validation_category")
                )
            else:
                code = _AGENT_FAILURE_CODES[result.agent]
                message = f"{result.agent.value.title()} execution did not complete successfully"
                next_step = "Review the agent diagnostics and saved evidence before retrying."
                retryable = False
            logger.warning(
                "agent_execution_failed agent=%s code=%s reason=%s diagnostic_id=%s "
                "extracted_documents=%s",
                result.agent.value,
                code.value,
                reason,
                diagnostic_id,
                result.metadata.get("documents_processed"),
            )
            errors.append(
                self._error(
                    _AGENT_STAGES[result.agent],
                    code,
                    message,
                    retryable=retryable,
                    agent=result.agent,
                    next_step=next_step,
                    diagnostic_id=diagnostic_id,
                )
            )
        return errors

    @staticmethod
    def _executed_agents(results: list) -> list[AgentName]:
        executed: list[AgentName] = []
        for result in results:
            reason = result.metadata.get("reason")
            if reason == "agent_unavailable" or "blocked_by" in result.metadata:
                break
            executed.append(result.agent)
            if result.status != AgentStatus.SUCCESS:
                break
        return executed
