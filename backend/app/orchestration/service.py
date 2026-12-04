"""Deterministic execution of router-selected Weave capability paths."""

from __future__ import annotations

import logging
import secrets
from collections.abc import Mapping
from time import monotonic_ns

from app.agents.base import Agent
from app.schemas.agent import AgentResult, AgentStatus
from app.schemas.execution import (
    ExecutionContext,
    ExecutionMode,
    OrchestrationResult,
    OrchestrationStatus,
    WarningAttribution,
    WarningOrigin,
)
from app.schemas.routing import AgentName, RouteDecision


logger = logging.getLogger(__name__)

CANONICAL_AGENT_ORDER = (
    AgentName.DOCUMENT,
    AgentName.RESEARCH,
    AgentName.DRAFTING,
)
_ORDER_INDEX = {agent: index for index, agent in enumerate(CANONICAL_AGENT_ORDER)}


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


def _record_warning(
    details: dict[str, WarningAttribution],
    message: str,
    reporter: WarningOrigin,
) -> None:
    if not message.strip():
        return
    existing = details.get(message)
    if existing is None:
        details[message] = WarningAttribution(
            message=message,
            origin=reporter,
            reported_by=[reporter],
        )
    elif reporter not in existing.reported_by:
        existing.reported_by.append(reporter)


def validate_canonical_route(route: RouteDecision) -> None:
    """Reject duplicates and any order other than Document -> Research -> Drafting."""

    agents = route.agents
    if len(agents) != len(set(agents)):
        raise ValueError("Route contains duplicate agents")
    if agents != sorted(agents, key=_ORDER_INDEX.__getitem__):
        raise ValueError("Route is not in canonical Document -> Research -> Drafting order")


class Orchestrator:
    """Run only router-selected agents and aggregate their task-scoped results."""

    def __init__(self, agents: Mapping[AgentName, Agent]) -> None:
        self._agents = dict(agents)
        for identity, agent in self._agents.items():
            if agent.name != identity:
                raise ValueError(
                    f"Agent registry key {identity.value!r} does not match "
                    f"agent identity {agent.name.value!r}"
                )

    def execute(self, context: ExecutionContext) -> OrchestrationResult:
        validate_canonical_route(context.route)
        warning_details: dict[str, WarningAttribution] = {}
        for warning in context.warnings:
            _record_warning(warning_details, warning, "orchestration")
        if context.execution_mode == ExecutionMode.OUTSIDE_SCOPE:
            warning = "Task is outside the supported execution scope; no agents were run"
            context.warnings.append(warning)
            _record_warning(warning_details, warning, "orchestration")
            return OrchestrationResult(
                task_id=context.task_id,
                route=context.route,
                execution_mode=context.execution_mode,
                agent_results=[],
                final_output=None,
                status=OrchestrationStatus.OUTSIDE_SCOPE,
                human_review_required=False,
                warnings=list(context.warnings),
                warning_details=list(warning_details.values()),
                errors=[],
            )

        if not context.route.agents:
            return OrchestrationResult(
                task_id=context.task_id,
                route=context.route,
                execution_mode=context.execution_mode,
                agent_results=[],
                final_output=None,
                status=OrchestrationStatus.ERROR,
                human_review_required=False,
                warnings=list(context.warnings),
                warning_details=list(warning_details.values()),
                errors=["No executable capability was selected"],
            )

        if context.execution_mode == ExecutionMode.INTEGRATION_REQUIRED:
            warning = (
                "Integration-dependent work may be blocked; available safe agents will run"
            )
            context.warnings.append(warning)
            _record_warning(warning_details, warning, "orchestration")
        elif context.execution_mode == ExecutionMode.HUMAN_REQUIRED:
            warning = (
                "Restricted final action requires a human; only safe capability work will run"
            )
            context.warnings.append(warning)
            _record_warning(warning_details, warning, "orchestration")

        results: list[AgentResult] = []
        errors: list[str] = []
        blocking_agent: AgentName | None = None

        for identity in context.route.agents:
            if blocking_agent is not None:
                result = AgentResult(
                    agent=identity,
                    status=AgentStatus.BLOCKED,
                    error=(
                        f"Blocked because required upstream agent "
                        f"{blocking_agent.value!r} did not complete successfully"
                    ),
                    metadata={"blocked_by": blocking_agent.value},
                )
                results.append(result)
                errors.append(result.error or "Upstream execution blocked")
                continue

            agent = self._agents.get(identity)
            if agent is None:
                result = AgentResult(
                    agent=identity,
                    status=AgentStatus.BLOCKED,
                    error=f"No {identity.value} agent implementation is available",
                    metadata={
                        "reason": "agent_unavailable",
                        "execution_mode": context.execution_mode.value,
                    },
                )
            else:
                result = self._execute_agent(agent, identity, context)

            results.append(result)
            context.warnings.extend(result.warnings)
            for warning in result.warnings:
                _record_warning(warning_details, warning, identity.value)
            if result.status == AgentStatus.SUCCESS:
                if result.output is not None:
                    context.agent_outputs[identity] = result.output
            elif (
                identity == AgentName.RESEARCH
                and result.status == AgentStatus.SKIPPED
                and result.metadata.get("reason") == "research_not_needed"
            ):
                # The planner may determine that supplied records are sufficient.
                # Keep the Research outcome SKIPPED, but do not block a selected
                # downstream Drafting agent that can work from Document evidence.
                context.metadata.setdefault("skipped_agents", []).append(identity.value)
                warning = (
                    "Research was skipped because the planner found no necessary "
                    "public-web research; current external verification was not performed."
                )
                context.warnings.append(warning)
                _record_warning(warning_details, warning, "orchestration")
            else:
                blocking_agent = identity
                if result.error:
                    errors.append(result.error)

        human_review_required = (
            context.execution_mode == ExecutionMode.HUMAN_REQUIRED
            or any(
                result.agent == AgentName.DRAFTING
                and result.status == AgentStatus.SUCCESS
                for result in results
            )
        )
        statuses = {result.status for result in results}
        optional_skips = {
            result.agent for result in results
            if result.status == AgentStatus.SKIPPED
            and result.agent == AgentName.RESEARCH
            and result.metadata.get("reason") == "research_not_needed"
        }
        if AgentStatus.ERROR in statuses:
            status = OrchestrationStatus.ERROR
        elif AgentStatus.BLOCKED in statuses or any(
            result.status == AgentStatus.SKIPPED
            and result.agent not in optional_skips
            for result in results
        ):
            status = OrchestrationStatus.BLOCKED
        elif not any(result.status == AgentStatus.SUCCESS for result in results):
            status = OrchestrationStatus.BLOCKED
        else:
            status = OrchestrationStatus.SUCCESS

        final_output = None
        if status == OrchestrationStatus.SUCCESS and results:
            final_output = results[-1].output

        return OrchestrationResult(
            task_id=context.task_id,
            route=context.route,
            execution_mode=context.execution_mode,
            agent_results=results,
            final_output=final_output,
            status=status,
            human_review_required=human_review_required,
            warnings=list(context.warnings),
            warning_details=list(warning_details.values()),
            errors=errors,
        )

    @staticmethod
    def _execute_agent(
        agent: Agent, identity: AgentName, context: ExecutionContext
    ) -> AgentResult:
        started_at = _start_timer()
        try:
            result = agent.execute(context)
        except Exception:
            diagnostic_id = f"{identity.value}-" + secrets.token_hex(6)
            logger.exception(
                "agent_execution_exception agent=%s diagnostic_id=%s",
                identity.value,
                diagnostic_id,
            )
            result = AgentResult(
                agent=identity,
                status=AgentStatus.ERROR,
                error=f"Unexpected {identity.value} agent failure",
                metadata={
                    "reason": "unexpected_exception",
                    "diagnostic_id": diagnostic_id,
                },
            )
        if result.agent != identity:
            result = AgentResult(
                agent=identity,
                status=AgentStatus.ERROR,
                error=(
                    f"Agent returned identity {result.agent.value!r}; "
                    f"expected {identity.value!r}"
                ),
                metadata={"reason": "identity_mismatch"},
            )
        duration_ms = _elapsed_ms(started_at)
        if duration_ms is not None:
            try:
                result.duration_ms = duration_ms
            except Exception:
                pass
        return result
