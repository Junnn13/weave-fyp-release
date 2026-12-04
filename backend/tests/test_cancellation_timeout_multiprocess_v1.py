from __future__ import annotations

import asyncio
import json
import math
import multiprocessing
import socket
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from queue import Empty
from typing import Any

import httpx
import pytest

from app.agents.document import DocumentAgent
from app.agents.drafting import DraftingAgent
from app.agents.research import ResearchAgent
from api_test_support import create_app
from app.api.dependencies import get_execution_service
from app.api.routes import execute_task as http_execute_task
from app.llm.base import LLMProvider, LLMResponse, LLMUsage
from app.research.fetch import FetchError, FetchProvider, SafeHttpFetcher
from app.research.search import (
    BraveSearchConfig,
    BraveSearchProvider,
    SearchProvider,
    SearchProviderError,
)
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
from app.schemas.research import FetchedSource, ResearchPlan, SearchResult
from app.schemas.routing import AgentName, RouteDecision
from app.schemas.task import TaskRequest
from app.services.execution import WeaveExecutionService
from app.services.workflow_runtime import WorkflowRuntime


pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _classification() -> ClassificationResult:
    return ClassificationResult(
        trigger=Trigger.INTERNAL,
        recurrence=Recurrence.ONE_TIME,
        information_dependency=InformationDependency.HYBRID,
        beneficiary=Beneficiary.INTERNAL,
        execution_complexity=ExecutionComplexity.SEQUENTIAL,
    )


class FixedClassifier:
    def predict(self, _task_text: str) -> ClassificationResult:
        return _classification()


def _request(task_id: str = "reliability-task") -> TaskRequest:
    return TaskRequest(
        task_id=task_id,
        task_text=f"{task_id} perform a synthetic offline task",
        provided_inputs={"record": {"source_id": f"inline:{task_id}"}},
    )


def _service(route: list[AgentName], agents: dict[AgentName, Any]) -> WeaveExecutionService:
    return WeaveExecutionService(
        classifier=FixedClassifier(),
        agents=agents,
        router=lambda _task, _labels: RouteDecision(
            agents=route,
            reasoning="synthetic reliability route",
            router_version="router-v0.4",
        ),
    )


@dataclass
class SuccessAgent:
    name: AgentName
    invocations: list[AgentName]

    def execute(self, context: ExecutionContext) -> AgentResult:
        self.invocations.append(self.name)
        return AgentResult(
            agent=self.name,
            status=AgentStatus.SUCCESS,
            output=json.dumps({"task_id": context.task_id, "agent": self.name.value}),
            warnings=[f"warning-{context.task_id}-{self.name.value}"],
        )


class GateAgent(SuccessAgent):
    def __init__(
        self,
        name: AgentName,
        invocations: list[AgentName],
        entered: threading.Event,
        release: threading.Event,
    ) -> None:
        super().__init__(name, invocations)
        self.entered = entered
        self.release = release

    def execute(self, context: ExecutionContext) -> AgentResult:
        self.entered.set()
        if not self.release.wait(timeout=5):
            raise RuntimeError("test gate was not released")
        return super().execute(context)


@pytest.mark.parametrize(
    ("target", "route"),
    (
        (AgentName.DOCUMENT, [AgentName.DOCUMENT, AgentName.RESEARCH]),
        (AgentName.RESEARCH, [AgentName.RESEARCH, AgentName.DRAFTING]),
        (AgentName.DRAFTING, [AgentName.DRAFTING]),
    ),
)
async def test_asyncio_cancellation_cannot_interrupt_synchronous_agent_work(
    target: AgentName, route: list[AgentName]
) -> None:
    """C02-C06: cancellation is queued, but sync orchestration finishes first."""

    entered = threading.Event()
    release = threading.Event()
    invocations: list[AgentName] = []
    agents: dict[AgentName, Any] = {
        identity: (
            GateAgent(identity, invocations, entered, release)
            if identity == target
            else SuccessAgent(identity, invocations)
        )
        for identity in route
    }
    service = _service(route, agents)
    runtime = WorkflowRuntime()
    loop = asyncio.get_running_loop()
    cancel_results: list[bool] = []

    task = asyncio.create_task(http_execute_task(_request(), service, runtime))

    def request_cancellation() -> None:
        assert entered.wait(timeout=5)
        loop.call_soon_threadsafe(lambda: cancel_results.append(task.cancel()))
        release.set()

    controller = threading.Thread(target=request_cancellation, daemon=True)
    controller.start()
    with pytest.raises(asyncio.CancelledError):
        await task
    controller.join(timeout=5)
    await runtime.wait_for_idle(timeout=5)
    await runtime.shutdown()

    assert not controller.is_alive()
    assert cancel_results == [True]
    assert invocations == route


async def test_cancellation_queued_between_agents_does_not_stop_downstream() -> None:
    """C07: the sync loop has no await/checkpoint between sequential agents."""

    loop = asyncio.get_running_loop()
    invocations: list[AgentName] = []
    task_holder: dict[str, asyncio.Task] = {}
    cancel_results: list[bool] = []

    @dataclass
    class SchedulingAgent(SuccessAgent):
        def execute(self, context: ExecutionContext) -> AgentResult:
            loop.call_soon_threadsafe(
                lambda: cancel_results.append(task_holder["task"].cancel())
            )
            return super().execute(context)

    service = _service(
        [AgentName.DOCUMENT, AgentName.DRAFTING],
        {
            AgentName.DOCUMENT: SchedulingAgent(AgentName.DOCUMENT, invocations),
            AgentName.DRAFTING: SuccessAgent(AgentName.DRAFTING, invocations),
        },
    )
    runtime = WorkflowRuntime()
    task = asyncio.create_task(http_execute_task(_request(), service, runtime))
    task_holder["task"] = task

    with pytest.raises(asyncio.CancelledError):
        await task
    await runtime.wait_for_idle(timeout=5)
    await runtime.shutdown()

    assert cancel_results == [True]
    assert invocations == [AgentName.DOCUMENT, AgentName.DRAFTING]


def _draft_payload(task_id: str) -> dict[str, Any]:
    return {
        "title": f"Review for {task_id}",
        "draft_type": "briefing",
        "audience": "Reviewer",
        "draft": f"Review {task_id} before use.",
        "key_points": ["Keep the task isolated."],
        "evidence_used": [
            {"origin": "task", "source_id": "task", "claim": task_id}
        ],
        "assumptions": [],
        "unresolved_items": [],
        "warnings": [],
        "human_review_required": True,
        "external_action_taken": False,
    }


class CancellationRetryProvider(LLMProvider):
    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        task_holder: dict[str, asyncio.Task],
        cancel_results: list[bool],
        task_id: str,
    ) -> None:
        self.loop = loop
        self.task_holder = task_holder
        self.cancel_results = cancel_results
        self.task_id = task_id
        self.calls = 0

    def complete_json(self, *, system_prompt: str, user_prompt: str) -> LLMResponse:
        self.calls += 1
        if self.calls == 1:
            self.loop.call_soon_threadsafe(
                lambda: self.cancel_results.append(
                    self.task_holder["task"].cancel()
                )
            )
            raise TimeoutError("synthetic timeout with secret detail")
        return LLMResponse(
            content=json.dumps(_draft_payload(self.task_id)),
            model="synthetic",
            usage=LLMUsage(prompt_tokens=11, completion_tokens=7, total_tokens=18),
        )


async def test_cancellation_during_retry_does_not_stop_synchronous_retry() -> None:
    """C08/T07: retry succeeds before queued task cancellation can run."""

    loop = asyncio.get_running_loop()
    task_holder: dict[str, asyncio.Task] = {}
    cancel_results: list[bool] = []
    task_id = "retry-cancel"
    provider = CancellationRetryProvider(
        loop, task_holder, cancel_results, task_id
    )
    service = _service(
        [AgentName.DRAFTING],
        {
            AgentName.DRAFTING: DraftingAgent(
                provider, max_model_attempts=2
            )
        },
    )
    runtime = WorkflowRuntime()
    task = asyncio.create_task(
        http_execute_task(_request(task_id), service, runtime)
    )
    task_holder["task"] = task

    with pytest.raises(asyncio.CancelledError):
        await task
    await runtime.wait_for_idle(timeout=5)
    await runtime.shutdown()

    assert cancel_results == [True]
    assert provider.calls == 2


async def test_asgi_disconnect_after_body_is_not_polled_and_work_completes() -> None:
    """C01/C10/T10: the app never consumes the queued disconnect event."""

    completed: list[str] = []

    class RecordingService:
        def execute_task(self, request: TaskRequest):
            completed.append(request.task_id)
            return _service(
                [AgentName.DOCUMENT],
                {AgentName.DOCUMENT: SuccessAgent(AgentName.DOCUMENT, [])},
            ).execute_task(request)

    application = create_app()

    async def dependency() -> RecordingService:
        return RecordingService()

    application.dependency_overrides[get_execution_service] = dependency
    body = _request("disconnected-client").model_dump_json().encode()
    receive_calls = 0
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        nonlocal receive_calls
        receive_calls += 1
        if receive_calls == 1:
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/tasks/execute",
        "raw_path": b"/api/tasks/execute",
        "query_string": b"",
        "headers": [(b"host", b"localhost"), (b"content-type", b"application/json")],
        "client": ("127.0.0.1", 12345),
        "server": ("127.0.0.1", 80),
        "root_path": "",
    }

    async with application.router.lifespan_context(application):
        await application(scope, receive, send)

    assert receive_calls == 1
    assert completed == ["disconnected-client"]
    assert any(
        message["type"] == "http.response.start" and message["status"] == 200
        for message in sent
    )
    response_body = b"".join(
        message.get("body", b"")
        for message in sent
        if message["type"] == "http.response.body"
    )
    assert b"disconnected-client" in response_body


class SequenceProvider(LLMProvider):
    def __init__(self, *outcomes: LLMResponse | Exception) -> None:
        self.outcomes = list(outcomes)
        self.calls = 0

    def complete_json(self, *, system_prompt: str, user_prompt: str) -> LLMResponse:
        self.calls += 1
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _response(payload: dict[str, Any]) -> LLMResponse:
    return LLMResponse(
        content=json.dumps(payload),
        model="synthetic",
        usage=LLMUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15),
    )


def _context(task_id: str, route: list[AgentName]) -> ExecutionContext:
    return ExecutionContext(
        task_id=task_id,
        task_text=f"{task_id} synthetic task",
        route=RouteDecision(
            agents=route,
            reasoning="synthetic",
            router_version="router-v0.4",
        ),
        execution_mode=ExecutionMode.EXECUTABLE_NOW,
        provided_inputs={"record": {"value": task_id}},
    )


def _plan_payload() -> dict[str, Any]:
    return {
        "research_needed": True,
        "questions_to_answer": ["What is the public rule?"],
        "search_queries": ["synthetic query"],
        "reason": "Public evidence is needed.",
    }


def _reasoning_payload() -> dict[str, Any]:
    return {
        "summary": "The source supports the synthetic finding.",
        "findings": [
            {
                "statement": "The source supports the synthetic finding.",
                "supporting_source_ids": ["web-1"],
                "basis": "source_fact",
                "confidence": "high",
            }
        ],
        "evidence": [
            {
                "source_id": "web-1",
                "title": "Synthetic source",
                "url": "https://public.example.test/source",
                "fact": "The source supports the synthetic finding.",
                "basis": "source_fact",
            }
        ],
        "unresolved_questions": [],
        "conflicting_information": [],
        "warnings": [],
    }


class OneSearch(SearchProvider):
    def search(self, query: str, limit: int) -> list[SearchResult]:
        return [
            SearchResult(
                title="Synthetic source",
                url="https://public.example.test/source",
                snippet="Synthetic evidence",
                rank=1,
                provider="synthetic",
                query=query,
            )
        ]


class OneFetch(FetchProvider):
    def fetch(self, url: str) -> FetchedSource:
        return FetchedSource(
            url=url,
            title="Synthetic source",
            content_type="text/plain",
            text="The source supports the synthetic finding.",
            status_code=200,
            body_bytes=45,
        )


def test_timeout_exhaustion_is_bounded_and_safely_categorized(tmp_path) -> None:
    """T01/T02/T05/T06/T08: stage retries exhaust without leaking details."""

    secret = "Authorization: Bearer synthetic-secret"
    document_provider = SequenceProvider(TimeoutError(secret), TimeoutError(secret))
    document = DocumentAgent(
        tmp_path, document_provider, max_reasoning_attempts=2
    ).execute(_context("document-timeout", [AgentName.DOCUMENT]))
    assert document.status == AgentStatus.ERROR
    assert document.metadata["reason"] == "provider_error"
    assert document.metadata["attempts"] == 2
    assert [item["category"] for item in document.metadata["diagnostics"]] == [
        "provider_call_error",
        "provider_call_error",
    ]

    planner_provider = SequenceProvider(TimeoutError(secret), TimeoutError(secret))
    planner = ResearchAgent(
        planner_provider,
        OneSearch(),
        OneFetch(),
        max_model_attempts=2,
    ).execute(_context("planner-timeout", [AgentName.RESEARCH]))
    assert planner.status == AgentStatus.ERROR
    assert planner.metadata["reason"] == "planner_provider_timeout"
    assert planner.metadata["attempts"] == 2

    synthesis_provider = SequenceProvider(
        _response(_plan_payload()), TimeoutError(secret), TimeoutError(secret)
    )
    synthesis = ResearchAgent(
        synthesis_provider,
        OneSearch(),
        OneFetch(),
        max_model_attempts=2,
    ).execute(_context("synthesis-timeout", [AgentName.RESEARCH]))
    assert synthesis.status == AgentStatus.ERROR
    assert synthesis.metadata["reason"] == "reasoning_provider_timeout"
    assert synthesis.metadata["attempts"] == 2

    drafting_provider = SequenceProvider(TimeoutError(secret), TimeoutError(secret))
    drafting = DraftingAgent(
        drafting_provider, max_model_attempts=2
    ).execute(_context("drafting-timeout", [AgentName.DRAFTING]))
    assert drafting.status == AgentStatus.ERROR
    assert drafting.metadata["reason"] == "provider_timeout"
    assert drafting.metadata["attempts"] == 2

    serialized = "\n".join(
        result.model_dump_json()
        for result in (document, planner, synthesis, drafting)
    )
    assert "synthetic-secret" not in serialized


def test_research_timeout_then_retry_preserves_unknown_usage_as_null() -> None:
    """T07: recovery is bounded; usage stays null when an attempt returned none."""

    provider = SequenceProvider(
        TimeoutError("synthetic planner timeout"),
        _response(_plan_payload()),
        _response(_reasoning_payload()),
    )
    result = ResearchAgent(
        provider,
        OneSearch(),
        OneFetch(),
        max_model_attempts=2,
    ).execute(_context("research-recovery", [AgentName.RESEARCH]))

    assert result.status == AgentStatus.SUCCESS
    assert result.output is not None
    output = json.loads(result.output)
    assert output["metadata"]["planner_attempts"] == 2
    assert output["metadata"]["planner_prompt_tokens"] is None
    assert output["metadata"]["planner_completion_tokens"] is None
    assert output["metadata"]["planner_total_tokens"] is None
    assert output["metadata"]["reasoning_attempts"] == 1
    assert output["metadata"]["reasoning_total_tokens"] == 15


def test_search_and_fetch_timeout_exceptions_are_safely_normalized() -> None:
    """T03/T04: injected HTTP timeouts become bounded public-safe errors."""

    request = httpx.Request("GET", "https://public.example.test/source")

    class TimeoutSearchClient:
        def get(self, *_args, **_kwargs):
            raise httpx.ReadTimeout(
                "Authorization: Bearer synthetic-secret", request=request
            )

    search = BraveSearchProvider(
        BraveSearchConfig(api_key="synthetic-not-live", timeout_seconds=7.0),
        client=TimeoutSearchClient(),  # type: ignore[arg-type]
    )
    with pytest.raises(SearchProviderError) as search_error:
        search.search("synthetic query", 1)
    assert str(search_error.value) == "Brave web search failed"
    assert isinstance(search_error.value.__cause__, httpx.ReadTimeout)
    assert "synthetic-secret" not in str(search_error.value)

    class TimeoutFetchClient:
        def stream(self, *_args, **_kwargs):
            raise httpx.ReadTimeout(
                "Authorization: Bearer synthetic-secret", request=request
            )

    fetcher = SafeHttpFetcher(
        client=TimeoutFetchClient(),  # type: ignore[arg-type]
        resolver=lambda _hostname: ["93.184.216.34"],
        timeout_seconds=9.0,
    )
    with pytest.raises(FetchError) as fetch_error:
        fetcher.fetch("https://public.example.test/source")
    assert fetch_error.value.code == "fetch_transport_error"
    assert str(fetch_error.value) == "Webpage retrieval failed"
    assert "synthetic-secret" not in str(fetch_error.value)


def test_no_workflow_deadline_even_when_fake_clock_exceeds_two_minutes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T09: large per-agent and workflow durations do not change success."""

    from app.orchestration import service as orchestration_service
    from app.services import execution as execution_service

    orchestration_readings = iter(
        (0, 40_000_000_000, 40_000_000_000, 80_000_000_000,
         80_000_000_000, 120_000_000_000)
    )
    workflow_readings = iter((0, 120_000_000_000))
    monkeypatch.setattr(
        orchestration_service, "monotonic_ns", lambda: next(orchestration_readings)
    )
    monkeypatch.setattr(
        execution_service, "monotonic_ns", lambda: next(workflow_readings)
    )
    invocations: list[AgentName] = []
    route = [AgentName.DOCUMENT, AgentName.RESEARCH, AgentName.DRAFTING]
    result = _service(
        route,
        {identity: SuccessAgent(identity, invocations) for identity in route},
    ).execute_task(_request("long-workflow"))

    assert result.orchestration_status == OrchestrationStatus.SUCCESS
    assert [item.duration_ms for item in result.agent_results] == [
        40_000.0,
        40_000.0,
        40_000.0,
    ]
    assert result.safe_execution_metadata.workflow_duration_ms == 120_000.0


class ConcurrencyProbeAgent:
    name = AgentName.DOCUMENT

    def __init__(self, parties: int) -> None:
        self.barrier = threading.Barrier(parties)
        self.lock = threading.Lock()
        self.active = 0
        self.peak = 0

    def execute(self, context: ExecutionContext) -> AgentResult:
        with self.lock:
            self.active += 1
            self.peak = max(self.peak, self.active)
        try:
            self.barrier.wait(timeout=5)
            return AgentResult(
                agent=self.name,
                status=AgentStatus.SUCCESS,
                output=json.dumps({"task_id": context.task_id}),
                warnings=[f"warning-{context.task_id}"],
            )
        finally:
            with self.lock:
                self.active -= 1


@pytest.mark.parametrize("request_count", (4, 8, 16))
def test_bounded_callers_receive_no_internal_admission_rejection(
    request_count: int,
) -> None:
    """B01-B03/B08: callers can enter concurrently; the service adds no cap."""

    probe = ConcurrencyProbeAgent(request_count)
    service = _service([AgentName.DOCUMENT], {AgentName.DOCUMENT: probe})
    requests = [_request(f"load-{index}") for index in range(request_count)]

    with ThreadPoolExecutor(max_workers=request_count) as executor:
        results = list(executor.map(service.execute_task, requests))

    assert probe.peak == request_count
    assert all(
        result.orchestration_status == OrchestrationStatus.SUCCESS
        for result in results
    )
    for index, result in enumerate(results):
        expected_task_id = f"load-{index}"
        assert result.task_id == expected_task_id
        assert json.loads(result.agent_results[0].output)["task_id"] == expected_task_id
        assert result.warnings == [f"warning-{expected_task_id}"]


class SelectiveGateAgent:
    name = AgentName.DOCUMENT

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.release = threading.Event()

    def execute(self, context: ExecutionContext) -> AgentResult:
        if context.task_id == "blocked-request":
            self.entered.set()
            if not self.release.wait(timeout=5):
                raise RuntimeError("test gate was not released")
            return AgentResult(
                agent=self.name,
                status=AgentStatus.ERROR,
                error="Synthetic bounded failure",
            )
        return AgentResult(
            agent=self.name,
            status=AgentStatus.SUCCESS,
            output=json.dumps({"task_id": context.task_id}),
        )


def test_blocked_caller_occupies_its_worker_but_peer_and_successor_complete() -> None:
    """B04/B06: no service timeout; independent caller workers remain isolated."""

    agent = SelectiveGateAgent()
    service = _service([AgentName.DOCUMENT], {AgentName.DOCUMENT: agent})
    with ThreadPoolExecutor(max_workers=2) as executor:
        blocked = executor.submit(service.execute_task, _request("blocked-request"))
        assert agent.entered.wait(timeout=5)
        peer = executor.submit(service.execute_task, _request("peer-request"))
        assert peer.result(timeout=5).orchestration_status == OrchestrationStatus.SUCCESS
        agent.release.set()
        assert blocked.result(timeout=5).orchestration_status == OrchestrationStatus.ERROR
        successor = executor.submit(
            service.execute_task, _request("successor-request")
        )
        assert (
            successor.result(timeout=5).orchestration_status
            == OrchestrationStatus.SUCCESS
        )


class ProcessAgent:
    def __init__(
        self,
        name: AgentName,
        worker_index: int,
        invocations: list[tuple[str, str]],
        failed_task: str,
    ) -> None:
        self.name = name
        self.worker_index = worker_index
        self.invocations = invocations
        self.failed_task = failed_task

    def execute(self, context: ExecutionContext) -> AgentResult:
        self.invocations.append((context.task_id, self.name.value))
        warning = f"shared-warning-{context.task_id}"
        if self.name == AgentName.DOCUMENT and context.task_id == self.failed_task:
            return AgentResult(
                agent=self.name,
                status=AgentStatus.ERROR,
                error="Synthetic process-local Document failure",
                warnings=[warning],
                metadata={"reason": "synthetic_process_failure"},
            )

        sources: list[str] = []
        if self.name == AgentName.DOCUMENT:
            sources = [f"inline:{context.task_id}"]
        elif self.name == AgentName.RESEARCH:
            sources = [f"web:{context.task_id}"]
        else:
            for upstream in context.agent_outputs.values():
                sources.extend(json.loads(upstream)["source_ids"])
        output = {
            "task_id": context.task_id,
            "source_ids": sources,
            "usage": {
                "prompt_tokens": 100_000 * self.worker_index
                + 100 * len(context.task_id)
                + list(AgentName).index(self.name),
                "completion_tokens": 10 + list(AgentName).index(self.name),
            },
        }
        warnings = [warning]
        if self.name == AgentName.RESEARCH:
            warnings.append(f"research-warning-{context.task_id}")
        if self.name == AgentName.DRAFTING:
            warnings.append(f"drafting-warning-{context.task_id}")
        return AgentResult(
            agent=self.name,
            status=AgentStatus.SUCCESS,
            output=json.dumps(output, sort_keys=True),
            warnings=warnings,
            metadata={"usage": output["usage"]},
        )


def _process_route(task_id: str) -> list[AgentName]:
    if task_id.endswith("docdraft"):
        return [AgentName.DOCUMENT, AgentName.DRAFTING]
    if task_id.endswith("researchdraft"):
        return [AgentName.RESEARCH, AgentName.DRAFTING]
    return [AgentName.DOCUMENT, AgentName.RESEARCH, AgentName.DRAFTING]


def _process_worker(worker_index: int, output_queue) -> None:
    def forbid_network(*_args, **_kwargs):
        raise AssertionError("external network access attempted")

    socket.create_connection = forbid_network
    invocations: list[tuple[str, str]] = []
    failed_task = "process-1-full"
    agents = {
        identity: ProcessAgent(identity, worker_index, invocations, failed_task)
        for identity in AgentName
    }
    service = WeaveExecutionService(
        classifier=FixedClassifier(),
        agents=agents,
        router=lambda task_text, _labels: RouteDecision(
            agents=_process_route(task_text.split()[0]),
            reasoning="synthetic process route",
            router_version="router-v0.4",
        ),
    )
    results = []
    for suffix in ("docdraft", "researchdraft", "full"):
        task_id = f"process-{worker_index}-{suffix}"
        result = service.execute_task(_request(task_id))
        results.append(result.model_dump(mode="json"))
    output_queue.put(
        {
            "worker_index": worker_index,
            "pid": multiprocessing.current_process().pid,
            "invocations": invocations,
            "results": results,
        }
    )


def test_spawned_processes_preserve_task_evidence_usage_and_failure_isolation() -> None:
    """M01-M08: bounded spawn-process isolation and clean lifecycle."""

    context = multiprocessing.get_context("spawn")
    output_queue = context.Queue()
    processes = [
        context.Process(target=_process_worker, args=(index, output_queue))
        for index in range(3)
    ]
    owned_pids: set[int] = set()
    records: list[dict[str, Any]] = []
    try:
        for process in processes:
            process.start()
            assert process.pid is not None
            owned_pids.add(process.pid)
        for _ in processes:
            try:
                records.append(output_queue.get(timeout=15))
            except Empty:
                pytest.fail("worker process did not return a bounded result")
        for process in processes:
            process.join(timeout=15)
            assert not process.is_alive()
            assert process.exitcode == 0
    finally:
        for process in processes:
            if process.is_alive():
                process.terminate()
                process.join(timeout=5)
        output_queue.close()
        output_queue.join_thread()

    assert len(records) == 3
    all_task_ids = {
        result["task_id"]
        for record in records
        for result in record["results"]
    }
    assert len(all_task_ids) == 9

    for record in records:
        worker_index = record["worker_index"]
        events = record["invocations"]
        for result in record["results"]:
            task_id = result["task_id"]
            route = [item for item in _process_route(task_id)]
            event_agents = [
                AgentName(agent) for event_task, agent in events if event_task == task_id
            ]
            serialized = json.dumps(result, sort_keys=True)
            assert all(
                other == task_id or other not in serialized for other in all_task_ids
            )
            assert math.isfinite(
                result["safe_execution_metadata"]["workflow_duration_ms"]
            )
            assert result["safe_execution_metadata"]["workflow_duration_ms"] >= 0

            if task_id == "process-1-full":
                assert result["orchestration_status"] == "error"
                assert [item["status"] for item in result["agent_results"]] == [
                    "error",
                    "blocked",
                    "blocked",
                ]
                assert event_agents == [AgentName.DOCUMENT]
                assert result["agent_results"][0]["duration_ms"] is not None
                assert result["agent_results"][1]["duration_ms"] is None
                assert result["agent_results"][2]["duration_ms"] is None
                continue

            assert result["orchestration_status"] == "success"
            assert event_agents == route
            expected_sources = set()
            if AgentName.DOCUMENT in route:
                expected_sources.add(f"inline:{task_id}")
            if AgentName.RESEARCH in route:
                expected_sources.add(f"web:{task_id}")
            draft = json.loads(result["final_output"])
            assert set(draft["source_ids"]) == expected_sources
            assert draft["task_id"] == task_id
            assert draft["usage"]["prompt_tokens"] // 100_000 == worker_index
            assert all(
                item["duration_ms"] is not None
                and math.isfinite(item["duration_ms"])
                and item["duration_ms"] >= 0
                for item in result["agent_results"]
            )
            lineage = {
                item["message"]: item for item in result["warning_details"]
            }
            shared = lineage[f"shared-warning-{task_id}"]
            assert shared["reported_by"][-1] == "drafting"

    assert not any(
        child.pid in owned_pids for child in multiprocessing.active_children()
    )
