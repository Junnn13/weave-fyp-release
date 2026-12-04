from __future__ import annotations

from dataclasses import dataclass, field

import pytest

from app.agents.base import Agent
from app.orchestration import service as orchestration_service
from app.orchestration import Orchestrator
from app.schemas.agent import AgentResult, AgentStatus
from app.schemas.classification import (
    Beneficiary,
    ClassificationResult,
    ExecutionComplexity,
    InformationDependency,
    Recurrence,
    Trigger,
)
from app.schemas.execution import (
    ExecutionContext,
    ExecutionMode,
    OrchestrationStatus,
)
from app.schemas.routing import AgentName, RouteDecision


ALL_ROUTES = (
    (),
    (AgentName.RESEARCH,),
    (AgentName.DOCUMENT,),
    (AgentName.DRAFTING,),
    (AgentName.RESEARCH, AgentName.DRAFTING),
    (AgentName.DOCUMENT, AgentName.DRAFTING),
    (AgentName.DOCUMENT, AgentName.RESEARCH),
    (AgentName.DOCUMENT, AgentName.RESEARCH, AgentName.DRAFTING),
)


def classification() -> ClassificationResult:
    return ClassificationResult(
        trigger=Trigger.INTERNAL,
        recurrence=Recurrence.ONE_TIME,
        information_dependency=InformationDependency.HYBRID,
        beneficiary=Beneficiary.INTERNAL,
        execution_complexity=ExecutionComplexity.SEQUENTIAL,
    )


def context(
    route: tuple[AgentName, ...],
    mode: ExecutionMode = ExecutionMode.EXECUTABLE_NOW,
) -> ExecutionContext:
    return ExecutionContext(
        task_id="synthetic-task-1",
        task_text="Use synthetic inputs to produce the requested safe output.",
        classification=classification(),
        route=RouteDecision(agents=list(route), reasoning="synthetic route"),
        execution_mode=mode,
        provided_inputs={"record": {"value": 7}},
        metadata={"trace": "test-only"},
    )


@dataclass
class SyntheticAgent:
    name: AgentName
    invocation_log: list[AgentName]
    status: AgentStatus = AgentStatus.SUCCESS
    output: str | None = None
    error: str | None = None
    warnings: list[str] = field(default_factory=list)
    exception: Exception | None = None
    received_contexts: list[ExecutionContext] = field(default_factory=list)

    def execute(self, execution_context: ExecutionContext) -> AgentResult:
        self.invocation_log.append(self.name)
        self.received_contexts.append(execution_context.model_copy(deep=True))
        if self.exception is not None:
            raise self.exception
        return AgentResult(
            agent=self.name,
            status=self.status,
            output=self.output,
            error=self.error,
            warnings=list(self.warnings),
            metadata={"synthetic": True},
        )


def synthetic_registry(
    invocation_log: list[AgentName],
) -> dict[AgentName, SyntheticAgent]:
    return {
        identity: SyntheticAgent(
            identity,
            invocation_log,
            output=f"{identity.value} output",
        )
        for identity in (AgentName.DOCUMENT, AgentName.RESEARCH, AgentName.DRAFTING)
    }


@pytest.mark.parametrize("route", ALL_ROUTES)
def test_all_eight_routes_run_only_selected_agents_in_order(
    route: tuple[AgentName, ...],
) -> None:
    invocation_log: list[AgentName] = []
    agents = synthetic_registry(invocation_log)
    result = Orchestrator(agents).execute(context(route))

    assert invocation_log == list(route)
    assert [item.agent for item in result.agent_results] == list(route)
    assert result.status == (
        OrchestrationStatus.SUCCESS if route else OrchestrationStatus.ERROR
    )
    assert result.final_output == (f"{route[-1].value} output" if route else None)
    assert result.human_review_required is (AgentName.DRAFTING in route)

    accumulated: dict[AgentName, str] = {}
    for identity in route:
        received = agents[identity].received_contexts[0]
        assert received.agent_outputs == accumulated
        assert received.provided_inputs == {"record": {"value": 7}}
        accumulated = {**accumulated, identity: f"{identity.value} output"}


def test_reordered_route_is_rejected_before_invocation() -> None:
    invocation_log: list[AgentName] = []
    route = (AgentName.RESEARCH, AgentName.DOCUMENT)
    with pytest.raises(ValueError, match="canonical"):
        Orchestrator(synthetic_registry(invocation_log)).execute(context(route))
    assert invocation_log == []


def test_duplicate_route_is_rejected_before_invocation() -> None:
    invocation_log: list[AgentName] = []
    route = (AgentName.DOCUMENT, AgentName.DOCUMENT)
    with pytest.raises(ValueError, match="duplicate"):
        Orchestrator(synthetic_registry(invocation_log)).execute(context(route))
    assert invocation_log == []


@pytest.mark.parametrize("upstream", (AgentName.DOCUMENT, AgentName.RESEARCH))
def test_upstream_error_blocks_drafting_without_invoking_it(
    upstream: AgentName,
) -> None:
    invocation_log: list[AgentName] = []
    agents = synthetic_registry(invocation_log)
    agents[upstream].status = AgentStatus.ERROR
    agents[upstream].output = None
    agents[upstream].error = f"synthetic {upstream.value} failure"
    result = Orchestrator(agents).execute(
        context((upstream, AgentName.DRAFTING))
    )

    assert invocation_log == [upstream]
    assert [item.status for item in result.agent_results] == [
        AgentStatus.ERROR,
        AgentStatus.BLOCKED,
    ]
    assert result.status == OrchestrationStatus.ERROR
    assert result.final_output is None
    assert result.human_review_required is False
    assert agents[AgentName.DRAFTING].received_contexts == []


def test_integration_required_runs_available_work_then_blocks_missing_path() -> None:
    invocation_log: list[AgentName] = []
    document = SyntheticAgent(
        AgentName.DOCUMENT, invocation_log, output="internal facts"
    )
    result = Orchestrator({AgentName.DOCUMENT: document}).execute(
        context(
            (AgentName.DOCUMENT, AgentName.RESEARCH, AgentName.DRAFTING),
            ExecutionMode.INTEGRATION_REQUIRED,
        )
    )

    assert invocation_log == [AgentName.DOCUMENT]
    assert [item.status for item in result.agent_results] == [
        AgentStatus.SUCCESS,
        AgentStatus.BLOCKED,
        AgentStatus.BLOCKED,
    ]
    assert result.status == OrchestrationStatus.BLOCKED
    assert result.final_output is None
    assert any("Integration-dependent" in warning for warning in result.warnings)


def test_human_required_preserves_safe_draft_for_review() -> None:
    invocation_log: list[AgentName] = []
    agents = synthetic_registry(invocation_log)
    result = Orchestrator(agents).execute(
        context((AgentName.DOCUMENT, AgentName.DRAFTING), ExecutionMode.HUMAN_REQUIRED)
    )

    assert invocation_log == [AgentName.DOCUMENT, AgentName.DRAFTING]
    assert result.status == OrchestrationStatus.SUCCESS
    assert result.final_output == "drafting output"
    assert result.human_review_required is True
    assert any("requires a human" in warning for warning in result.warnings)


def test_human_required_without_drafting_still_flags_human_action() -> None:
    invocation_log: list[AgentName] = []
    agents = synthetic_registry(invocation_log)
    result = Orchestrator(agents).execute(
        context((AgentName.RESEARCH,), ExecutionMode.HUMAN_REQUIRED)
    )

    assert invocation_log == [AgentName.RESEARCH]
    assert result.final_output == "research output"
    assert result.status == OrchestrationStatus.SUCCESS
    assert result.human_review_required is True


def test_full_chain_warning_lineage_preserves_origin_and_repeaters() -> None:
    warning = "External research has not yet occurred."
    invocation_log: list[AgentName] = []
    agents = synthetic_registry(invocation_log)
    agents[AgentName.DOCUMENT].warnings = [warning]
    agents[AgentName.DRAFTING].warnings = [warning, "Final wording needs review."]

    result = Orchestrator(agents).execute(
        context((AgentName.DOCUMENT, AgentName.RESEARCH, AgentName.DRAFTING))
    )

    assert result.warnings.count(warning) == 2
    by_message = {item.message: item for item in result.warning_details}
    assert by_message[warning].origin == "document"
    assert by_message[warning].reported_by == ["document", "drafting"]
    assert by_message["Final wording needs review."].origin == "drafting"
    assert by_message["Final wording needs review."].reported_by == ["drafting"]


def test_blank_warnings_remain_flat_but_do_not_create_lineage_records() -> None:
    invocation_log: list[AgentName] = []
    agents = synthetic_registry(invocation_log)
    agents[AgentName.DOCUMENT].warnings = ["", "   ", "Needs review."]

    result = Orchestrator(agents).execute(context((AgentName.DOCUMENT,)))

    assert result.warnings == ["", "   ", "Needs review."]
    assert [item.message for item in result.warning_details] == ["Needs review."]


def test_optional_agent_timing_failure_does_not_change_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unavailable_clock() -> int:
        raise RuntimeError("synthetic clock failure")

    monkeypatch.setattr(orchestration_service, "monotonic_ns", unavailable_clock)
    result = Orchestrator(synthetic_registry([])).execute(
        context((AgentName.DOCUMENT,))
    )

    assert result.status == OrchestrationStatus.SUCCESS
    assert result.agent_results[0].duration_ms is None


def test_backward_agent_clock_does_not_fabricate_zero_duration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    readings = iter((200, 100))
    monkeypatch.setattr(orchestration_service, "monotonic_ns", lambda: next(readings))

    result = Orchestrator(synthetic_registry([])).execute(
        context((AgentName.DOCUMENT,))
    )

    assert result.status == OrchestrationStatus.SUCCESS
    assert result.agent_results[0].duration_ms is None


def test_outside_scope_does_not_invent_or_invoke_agents() -> None:
    invocation_log: list[AgentName] = []
    result = Orchestrator(synthetic_registry(invocation_log)).execute(
        context((AgentName.DOCUMENT,), ExecutionMode.OUTSIDE_SCOPE)
    )

    assert invocation_log == []
    assert result.agent_results == []
    assert result.final_output is None
    assert result.status == OrchestrationStatus.OUTSIDE_SCOPE
    assert result.human_review_required is False


def test_empty_route_is_only_non_error_when_explicitly_outside_scope() -> None:
    executor = Orchestrator(synthetic_registry([]))
    executable = executor.execute(context(()))
    outside_scope = executor.execute(context((), ExecutionMode.OUTSIDE_SCOPE))

    assert executable.status == OrchestrationStatus.ERROR
    assert executable.agent_results == [] and executable.final_output is None
    assert executable.errors == ["No executable capability was selected"]
    assert outside_scope.status == OrchestrationStatus.OUTSIDE_SCOPE
    assert outside_scope.errors == []


def test_unexpected_agent_exception_is_captured_and_blocks_downstream() -> None:
    invocation_log: list[AgentName] = []
    agents = synthetic_registry(invocation_log)
    agents[AgentName.RESEARCH].exception = RuntimeError("synthetic crash")
    result = Orchestrator(agents).execute(
        context((AgentName.RESEARCH, AgentName.DRAFTING))
    )

    assert invocation_log == [AgentName.RESEARCH]
    assert [item.status for item in result.agent_results] == [
        AgentStatus.ERROR,
        AgentStatus.BLOCKED,
    ]
    assert result.errors[0] == "Unexpected research agent failure"
    assert "synthetic crash" not in result.model_dump_json()
    assert result.final_output is None
    assert result.agent_results[0].duration_ms is not None
    assert result.agent_results[1].duration_ms is None


def test_wrong_returned_agent_identity_is_controlled_and_blocks_downstream() -> None:
    @dataclass
    class WrongResultIdentityAgent:
        name: AgentName = AgentName.DOCUMENT

        def execute(self, execution_context: ExecutionContext) -> AgentResult:
            return AgentResult(
                agent=AgentName.RESEARCH,
                status=AgentStatus.SUCCESS,
                output="must not enter execution context",
            )

    invocation_log: list[AgentName] = []
    drafting = SyntheticAgent(
        AgentName.DRAFTING, invocation_log, output="must not run"
    )
    result = Orchestrator(
        {
            AgentName.DOCUMENT: WrongResultIdentityAgent(),
            AgentName.DRAFTING: drafting,
        }
    ).execute(context((AgentName.DOCUMENT, AgentName.DRAFTING)))

    assert [item.status for item in result.agent_results] == [
        AgentStatus.ERROR,
        AgentStatus.BLOCKED,
    ]
    assert result.agent_results[0].metadata["reason"] == "identity_mismatch"
    assert result.agent_results[0].output is None
    assert result.final_output is None
    assert drafting.received_contexts == []


def test_blocked_upstream_blocks_every_downstream_capability() -> None:
    invocation_log: list[AgentName] = []
    agents = synthetic_registry(invocation_log)
    agents[AgentName.DOCUMENT].status = AgentStatus.BLOCKED
    agents[AgentName.DOCUMENT].output = None
    agents[AgentName.DOCUMENT].error = "synthetic connector unavailable"
    result = Orchestrator(agents).execute(
        context((AgentName.DOCUMENT, AgentName.RESEARCH, AgentName.DRAFTING))
    )

    assert invocation_log == [AgentName.DOCUMENT]
    assert [item.status for item in result.agent_results] == [
        AgentStatus.BLOCKED,
        AgentStatus.BLOCKED,
        AgentStatus.BLOCKED,
    ]
    assert result.status == OrchestrationStatus.BLOCKED
    assert result.final_output is None


def test_execution_context_has_no_shared_mutable_state() -> None:
    first = context(())
    second = context(())
    first.warnings.append("first only")
    first.agent_outputs[AgentName.DOCUMENT] = "first output"
    assert second.warnings == []
    assert second.agent_outputs == {}


def test_synthetic_agent_satisfies_common_contract() -> None:
    agent = SyntheticAgent(AgentName.DOCUMENT, [])
    assert isinstance(agent, Agent)
