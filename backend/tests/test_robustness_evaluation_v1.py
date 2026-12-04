from __future__ import annotations

import json
import math
import socket
import threading
from concurrent.futures import ThreadPoolExecutor

from app.agents.drafting import DraftingAgent
from app.llm.base import LLMProvider, LLMResponse, LLMUsage
from app.schemas.agent import AgentResult, AgentStatus
from app.schemas.classification import (
    Beneficiary,
    ClassificationResult,
    ExecutionComplexity,
    InformationDependency,
    Recurrence,
    Trigger,
)
from app.schemas.document import (
    DocumentEvidence,
    DocumentFact,
    DocumentOutput,
    DocumentReasoning,
    DocumentSource,
)
from app.schemas.drafting import DraftingOutput
from app.schemas.execution import ExecutionContext, OrchestrationStatus
from app.schemas.research import (
    ResearchEvidence,
    ResearchFinding,
    ResearchMetadata,
    ResearchOutput,
    ResearchPlan,
    ResearchSource,
)
from app.schemas.routing import AgentName, RouteDecision
from app.schemas.task import TaskRequest
from app.services.execution import WeaveExecutionService


TASK_COUNT = 8
FAILED_TASK_ID = "task-5"


def _classification() -> ClassificationResult:
    return ClassificationResult(
        trigger=Trigger.INTERNAL,
        recurrence=Recurrence.ONE_TIME,
        information_dependency=InformationDependency.HYBRID,
        beneficiary=Beneficiary.INTERNAL,
        execution_complexity=ExecutionComplexity.SEQUENTIAL,
    )


def _index(task_id: str) -> int:
    return int(task_id.removeprefix("task-"))


def _route_for_index(index: int) -> list[AgentName]:
    variants = (
        [AgentName.DOCUMENT, AgentName.DRAFTING],
        [AgentName.RESEARCH, AgentName.DRAFTING],
        [AgentName.DOCUMENT, AgentName.RESEARCH, AgentName.DRAFTING],
    )
    return variants[index % len(variants)]


class FixedClassifier:
    def predict(self, _task_text: str) -> ClassificationResult:
        return _classification()


class InvocationLog:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.events: list[tuple[str, AgentName]] = []

    def record(self, task_id: str, agent: AgentName) -> None:
        with self._lock:
            self.events.append((task_id, agent))


class IsolatedDocumentAgent:
    name = AgentName.DOCUMENT

    def __init__(self, invocations: InvocationLog) -> None:
        self._invocations = invocations

    def execute(self, context: ExecutionContext) -> AgentResult:
        self._invocations.record(context.task_id, self.name)
        warning = f"document-warning-{context.task_id}"
        if context.task_id == FAILED_TASK_ID:
            return AgentResult(
                agent=self.name,
                status=AgentStatus.ERROR,
                error="Synthetic Document fault",
                warnings=[warning],
                metadata={"reason": "synthetic_document_fault"},
            )

        record = context.provided_inputs["record"]
        source_id = record["source_id"]
        fact = f"{context.task_id} uses {source_id}."
        output = DocumentOutput(
            documents_processed=1,
            sources=[
                DocumentSource(
                    id=source_id,
                    kind="inline",
                    format="json",
                    extracted_text=fact,
                    structured_records=record,
                )
            ],
            warnings=[warning],
            reasoning=DocumentReasoning(
                summary=fact,
                relevant_facts=[
                    DocumentFact(
                        statement=fact,
                        basis="source",
                        source_ids=[source_id],
                    )
                ],
                evidence=[
                    DocumentEvidence(
                        source_id=source_id,
                        source_name=source_id,
                        source_type="inline",
                        locator=f"{source_id} $.source_id",
                        fact=fact,
                        basis="source",
                    )
                ],
                missing_information=[],
                uncertainties=[],
                warnings=[warning],
            ),
        )
        return AgentResult(
            agent=self.name,
            status=AgentStatus.SUCCESS,
            output=output.model_dump_json(),
            warnings=[warning],
            metadata={"output_schema": "DocumentOutput"},
        )


class IsolatedResearchAgent:
    name = AgentName.RESEARCH

    def __init__(self, invocations: InvocationLog) -> None:
        self._invocations = invocations

    def execute(self, context: ExecutionContext) -> AgentResult:
        self._invocations.record(context.task_id, self.name)
        index = _index(context.task_id)
        source_id = f"web-{index}"
        url = f"https://public.example.test/{index}"
        warning = f"research-warning-{context.task_id}"
        fact = f"Public evidence for {context.task_id} comes from {source_id}."
        output = ResearchOutput(
            plan=ResearchPlan(
                research_needed=True,
                questions_to_answer=[f"Question for {context.task_id}"],
                search_queries=[f"query {context.task_id}"],
                reason="Synthetic public evidence is required.",
            ),
            summary=fact,
            findings=[
                ResearchFinding(
                    statement=fact,
                    supporting_source_ids=[source_id],
                    basis="source_fact",
                    confidence="high",
                )
            ],
            evidence=[
                ResearchEvidence(
                    source_id=source_id,
                    title=f"Source {index}",
                    url=url,
                    fact=fact,
                    basis="source_fact",
                )
            ],
            sources=[
                ResearchSource(
                    source_id=source_id,
                    title=f"Source {index}",
                    url=url,
                    snippet=fact,
                    rank=1,
                    provider="synthetic",
                    query=f"query {context.task_id}",
                    quality_hint="synthetic_offline_source",
                    fetched=True,
                    retrieved_url=url,
                    content_type="text/plain",
                )
            ],
            warnings=[warning],
            metadata=ResearchMetadata(
                prompt_version="synthetic",
                prompt_sha256="0" * 64,
                planner_model="synthetic",
                reasoning_model="synthetic",
                planner_attempts=1,
                reasoning_attempts=1,
                planner_prompt_tokens=10 + index,
                planner_completion_tokens=20 + index,
                planner_total_tokens=30 + (2 * index),
                reasoning_prompt_tokens=40 + index,
                reasoning_completion_tokens=50 + index,
                reasoning_total_tokens=90 + (2 * index),
                queries_executed=1,
                pages_selected=1,
                pages_fetched=1,
                reasoning_context_characters=100 + index,
            ),
        )
        return AgentResult(
            agent=self.name,
            status=AgentStatus.SUCCESS,
            output=output.model_dump_json(),
            warnings=[warning],
            metadata={"output_schema": "ResearchOutput"},
        )


class IsolatedDraftingProvider(LLMProvider):
    def complete_json(self, *, system_prompt: str, user_prompt: str) -> LLMResponse:
        payload = json.loads(user_prompt.split("\n", 1)[1])
        task_id = payload["actual_task"].split()[0]
        index = _index(task_id)
        available = payload["available_evidence_references"]
        evidence_used = [
            {
                "origin": origin,
                "source_id": source_id,
                "claim": f"{task_id} claim from {source_id}",
            }
            for origin in ("document", "research")
            for source_id in available[origin]
        ]
        source_ids = [item["source_id"] for item in evidence_used]
        content = {
            "title": f"Review for {task_id}",
            "draft_type": "briefing",
            "audience": "Synthetic reviewer",
            "draft": f"Review {task_id} using {', '.join(source_ids)}.",
            "key_points": [f"Keep evidence isolated for {task_id}."],
            "evidence_used": evidence_used,
            "assumptions": [],
            "unresolved_items": [],
            "warnings": [f"drafting-warning-{task_id}"],
            "human_review_required": True,
            "external_action_taken": False,
        }
        return LLMResponse(
            content=json.dumps(content),
            model="synthetic-drafting",
            usage=LLMUsage(
                prompt_tokens=100 + index,
                completion_tokens=50 + index,
                total_tokens=150 + (2 * index),
            ),
            request_id=f"request-{task_id}",
            finish_reason="stop",
        )


class LoggedDraftingAgent:
    name = AgentName.DRAFTING

    def __init__(self, invocations: InvocationLog) -> None:
        self._invocations = invocations
        self._agent = DraftingAgent(IsolatedDraftingProvider())

    def execute(self, context: ExecutionContext) -> AgentResult:
        self._invocations.record(context.task_id, self.name)
        return self._agent.execute(context)


def test_shared_service_isolates_eight_concurrent_tasks(monkeypatch) -> None:
    """E01-E08: bounded concurrency isolation with no provider or network calls."""

    def forbid_network(*_args, **_kwargs):
        raise AssertionError("external network access attempted")

    monkeypatch.setattr(socket, "create_connection", forbid_network)
    invocations = InvocationLog()
    service = WeaveExecutionService(
        classifier=FixedClassifier(),
        agents={
            AgentName.DOCUMENT: IsolatedDocumentAgent(invocations),
            AgentName.RESEARCH: IsolatedResearchAgent(invocations),
            AgentName.DRAFTING: LoggedDraftingAgent(invocations),
        },
        router=lambda task_text, _labels: RouteDecision(
            agents=_route_for_index(_index(task_text.split()[0])),
            reasoning="Synthetic route selected from task index.",
            router_version="router-v0.4",
        ),
    )
    requests = [
        TaskRequest(
            task_id=f"task-{index}",
            task_text=f"task-{index} run isolated synthetic workflow",
            provided_inputs={
                "record": {
                    "source_id": f"inline:record-{index}",
                    "value": index,
                }
            },
        )
        for index in range(TASK_COUNT)
    ]

    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(service.execute_task, requests))

    assert [result.task_id for result in results] == [
        f"task-{index}" for index in range(TASK_COUNT)
    ]
    events_by_task = {
        task_id: [agent for event_task, agent in invocations.events if event_task == task_id]
        for task_id in (result.task_id for result in results)
    }

    for index, result in enumerate(results):
        task_id = f"task-{index}"
        expected_route = _route_for_index(index)
        assert result.route is not None
        assert result.route.agents == expected_route
        assert result.safe_execution_metadata.external_action_taken is False
        assert result.safe_execution_metadata.workflow_duration_ms is not None
        assert math.isfinite(result.safe_execution_metadata.workflow_duration_ms)
        assert result.safe_execution_metadata.workflow_duration_ms >= 0

        serialized = result.model_dump_json()
        assert all(
            other == index or f"task-{other}" not in serialized
            for other in range(TASK_COUNT)
        )
        assert all(
            not warning or task_id in warning
            for warning in result.warnings
        )
        assert all(task_id in item.message for item in result.warning_details)

        if task_id == FAILED_TASK_ID:
            assert result.orchestration_status == OrchestrationStatus.ERROR
            assert [item.status for item in result.agent_results] == [
                AgentStatus.ERROR,
                AgentStatus.BLOCKED,
                AgentStatus.BLOCKED,
            ]
            assert events_by_task[task_id] == [AgentName.DOCUMENT]
            assert result.final_output is None
            assert result.agent_results[0].duration_ms is not None
            assert math.isfinite(result.agent_results[0].duration_ms)
            assert result.agent_results[0].duration_ms >= 0
            assert result.agent_results[1].duration_ms is None
            assert result.agent_results[2].duration_ms is None
            continue

        assert (
            result.orchestration_status == OrchestrationStatus.SUCCESS
        ), result.model_dump_json()
        assert events_by_task[task_id] == expected_route
        assert all(
            item.duration_ms is not None
            and math.isfinite(item.duration_ms)
            and item.duration_ms >= 0
            for item in result.agent_results
        )
        expected_sources: set[str] = set()
        if AgentName.DOCUMENT in expected_route:
            expected_sources.add(f"inline:record-{index}")
        if AgentName.RESEARCH in expected_route:
            expected_sources.add(f"web-{index}")
            research_result = next(
                item for item in result.agent_results if item.agent == AgentName.RESEARCH
            )
            research = ResearchOutput.model_validate_json(research_result.output)
            assert research.metadata.planner_prompt_tokens == 10 + index
            assert research.metadata.reasoning_completion_tokens == 50 + index

        draft = DraftingOutput.model_validate_json(result.final_output)
        assert {item.source_id for item in draft.evidence_used} == expected_sources
        assert task_id in draft.draft
        assert all(source_id in draft.draft for source_id in expected_sources)
        assert draft.metadata.prompt_tokens == 100 + index
        assert draft.metadata.completion_tokens == 50 + index
        assert draft.metadata.total_tokens == 150 + (2 * index)
        assert draft.human_review_required is True
        assert draft.external_action_taken is False
