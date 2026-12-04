"""Offline acceptance coverage for bounded FastAPI workflow execution."""

from __future__ import annotations

import asyncio
import socket
import threading
import time
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest

from api_test_support import create_app
from app.api.dependencies import get_execution_service
from app.schemas.agent import AgentResult, AgentStatus
from app.schemas.classification import (
    Beneficiary,
    ClassificationResult,
    ExecutionComplexity,
    InformationDependency,
    Recurrence,
    Trigger,
)
from app.schemas.execution import ExecutionMode, OrchestrationStatus
from app.schemas.routing import AgentName, RouteDecision
from app.schemas.task import (
    ExecutionErrorCode,
    ExecutionStage,
    SafeExecutionMetadata,
    TaskExecutionError,
    TaskExecutionResult,
    TaskRequest,
)
from app.services.workflow_runtime import (
    WorkflowOverloadedError,
    WorkflowRuntime,
    WorkflowRuntimeUnavailableError,
)


pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _payload(task_id: str) -> dict[str, Any]:
    return {
        "task_id": task_id,
        "task_text": "Draft a synthetic response from supplied facts.",
        "provided_inputs": {"source_id": f"source-{task_id}"},
    }


def _result(
    request: TaskRequest, *, controlled_error: bool = False
) -> TaskExecutionResult:
    agent = AgentName.DRAFTING
    error = (
        TaskExecutionError(
            stage=ExecutionStage.DRAFTING,
            code=ExecutionErrorCode.DRAFTING_FAILED,
            message="Synthetic controlled failure",
        )
        if controlled_error
        else None
    )
    source_id = request.provided_inputs["source_id"]
    output = f"result={request.task_id};source={source_id}"
    agent_result = AgentResult(
        agent=agent,
        status=AgentStatus.ERROR if error else AgentStatus.SUCCESS,
        output=None if error else output,
        error=error.message if error else None,
        warnings=[f"warning-{request.task_id}"],
        metadata={"source_id": source_id, "external_action_taken": False},
        duration_ms=1.0,
    )
    return TaskExecutionResult(
        task_id=request.task_id,
        task_reference=f"sha256:{request.task_id:0<64}"[:71],
        classification=ClassificationResult(
            trigger=Trigger.INTERNAL,
            recurrence=Recurrence.ONE_TIME,
            information_dependency=InformationDependency.INTERNAL_ONLY,
            beneficiary=Beneficiary.CLIENT_FACING,
            execution_complexity=ExecutionComplexity.ATOMIC,
        ),
        route=RouteDecision(
            agents=[agent], reasoning="Synthetic route", router_version="router-v0.4"
        ),
        router_version="router-v0.4",
        execution_mode=ExecutionMode.EXECUTABLE_NOW,
        orchestration_status=(
            OrchestrationStatus.ERROR if error else OrchestrationStatus.SUCCESS
        ),
        agent_results=[agent_result],
        final_output=None if error else output,
        human_review_required=not controlled_error,
        warnings=[f"warning-{request.task_id}"],
        errors=[error] if error else [],
        safe_execution_metadata=SafeExecutionMetadata(
            task_sha256=f"{request.task_id:0<64}"[:64],
            selected_agents=[agent],
            executed_agents=[agent],
            supported_agents=list(AgentName),
            provided_input_count=1,
            provided_file_count=0,
            workflow_duration_ms=2.0,
        ),
    )


@asynccontextmanager
async def _client(application, *, raise_app_exceptions: bool = True):
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(
            app=application, raise_app_exceptions=raise_app_exceptions
        )
        async with httpx.AsyncClient(
            transport=transport, base_url="http://localhost"
        ) as client:
            yield client


async def _wait_until(predicate, *, timeout: float = 5.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():
        if loop.time() >= deadline:
            raise AssertionError("condition was not reached before timeout")
        await asyncio.sleep(0.001)


class GatedService:
    def __init__(self, gate: threading.Event | None = None) -> None:
        self.gate = gate
        self.entered = 0
        self.active = 0
        self.peak_active = 0
        self.calls: list[str] = []
        self._lock = threading.Lock()

    def execute_task(self, request: TaskRequest) -> TaskExecutionResult:
        with self._lock:
            self.calls.append(request.task_id)
            self.entered += 1
            self.active += 1
            self.peak_active = max(self.peak_active, self.active)
        try:
            if self.gate is not None and not self.gate.wait(timeout=5):
                raise RuntimeError("test gate timed out")
            return _result(request)
        finally:
            with self._lock:
                self.active -= 1


def _override(application, service) -> None:
    async def dependency():
        return service

    application.dependency_overrides[get_execution_service] = dependency


async def test_e01_event_loop_remains_responsive_during_blocked_workflow() -> None:
    gate = threading.Event()
    service = GatedService(gate)
    runtime = WorkflowRuntime(max_active_workflows=1, max_queued_workflows=0)
    application = create_app(workflow_runtime=runtime)
    _override(application, service)
    async with _client(application) as client:
        request = asyncio.create_task(
            client.post("/api/tasks/execute", json=_payload("blocked"))
        )
        try:
            await _wait_until(lambda: service.entered == 1)
            heartbeat = asyncio.Event()
            asyncio.get_running_loop().call_soon(heartbeat.set)
            await asyncio.wait_for(heartbeat.wait(), timeout=0.2)
            gate.set()
            assert (await request).status_code == 200
        finally:
            gate.set()
            await asyncio.gather(request, return_exceptions=True)


async def test_e02_e03_e04_e05_http_capacity_and_overload_contract() -> None:
    gate = threading.Event()
    service = GatedService(gate)
    runtime = WorkflowRuntime(
        max_active_workflows=4,
        max_queued_workflows=8,
    )
    application = create_app(workflow_runtime=runtime)
    _override(application, service)

    async with _client(application) as client:
        admitted = [
            asyncio.create_task(client.post("/api/tasks/execute", json=_payload(str(i))))
            for i in range(12)
        ]
        await _wait_until(lambda: runtime.snapshot().admitted == 12)
        snapshot = runtime.snapshot()
        assert (snapshot.active, snapshot.queued, snapshot.capacity) == (4, 8, 12)
        assert runtime.admission_timeout_seconds == 0.25
        assert service.peak_active == 4

        overloaded = await client.post("/api/tasks/execute", json=_payload("13"))
        assert overloaded.status_code == 503
        assert overloaded.json() == {
            "detail": {
                "code": "service_overloaded",
                "message": "Workflow execution capacity is temporarily unavailable",
            }
        }
        assert overloaded.headers["retry-after"] == "1"
        assert "13" not in service.calls

        gate.set()
        responses = await asyncio.gather(*admitted)
        assert all(response.status_code == 200 for response in responses)
        await runtime.wait_for_idle(timeout=5)
        assert len(service.calls) == 12


async def test_e06_success_releases_capacity_for_a_successor() -> None:
    runtime = WorkflowRuntime(max_active_workflows=1, max_queued_workflows=0)
    try:
        assert await runtime.run(lambda: "first") == "first"
        assert runtime.snapshot().admitted == 0
        assert await runtime.run(lambda: "second") == "second"
        assert runtime.snapshot().admitted == 0
    finally:
        await runtime.shutdown()


async def test_e07_worker_exception_is_safe_and_releases_capacity() -> None:
    class ExplodingService:
        def execute_task(self, request: TaskRequest) -> TaskExecutionResult:
            if request.task_id == "explode":
                raise RuntimeError("SECRET provider detail")
            return _result(request)

    runtime = WorkflowRuntime(max_active_workflows=1, max_queued_workflows=0)
    application = create_app(workflow_runtime=runtime)
    _override(application, ExplodingService())
    async with _client(application, raise_app_exceptions=False) as client:
        failed = await client.post("/api/tasks/execute", json=_payload("explode"))
        assert failed.status_code == 500
        assert failed.json() == {"detail": "Internal server error"}
        assert "secret" not in failed.text.lower()
        await runtime.wait_for_idle(timeout=5)
        assert runtime.snapshot().admitted == 0
        assert (await client.post("/api/tasks/execute", json=_payload("next"))).status_code == 200


async def test_e08_cancelled_waiter_retains_running_capacity() -> None:
    gate = threading.Event()
    service = GatedService(gate)
    runtime = WorkflowRuntime(
        max_active_workflows=1,
        max_queued_workflows=0,
        admission_timeout_seconds=0.02,
    )
    application = create_app(workflow_runtime=runtime)
    _override(application, service)
    async with _client(application) as client:
        waiter = asyncio.create_task(
            client.post("/api/tasks/execute", json=_payload("running"))
        )
        await _wait_until(lambda: service.entered == 1)
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
        assert runtime.snapshot().admitted == 1
        rejected = await client.post("/api/tasks/execute", json=_payload("rejected"))
        assert rejected.status_code == 503
        assert service.calls == ["running"]
        gate.set()
        await runtime.wait_for_idle(timeout=5)
        assert (await client.post("/api/tasks/execute", json=_payload("next"))).status_code == 200


async def test_e09_queued_cancel_never_executes_and_releases_capacity() -> None:
    gate = threading.Event()
    service = GatedService(gate)
    runtime = WorkflowRuntime(max_active_workflows=1, max_queued_workflows=1)
    application = create_app(workflow_runtime=runtime)
    _override(application, service)
    async with _client(application) as client:
        running = asyncio.create_task(
            client.post("/api/tasks/execute", json=_payload("running"))
        )
        await _wait_until(lambda: service.entered == 1)
        queued = asyncio.create_task(
            client.post("/api/tasks/execute", json=_payload("queued"))
        )
        await _wait_until(lambda: runtime.snapshot().queued == 1)
        queued.cancel()
        with pytest.raises(asyncio.CancelledError):
            await queued
        await _wait_until(lambda: runtime.snapshot().admitted == 1)
        assert service.calls == ["running"]
        gate.set()
        assert (await running).status_code == 200


async def test_e10_completion_cancellation_race_releases_once() -> None:
    gate = threading.Event()
    entered = threading.Event()
    runtime = WorkflowRuntime(
        max_active_workflows=1,
        max_queued_workflows=0,
        admission_timeout_seconds=0.02,
    )

    def raced() -> str:
        entered.set()
        assert gate.wait(timeout=5)
        return "finished"

    waiter = asyncio.create_task(runtime.run(raced))
    try:
        await _wait_until(entered.is_set)
        waiter.cancel()
        gate.set()
        with pytest.raises(asyncio.CancelledError):
            await waiter
        await runtime.wait_for_idle(timeout=5)
        assert runtime.snapshot().admitted == 0

        second_gate = threading.Event()
        second = asyncio.create_task(runtime.run(second_gate.wait, 5))
        await _wait_until(lambda: runtime.snapshot().active == 1)
        with pytest.raises(WorkflowOverloadedError):
            await runtime.run(lambda: "must-not-run")
        second_gate.set()
        assert await second is True
        assert runtime.snapshot().admitted == 0
    finally:
        gate.set()
        await asyncio.gather(waiter, return_exceptions=True)
        await runtime.shutdown()


async def test_e11_shutdown_rejects_admission_and_cancels_queued_work() -> None:
    gate = threading.Event()
    entered = threading.Event()
    queued_called = threading.Event()
    runtime = WorkflowRuntime(max_active_workflows=1, max_queued_workflows=1)

    def running() -> str:
        entered.set()
        assert gate.wait(timeout=5)
        return "done"

    first = asyncio.create_task(runtime.run(running))
    second = asyncio.create_task(runtime.run(lambda: queued_called.set()))
    await _wait_until(lambda: entered.is_set() and runtime.snapshot().queued == 1)

    def release_during_shutdown() -> None:
        deadline = time.monotonic() + 5
        while runtime.snapshot().accepting and time.monotonic() < deadline:
            threading.Event().wait(0.001)
        gate.set()

    controller = threading.Thread(target=release_during_shutdown, daemon=True)
    controller.start()
    await runtime.shutdown()
    controller.join(timeout=5)
    assert not controller.is_alive()
    assert await first == "done"
    with pytest.raises(asyncio.CancelledError):
        await second
    assert not queued_called.is_set()
    assert runtime.snapshot().admitted == 0
    with pytest.raises(WorkflowRuntimeUnavailableError):
        await runtime.run(lambda: None)


async def test_e12_concurrent_results_remain_task_scoped_and_offline(monkeypatch) -> None:
    def forbidden_network(*args, **kwargs):
        raise AssertionError("external network access is forbidden")

    monkeypatch.setattr(socket, "create_connection", forbidden_network)

    class IsolatedService:
        def execute_task(self, request: TaskRequest) -> TaskExecutionResult:
            return _result(request)

    runtime = WorkflowRuntime(max_active_workflows=4, max_queued_workflows=0)
    application = create_app(workflow_runtime=runtime)
    _override(application, IsolatedService())
    async with _client(application) as client:
        responses = await asyncio.gather(
            *(client.post("/api/tasks/execute", json=_payload(str(i))) for i in range(4))
        )
    for index, response in enumerate(responses):
        body = response.json()
        task_id = str(index)
        assert response.status_code == 200
        assert body["task_id"] == task_id
        assert body["warnings"] == [f"warning-{task_id}"]
        assert body["agent_results"][0]["metadata"]["source_id"] == f"source-{task_id}"
        assert f"source-{task_id}" in body["final_output"]
        assert body["safe_execution_metadata"]["workflow_duration_ms"] == 2.0


async def test_e13_e14_contracts_validation_and_health_remain_compatible() -> None:
    class ContractService:
        def __init__(self) -> None:
            self.calls: list[str] = []

        def execute_task(self, request: TaskRequest) -> TaskExecutionResult:
            self.calls.append(request.task_id)
            return _result(request, controlled_error=request.task_id == "controlled")

    service = ContractService()
    application = create_app()
    _override(application, service)
    async with _client(application) as client:
        assert (await client.get("/health")).json() == {"status": "ok"}
        success = await client.post("/api/tasks/execute", json=_payload("success"))
        controlled = await client.post(
            "/api/tasks/execute", json=_payload("controlled")
        )
        invalid = await client.post(
            "/api/tasks/execute",
            json={**_payload("invalid"), "provided_files": [{"path": "/tmp/x"}]},
        )
    assert success.status_code == 200
    assert success.json()["orchestration_status"] == "success"
    assert controlled.status_code == 200
    assert controlled.json()["orchestration_status"] == "error"
    assert invalid.status_code == 422
    assert service.calls == ["success", "controlled"]
