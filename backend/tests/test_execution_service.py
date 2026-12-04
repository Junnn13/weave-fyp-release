from __future__ import annotations

import itertools
import socket
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from app.agents.document import DocumentAgent
from app.agents.registry import build_production_agent_registry
from app.llm.deepseek import DeepSeekConfig, DeepSeekProvider
from app.routing.router_v04_experimental import CapabilityJudgeResult
from app.schemas.agent import AgentResult, AgentStatus
from app.schemas.classification import (
    Beneficiary,
    ClassificationResult,
    ExecutionComplexity,
    InformationDependency,
    Recurrence,
    Trigger,
)
from app.schemas.execution import ExecutionContext, ExecutionMode, OrchestrationStatus
from app.schemas.document import DocumentOutput
from app.schemas.drafting import DraftingMetadata, DraftingOutput
from app.schemas.research import ResearchMetadata, ResearchOutput, ResearchPlan
from app.schemas.routing import AgentName, RouteDecision
from app.schemas.task import ExecutionErrorCode, TaskExecutionResult, TaskRequest
from app.services import execution as execution_service
from app.services.execution import WeaveExecutionService


ALL_ROUTES = tuple(
    tuple(
        identity
        for identity, selected in zip(
            (AgentName.DOCUMENT, AgentName.RESEARCH, AgentName.DRAFTING), choices
        )
        if selected
    )
    for choices in itertools.product((False, True), repeat=3)
)


def labels() -> ClassificationResult:
    return ClassificationResult(
        trigger=Trigger.INTERNAL,
        recurrence=Recurrence.ONE_TIME,
        information_dependency=InformationDependency.HYBRID,
        beneficiary=Beneficiary.CLIENT_FACING,
        execution_complexity=ExecutionComplexity.SEQUENTIAL,
    )


class FixedClassifier:
    def __init__(self, result: ClassificationResult | None = None) -> None:
        self.result = result or labels()
        self.calls: list[str] = []
        self.failure: Exception | None = None

    def predict(self, task_text: str) -> ClassificationResult:
        self.calls.append(task_text)
        if self.failure:
            raise self.failure
        return self.result


class FixedJudge:
    def __init__(self, route: tuple[AgentName, ...]) -> None:
        selected = set(route)
        self.route = route
        self.calls: list[tuple[str, dict[str, str]]] = []
        self.failure: Exception | None = None

    def judge(self, task_text: str, saved_tribe: dict[str, str]):
        self.calls.append((task_text, saved_tribe))
        if self.failure:
            raise self.failure
        return CapabilityJudgeResult(
            needs_document=AgentName.DOCUMENT in self.route,
            needs_research=AgentName.RESEARCH in self.route,
            needs_drafting=AgentName.DRAFTING in self.route,
            unsupported_side_effect_requested=False,
            document_reason="synthetic document need",
            research_reason="synthetic research need",
            drafting_reason="synthetic drafting need",
        )


@dataclass
class RecordingAgent:
    name: AgentName
    calls: list[AgentName]
    status: AgentStatus = AgentStatus.SUCCESS
    received: list[ExecutionContext] = field(default_factory=list)
    error: str | None = None

    def execute(self, context: ExecutionContext) -> AgentResult:
        self.calls.append(self.name)
        self.received.append(context.model_copy(deep=True))
        return AgentResult(
            agent=self.name,
            status=self.status,
            output=(f'{self.name.value}-output' if self.status == AgentStatus.SUCCESS else None),
            error=self.error,
            metadata={"external_action_taken": False},
        )


def registry(calls: list[AgentName]) -> dict[AgentName, RecordingAgent]:
    return {identity: RecordingAgent(identity, calls) for identity in AgentName}


def request(**changes) -> TaskRequest:
    data = {
        "task_id": "client-onboarding-17",
        "task_text": "Review supplied onboarding data and prepare a client summary.",
        "provided_inputs": {"client": {"sector": "manufacturing"}},
        "metadata": {"source": "synthetic-test"},
    }
    data.update(changes)
    return TaskRequest.model_validate(data)


def service_for(
    route: tuple[AgentName, ...],
    *,
    classifier: FixedClassifier | None = None,
    agents=None,
) -> tuple[WeaveExecutionService, FixedClassifier, FixedJudge]:
    classifier = classifier or FixedClassifier()
    judge = FixedJudge(route)
    return (
        WeaveExecutionService(
            classifier=classifier,
            agents=agents if agents is not None else registry([]),
            router_judge=judge,
        ),
        classifier,
        judge,
    )


@pytest.mark.parametrize("route", ALL_ROUTES)
def test_all_eight_routes_execute_only_selected_agents_in_canonical_order(route) -> None:
    calls: list[AgentName] = []
    agents = registry(calls)
    execution, classifier, judge = service_for(route, agents=agents)

    result = execution.execute_task(request())

    assert calls == list(route)
    assert [item.agent for item in result.agent_results] == list(route)
    assert result.safe_execution_metadata.selected_agents == list(route)
    assert result.safe_execution_metadata.executed_agents == list(route)
    assert result.final_output == (f"{route[-1].value}-output" if route else None)
    assert result.orchestration_status == (
        OrchestrationStatus.SUCCESS if route else OrchestrationStatus.ERROR
    )
    if not route:
        assert result.errors[0].code == ExecutionErrorCode.INVALID_ROUTE
    assert result.human_review_required is (AgentName.DRAFTING in route)
    assert result.classification == labels()
    assert result.task_id == "client-onboarding-17"
    assert result.route and result.route.router_version == "router-v0.4"
    assert classifier.calls == [request().task_text]
    assert len(judge.calls) == 1
    assert result.safe_execution_metadata.workflow_duration_ms is not None
    for agent_result in result.agent_results:
        assert agent_result.duration_ms is not None
    assert TaskExecutionResult.model_validate_json(result.model_dump_json()) == result


def test_execution_context_propagates_request_and_successful_upstream_outputs() -> None:
    calls: list[AgentName] = []
    agents = registry(calls)
    execution, _, _ = service_for(tuple(AgentName), agents=agents)

    execution.execute_task(request(execution_mode=ExecutionMode.HUMAN_REQUIRED))

    document_context = agents[AgentName.DOCUMENT].received[0]
    research_context = agents[AgentName.RESEARCH].received[0]
    drafting_context = agents[AgentName.DRAFTING].received[0]
    assert document_context.task_id == "client-onboarding-17"
    assert document_context.classification == labels()
    assert document_context.provided_inputs["client"]["sector"] == "manufacturing"
    assert document_context.metadata == {"source": "synthetic-test"}
    assert document_context.agent_outputs == {}
    assert research_context.agent_outputs == {AgentName.DOCUMENT: "document-output"}
    assert drafting_context.agent_outputs == {
        AgentName.DOCUMENT: "document-output",
        AgentName.RESEARCH: "research-output",
    }


def test_successful_drafting_is_always_review_only() -> None:
    execution, _, _ = service_for((AgentName.DRAFTING,))
    result = execution.execute_task(request())
    assert result.human_review_required is True
    assert result.safe_execution_metadata.external_action_taken is False
    assert result.agent_results[0].metadata["external_action_taken"] is False


def test_optional_workflow_timing_failure_does_not_change_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unavailable_clock() -> int:
        raise RuntimeError("synthetic clock failure")

    monkeypatch.setattr(execution_service, "monotonic_ns", unavailable_clock)
    execution, _, _ = service_for((AgentName.DOCUMENT,))

    result = execution.execute_task(request())

    assert result.orchestration_status == OrchestrationStatus.SUCCESS
    assert result.safe_execution_metadata.workflow_duration_ms is None


def test_backward_workflow_clock_does_not_fabricate_zero_duration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    readings = iter((200, 100))
    monkeypatch.setattr(execution_service, "monotonic_ns", lambda: next(readings))
    execution, _, _ = service_for(())

    result = execution.execute_task(request())

    assert result.orchestration_status == OrchestrationStatus.ERROR
    assert result.safe_execution_metadata.workflow_duration_ms is None


@pytest.mark.parametrize(
    "mode",
    (
        ExecutionMode.EXECUTABLE_NOW,
        ExecutionMode.INTEGRATION_REQUIRED,
        ExecutionMode.HUMAN_REQUIRED,
    ),
)
def test_empty_route_preserves_decision_but_never_claims_task_completion(mode) -> None:
    calls: list[AgentName] = []
    execution, _, _ = service_for((), agents=registry(calls))
    result = execution.execute_task(request(
        task_text="Check the supplied invoice and tell me what remains outstanding.",
        provided_inputs={"invoice": {"total": 5184, "payment": 3000, "credit": 250}},
        execution_mode=mode,
    ))

    assert calls == []
    assert result.orchestration_status == OrchestrationStatus.ERROR
    assert result.route is not None and result.route.agents == []
    assert result.route.reasoning
    assert result.agent_results == [] and result.final_output is None
    assert result.safe_execution_metadata.selected_agents == []
    assert result.errors[0].code == ExecutionErrorCode.INVALID_ROUTE


def test_empty_route_remains_valid_for_explicit_outside_scope() -> None:
    execution, _, _ = service_for(())
    result = execution.execute_task(request(execution_mode=ExecutionMode.OUTSIDE_SCOPE))

    assert result.orchestration_status == OrchestrationStatus.OUTSIDE_SCOPE
    assert result.route is not None and result.route.agents == []
    assert result.agent_results == [] and result.final_output is None
    assert result.errors == []


def test_integration_required_mode_is_preserved_for_safe_capabilities() -> None:
    execution, _, _ = service_for((AgentName.RESEARCH,))
    result = execution.execute_task(
        request(execution_mode=ExecutionMode.INTEGRATION_REQUIRED)
    )
    assert result.execution_mode == ExecutionMode.INTEGRATION_REQUIRED
    assert result.agent_results[0].status == AgentStatus.SUCCESS
    assert any("Integration-dependent" in warning for warning in result.warnings)


def test_outside_scope_still_classifies_and_routes_but_invokes_no_agent() -> None:
    calls: list[AgentName] = []
    execution, _, _ = service_for(tuple(AgentName), agents=registry(calls))
    result = execution.execute_task(request(execution_mode=ExecutionMode.OUTSIDE_SCOPE))
    assert calls == []
    assert result.route and result.route.agents == [
        AgentName.DOCUMENT,
        AgentName.RESEARCH,
        AgentName.DRAFTING,
    ]
    assert result.agent_results == []
    assert result.orchestration_status == OrchestrationStatus.OUTSIDE_SCOPE
    assert result.final_output is None


def test_classification_failure_stops_router_and_agents_without_leaking_error() -> None:
    calls: list[AgentName] = []
    classifier = FixedClassifier()
    classifier.failure = RuntimeError("secret provider credential abc")
    judge = FixedJudge((AgentName.DOCUMENT,))
    execution = WeaveExecutionService(
        classifier=classifier, agents=registry(calls), router_judge=judge
    )
    result = execution.execute_task(request())
    assert judge.calls == [] and calls == []
    assert result.errors[0].code == ExecutionErrorCode.CLASSIFICATION_FAILED
    assert "secret" not in result.model_dump_json()


def test_router_failure_stops_agents_without_leaking_error() -> None:
    calls: list[AgentName] = []
    judge = FixedJudge((AgentName.RESEARCH,))
    judge.failure = RuntimeError("token=private")
    execution = WeaveExecutionService(
        classifier=FixedClassifier(), agents=registry(calls), router_judge=judge
    )
    result = execution.execute_task(request())
    assert calls == []
    assert result.classification == labels()
    assert result.errors[0].code == ExecutionErrorCode.ROUTING_FAILED
    assert "private" not in result.model_dump_json()


@pytest.mark.parametrize(
    ("classifier", "judge", "expected"),
    (
        (None, None, ExecutionErrorCode.CLASSIFIER_UNAVAILABLE),
        (FixedClassifier(), None, ExecutionErrorCode.ROUTER_PROVIDER_UNAVAILABLE),
    ),
)
def test_unavailable_upstream_provider_returns_controlled_result(classifier, judge, expected) -> None:
    execution = WeaveExecutionService(
        classifier=classifier, agents={}, router_judge=judge
    )
    result = execution.execute_task(request())
    assert result.errors[0].code == expected
    assert result.agent_results == []
    assert result.final_output is None


def test_document_failure_blocks_research_and_drafting() -> None:
    calls: list[AgentName] = []
    agents = registry(calls)
    agents[AgentName.DOCUMENT].status = AgentStatus.ERROR
    agents[AgentName.DOCUMENT].error = "synthetic extraction failure"
    execution, _, _ = service_for(tuple(AgentName), agents=agents)
    result = execution.execute_task(request())
    assert calls == [AgentName.DOCUMENT]
    assert [item.status for item in result.agent_results] == [
        AgentStatus.ERROR, AgentStatus.BLOCKED, AgentStatus.BLOCKED
    ]
    assert result.final_output is None
    assert result.safe_execution_metadata.executed_agents == [AgentName.DOCUMENT]
    assert result.agent_results[0].duration_ms is not None
    assert result.agent_results[1].duration_ms is None
    assert result.agent_results[2].duration_ms is None


def test_research_failure_blocks_downstream_drafting() -> None:
    calls: list[AgentName] = []
    agents = registry(calls)
    agents[AgentName.RESEARCH].status = AgentStatus.ERROR
    agents[AgentName.RESEARCH].error = "synthetic evidence failure"
    execution, _, _ = service_for(tuple(AgentName), agents=agents)
    result = execution.execute_task(request())
    assert calls == [AgentName.DOCUMENT, AgentName.RESEARCH]
    assert result.agent_results[-1].status == AgentStatus.BLOCKED
    assert result.final_output is None


def test_drafting_failure_does_not_fabricate_final_output() -> None:
    calls: list[AgentName] = []
    agents = registry(calls)
    agents[AgentName.DRAFTING].status = AgentStatus.ERROR
    agents[AgentName.DRAFTING].error = "synthetic drafting failure"
    execution, _, _ = service_for((AgentName.DRAFTING,), agents=agents)
    result = execution.execute_task(request())
    assert calls == [AgentName.DRAFTING]
    assert result.final_output is None
    assert result.human_review_required is False
    assert result.errors[0].code == ExecutionErrorCode.DRAFTING_FAILED


def test_missing_agent_implementation_blocks_safely() -> None:
    execution, _, _ = service_for((AgentName.DOCUMENT,), agents={})
    result = execution.execute_task(request())
    assert result.errors[0].code == ExecutionErrorCode.MISSING_AGENT_IMPLEMENTATION
    assert result.safe_execution_metadata.executed_agents == []


def test_real_document_agent_with_missing_input_blocks_without_provider(tmp_path: Path) -> None:
    document = DocumentAgent(tmp_path, provider=None)
    execution, _, _ = service_for(
        (AgentName.DOCUMENT,), agents={AgentName.DOCUMENT: document}
    )
    result = execution.execute_task(request(provided_inputs={}))
    assert result.agent_results[0].status == AgentStatus.BLOCKED
    assert result.agent_results[0].metadata["reason"] == "no_document_input"
    assert result.final_output is None


def test_invalid_route_is_rejected_before_agent_invocation() -> None:
    calls: list[AgentName] = []
    execution = WeaveExecutionService(
        classifier=FixedClassifier(),
        agents=registry(calls),
        router=lambda _task, _labels: RouteDecision(
            agents=[AgentName.RESEARCH, AgentName.DOCUMENT],
            reasoning="synthetic invalid order",
            router_version="router-v0.4",
        ),
    )
    result = execution.execute_task(request())
    assert calls == []
    assert result.errors[0].code == ExecutionErrorCode.INVALID_ROUTE


def test_unexpected_orchestrator_construction_error_is_controlled() -> None:
    wrong_identity = RecordingAgent(AgentName.RESEARCH, [])
    execution, _, _ = service_for(
        (AgentName.DOCUMENT,), agents={AgentName.DOCUMENT: wrong_identity}
    )
    result = execution.execute_task(request())
    assert result.errors[0].code == ExecutionErrorCode.UNEXPECTED_ORCHESTRATION_ERROR
    assert result.safe_execution_metadata.selected_agents == [AgentName.DOCUMENT]
    assert result.final_output is None


def test_invalid_task_input_stops_pipeline() -> None:
    execution, classifier, judge = service_for(())
    result = execution.execute_task({"task_id": "bad", "task_text": "   "})
    assert result.errors[0].code == ExecutionErrorCode.INVALID_TASK_INPUT
    assert classifier.calls == [] and judge.calls == []


def test_separate_tasks_do_not_share_context_state() -> None:
    calls: list[AgentName] = []
    agents = registry(calls)
    execution, _, _ = service_for((AgentName.DOCUMENT,), agents=agents)
    first = execution.execute_task(request(task_id="task-one"))
    second = execution.execute_task(request(task_id="task-two", provided_inputs={"x": 2}))
    first_context, second_context = agents[AgentName.DOCUMENT].received
    assert first.task_id != second.task_id
    assert first_context is not second_context
    assert first_context.provided_inputs != second_context.provided_inputs
    assert first_context.agent_outputs == second_context.agent_outputs == {}


def test_mocked_pipeline_does_not_open_network_socket(monkeypatch) -> None:
    def forbid_network(*_args, **_kwargs):
        raise AssertionError("external network access attempted")

    monkeypatch.setattr(socket, "create_connection", forbid_network)
    execution, _, _ = service_for((AgentName.RESEARCH, AgentName.DRAFTING))
    result = execution.execute_task(request())
    assert result.orchestration_status == OrchestrationStatus.SUCCESS


def test_production_registry_uses_only_three_live_constructors(monkeypatch, tmp_path: Path) -> None:
    constructed: list[tuple[AgentName, object]] = []

    def fake_document(root):
        constructed.append((AgentName.DOCUMENT, root))
        return RecordingAgent(AgentName.DOCUMENT, [])

    def fake_research():
        constructed.append((AgentName.RESEARCH, None))
        return RecordingAgent(AgentName.RESEARCH, [])

    def fake_drafting():
        constructed.append((AgentName.DRAFTING, None))
        return RecordingAgent(AgentName.DRAFTING, [])

    monkeypatch.setattr("app.agents.registry.DocumentAgent.from_deepseek_env", fake_document)
    monkeypatch.setattr("app.agents.registry.ResearchAgent.from_env", fake_research)
    monkeypatch.setattr("app.agents.registry.DraftingAgent.from_env", fake_drafting)
    result = build_production_agent_registry(tmp_path)
    assert list(result) == [AgentName.DOCUMENT, AgentName.RESEARCH, AgentName.DRAFTING]
    assert constructed == [
        (AgentName.DOCUMENT, tmp_path.resolve()),
        (AgentName.RESEARCH, None),
        (AgentName.DRAFTING, None),
    ]


def test_service_keeps_tribe_and_router_on_unchanged_global_budget(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    configured = DeepSeekConfig(api_key="test-key", max_tokens=512)
    monkeypatch.setattr(
        DeepSeekConfig, "from_env", classmethod(lambda cls: configured)
    )
    monkeypatch.setattr(
        "app.services.execution.build_production_agent_registry", lambda root: {}
    )

    execution = WeaveExecutionService.from_env(tmp_path)

    assert execution._classifier is not None
    classifier_provider = execution._classifier.provider
    assert isinstance(classifier_provider, DeepSeekProvider)
    assert classifier_provider.config.max_tokens == 512
    assert isinstance(execution._router_provider, DeepSeekProvider)
    assert execution._router_provider.config.max_tokens == 512
    assert configured.max_tokens == 512


def test_production_registry_rejects_unrestricted_root() -> None:
    with pytest.raises(ValueError, match="filesystem root"):
        build_production_agent_registry("/")


def test_from_env_without_deepseek_key_is_lazy_and_safe(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    execution = WeaveExecutionService.from_env(tmp_path)
    result = execution.execute_task(request())
    assert result.errors[0].code == ExecutionErrorCode.CLASSIFIER_UNAVAILABLE
    assert result.agent_results == []


def test_agent_result_payloads_remain_structured_json_compatible() -> None:
    calls: list[AgentName] = []
    agents = registry(calls)

    @dataclass
    class JsonAgent(RecordingAgent):
        def execute(self, context: ExecutionContext) -> AgentResult:
            self.calls.append(self.name)
            self.received.append(context.model_copy(deep=True))
            if self.name == AgentName.DOCUMENT:
                output = DocumentOutput(documents_processed=1)
            elif self.name == AgentName.RESEARCH:
                output = ResearchOutput(
                    plan=ResearchPlan(
                        research_needed=True,
                        questions_to_answer=["What is the synthetic finding?"],
                        search_queries=["synthetic professional finding"],
                        reason="Public evidence is needed",
                    ),
                    summary="Synthetic research summary",
                    metadata=ResearchMetadata(
                        prompt_version="test",
                        prompt_sha256="0" * 64,
                        planner_model="mock",
                        reasoning_model="mock",
                        planner_attempts=1,
                        reasoning_attempts=1,
                        queries_executed=1,
                        pages_selected=1,
                        pages_fetched=1,
                        reasoning_context_characters=10,
                    ),
                )
            else:
                output = DraftingOutput(
                    title="Synthetic client briefing",
                    draft_type="briefing",
                    audience="Synthetic client",
                    draft="Reviewable synthetic draft.",
                    key_points=[],
                    evidence_used=[],
                    assumptions=[],
                    unresolved_items=[],
                    warnings=[],
                    human_review_required=True,
                    external_action_taken=False,
                    metadata=DraftingMetadata(
                        prompt_version="test",
                        prompt_sha256="0" * 64,
                        model="mock",
                        attempts=1,
                        context_characters=10,
                    ),
                )
            payload = output.model_dump_json()
            return AgentResult(
                agent=self.name,
                status=AgentStatus.SUCCESS,
                output=payload,
                metadata={"output_schema": f"{self.name.value.title()}Output"},
            )

    json_agents = {identity: JsonAgent(identity, calls) for identity in AgentName}
    execution, _, _ = service_for(tuple(AgentName), agents=json_agents)
    result = execution.execute_task(request())
    DocumentOutput.model_validate_json(result.agent_results[0].output)
    ResearchOutput.model_validate_json(result.agent_results[1].output)
    final = DraftingOutput.model_validate_json(result.final_output)
    assert final.human_review_required is True
    assert final.external_action_taken is False


def test_drafting_output_limit_has_stage_specific_error_and_reference() -> None:
    class LimitedDrafting:
        name = AgentName.DRAFTING

        def execute(self, _context):
            return AgentResult(
                agent=self.name,
                status=AgentStatus.ERROR,
                error="Drafting model failed",
                metadata={
                    "reason": "output_limit_exceeded",
                    "attempts": 2,
                    "validation_category": "completion_truncated",
                    "attempt_diagnostics": [
                        {"attempt": 1, "category": "completion_truncated", "finish_reason": "length"},
                        {"attempt": 2, "category": "completion_truncated", "finish_reason": "length"},
                    ],
                },
            )

    execution = WeaveExecutionService(
        classifier=FixedClassifier(),
        agents={AgentName.DRAFTING: LimitedDrafting()},
        router=lambda _task, _labels: RouteDecision(
            agents=[AgentName.DRAFTING],
            reasoning="synthetic drafting route",
            router_version="router-v0.4",
        ),
    )
    result = execution.execute_task(request())
    assert result.errors[0].code == ExecutionErrorCode.DRAFTING_OUTPUT_LIMIT_EXCEEDED
    assert result.errors[0].retryable is True
    assert result.errors[0].diagnostic_id is not None
    assert result.errors[0].diagnostic_id.startswith("drafting-")
    assert result.agent_results[0].metadata["attempts"] == 2


def test_research_no_evidence_has_specific_code_and_reference() -> None:
    class NoEvidenceResearch:
        name = AgentName.RESEARCH

        def execute(self, _context):
            return AgentResult(
                agent=self.name,
                status=AgentStatus.ERROR,
                error="No usable public webpage evidence could be retrieved",
                metadata={"reason": "no_usable_web_evidence"},
            )

    execution = WeaveExecutionService(
        classifier=FixedClassifier(),
        agents={AgentName.RESEARCH: NoEvidenceResearch()},
        router=lambda _task, _labels: RouteDecision(
            agents=[AgentName.RESEARCH],
            reasoning="synthetic research route",
            router_version="router-v0.4",
        ),
    )
    result = execution.execute_task(request())
    assert result.errors[0].code == ExecutionErrorCode.RESEARCH_EVIDENCE_UNAVAILABLE
    assert result.errors[0].retryable is True
    assert result.errors[0].diagnostic_id.startswith("research-")
