from __future__ import annotations

import socket
from contextlib import asynccontextmanager
from copy import deepcopy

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
from app.services.execution import WeaveExecutionService


pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def classification() -> ClassificationResult:
    return ClassificationResult(
        trigger=Trigger.INTERNAL,
        recurrence=Recurrence.ONE_TIME,
        information_dependency=InformationDependency.INTERNAL_ONLY,
        beneficiary=Beneficiary.CLIENT_FACING,
        execution_complexity=ExecutionComplexity.ATOMIC,
    )


def result_for(
    request: TaskRequest,
    agents: list[AgentName] | None = None,
    *,
    error: TaskExecutionError | None = None,
) -> TaskExecutionResult:
    selected = agents or []
    route = RouteDecision(
        agents=selected,
        reasoning="Synthetic test route",
        router_version="router-v0.4",
    )
    results = [
        AgentResult(
            agent=agent,
            status=AgentStatus.SUCCESS,
            output=f"Synthetic {agent.value} output",
            metadata={"external_action_taken": False},
        )
        for agent in selected
    ]
    has_error = error is not None
    return TaskExecutionResult(
        task_id=request.task_id,
        task_reference="sha256:" + "0" * 64,
        classification=classification(),
        route=route,
        router_version="router-v0.4",
        execution_mode=request.execution_mode,
        orchestration_status=(
            OrchestrationStatus.ERROR if has_error else OrchestrationStatus.SUCCESS
        ),
        agent_results=[] if has_error else results,
        final_output=(results[-1].output if results and not has_error else None),
        human_review_required=(AgentName.DRAFTING in selected and not has_error),
        errors=[error] if error else [],
        safe_execution_metadata=SafeExecutionMetadata(
            task_sha256="0" * 64,
            selected_agents=selected,
            executed_agents=[] if has_error else selected,
            supported_agents=list(AgentName),
            provided_input_count=len(request.provided_inputs),
            provided_file_count=0,
        ),
    )


class FakeExecutionService:
    def __init__(self) -> None:
        self.requests: list[TaskRequest] = []

    def execute_task(self, request: TaskRequest) -> TaskExecutionResult:
        self.requests.append(request)
        routes = {
            "draft": [AgentName.DRAFTING],
            "multi": [AgentName.DOCUMENT, AgentName.RESEARCH],
        }
        return result_for(request, routes.get(request.task_id, []))


@pytest.fixture
def fake_service() -> FakeExecutionService:
    return FakeExecutionService()


@pytest.fixture
async def client(fake_service: FakeExecutionService):
    application = create_app()

    async def fake_dependency() -> FakeExecutionService:
        return fake_service

    application.dependency_overrides[get_execution_service] = fake_dependency
    async with running_client(application) as test_client:
        yield test_client


@asynccontextmanager
async def running_client(application):
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://localhost"
        ) as test_client:
            yield test_client


def payload(**changes) -> dict:
    value = {
        "task_id": "draft",
        "task_text": "Draft a synthetic client update from the supplied facts.",
        "provided_inputs": {"facts": ["Synthetic fact one"]},
    }
    value.update(changes)
    return value


async def test_health_is_liveness_only_and_does_not_construct_service() -> None:
    application = create_app()

    def forbidden_dependency():
        raise AssertionError("health must not construct providers")

    application.dependency_overrides[get_execution_service] = forbidden_dependency
    async with running_client(application) as test_client:
        response = await test_client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert "deepseek" not in response.text.lower()
    assert "brave" not in response.text.lower()


async def test_drafting_only_response_propagates_review_and_no_external_action(
    client: httpx.AsyncClient,
) -> None:
    response = await client.post("/api/tasks/execute", json=payload())
    body = response.json()
    assert response.status_code == 200
    assert body["route"]["agents"] == ["drafting"]
    assert [item["agent"] for item in body["agent_results"]] == ["drafting"]
    assert body["human_review_required"] is True
    assert body["safe_execution_metadata"]["external_action_taken"] is False
    assert body["agent_results"][0]["metadata"]["external_action_taken"] is False


async def test_multiple_route_outputs_are_preserved(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/api/tasks/execute", json=payload(task_id="multi")
    )
    body = response.json()
    assert response.status_code == 200
    assert body["route"]["agents"] == ["document", "research"]
    assert [item["agent"] for item in body["agent_results"]] == [
        "document",
        "research",
    ]
    assert body["final_output"] == "Synthetic research output"


@pytest.mark.parametrize(
    "changes",
    (
        {"task_text": "   "},
        {"task_text": "x" * 50_001},
        {"unknown": "rejected"},
    ),
)
async def test_invalid_empty_oversized_and_unknown_fields_return_safe_422(
    client: httpx.AsyncClient, fake_service: FakeExecutionService, changes: dict
) -> None:
    response = await client.post("/api/tasks/execute", json=payload(**changes))
    assert response.status_code == 422
    assert fake_service.requests == []
    assert "input" not in response.json()["detail"][0]


async def test_controlled_processing_error_is_a_typed_200_result() -> None:
    class ControlledFailureService:
        def execute_task(self, request: TaskRequest) -> TaskExecutionResult:
            return result_for(
                request,
                error=TaskExecutionError(
                    stage=ExecutionStage.CLASSIFICATION,
                    code=ExecutionErrorCode.CLASSIFICATION_FAILED,
                    message="TRIBE classification could not be completed safely",
                    retryable=True,
                ),
            )

    application = create_app()

    async def controlled_dependency() -> ControlledFailureService:
        return ControlledFailureService()

    application.dependency_overrides[get_execution_service] = controlled_dependency
    async with running_client(application) as test_client:
        response = await test_client.post(
            "/api/tasks/execute", json=payload(task_id="controlled-error")
        )
    assert response.status_code == 200
    assert response.json()["orchestration_status"] == "error"
    assert response.json()["errors"][0]["code"] == "classification_failed"


async def test_empty_executable_route_is_a_typed_http_error_not_a_success() -> None:
    class FixedClassifier:
        def predict(self, _task_text: str) -> ClassificationResult:
            return classification()

    service = WeaveExecutionService(
        classifier=FixedClassifier(),
        agents={},
        router=lambda _task, _labels: RouteDecision(
            agents=[],
            reasoning="No capability selected for the supplied invoice",
            router_version="router-v0.4",
        ),
    )
    application = create_app()

    async def dependency() -> WeaveExecutionService:
        return service

    application.dependency_overrides[get_execution_service] = dependency

    async with running_client(application) as test_client:
        response = await test_client.post(
            "/api/tasks/execute",
            json=payload(
                task_text="Check the invoice and tell me what is outstanding.",
                provided_inputs={"invoice": {"total": 5184, "paid": 3000}},
            ),
        )

    body = response.json()
    assert response.status_code == 200
    assert body["orchestration_status"] == "error"
    assert body["route"]["agents"] == []
    assert body["route"]["reasoning"] == "No capability selected for the supplied invoice"
    assert body["errors"][0]["code"] == "invalid_route"
    assert body["agent_results"] == [] and body["final_output"] is None


async def test_agent_exception_is_a_safe_typed_http_200_error() -> None:
    class FixedClassifier:
        def predict(self, _task_text: str) -> ClassificationResult:
            return classification()

    class CrashingDraftingAgent:
        name = AgentName.DRAFTING

        def execute(self, _context) -> AgentResult:
            raise TimeoutError("Authorization: Bearer synthetic-secret")

    service = WeaveExecutionService(
        classifier=FixedClassifier(),
        agents={AgentName.DRAFTING: CrashingDraftingAgent()},
        router=lambda _task, _labels: RouteDecision(
            agents=[AgentName.DRAFTING],
            reasoning="synthetic drafting route",
            router_version="router-v0.4",
        ),
    )
    application = create_app()

    async def dependency() -> WeaveExecutionService:
        return service

    application.dependency_overrides[get_execution_service] = dependency
    async with running_client(application) as test_client:
        response = await test_client.post(
            "/api/tasks/execute", json=payload(task_id="agent-timeout")
        )

    body = response.json()
    assert response.status_code == 200
    assert body["orchestration_status"] == "error"
    assert body["agent_results"], body
    assert body["agent_results"][0]["status"] == "error"
    assert body["agent_results"][0]["metadata"]["reason"] == (
        "unexpected_exception"
    )
    assert body["errors"][0]["code"] == "drafting_internal_error"
    assert body["safe_execution_metadata"]["external_action_taken"] is False
    assert "synthetic-secret" not in response.text
    assert "authorization" not in response.text.lower()


async def test_unexpected_error_returns_generic_500_without_exception_text() -> None:
    class ExplodingService:
        def execute_task(self, request: TaskRequest) -> TaskExecutionResult:
            raise RuntimeError("Authorization: Bearer top-secret-provider-token")

    application = create_app()

    async def exploding_dependency() -> ExplodingService:
        return ExplodingService()

    application.dependency_overrides[get_execution_service] = exploding_dependency
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application, raise_app_exceptions=False)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://localhost"
        ) as test_client:
            response = await test_client.post("/api/tasks/execute", json=payload())
    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error"}
    assert "secret" not in response.text.lower()
    assert "authorization" not in response.text.lower()


async def test_http_boundary_rejects_all_file_references(
    client: httpx.AsyncClient, fake_service: FakeExecutionService
) -> None:
    response = await client.post(
        "/api/tasks/execute",
        json=payload(
            provided_files=[
                {
                    "id": "file-1",
                    "filename": "synthetic.txt",
                    "storage_path": "uploads/synthetic.txt",
                    "media_type": "text/plain",
                }
            ]
        ),
    )
    assert response.status_code == 422
    assert "not accepted" in response.json()["detail"]
    assert fake_service.requests == []


async def test_http_boundary_rejects_traversal_file_reference(
    client: httpx.AsyncClient, fake_service: FakeExecutionService
) -> None:
    response = await client.post(
        "/api/tasks/execute",
        json=payload(
            provided_files=[
                {
                    "id": "file-escape",
                    "filename": "secret.txt",
                    "storage_path": "../secret.txt",
                }
            ]
        ),
    )

    assert response.status_code == 422
    assert fake_service.requests == []
    assert "secret.txt" not in response.text


async def test_http_boundary_rejects_oversized_inline_json(
    client: httpx.AsyncClient, fake_service: FakeExecutionService
) -> None:
    response = await client.post(
        "/api/tasks/execute",
        json=payload(provided_inputs={"blob": "x" * (5 * 1024 * 1024)}),
    )
    assert response.status_code == 422
    assert "HTTP limit" in response.json()["detail"]
    assert fake_service.requests == []


async def test_requests_are_isolated_and_do_not_open_network(
    client: httpx.AsyncClient, fake_service: FakeExecutionService, monkeypatch
) -> None:
    def forbid_network(*_args, **_kwargs):
        raise AssertionError("external network access attempted")

    monkeypatch.setattr(socket, "create_connection", forbid_network)
    first = payload(task_id="one", provided_inputs={"value": 1})
    second = payload(task_id="two", provided_inputs={"value": 2})
    assert (await client.post("/api/tasks/execute", json=first)).status_code == 200
    assert (await client.post("/api/tasks/execute", json=second)).status_code == 200
    left, right = fake_service.requests
    assert left is not right
    assert left.provided_inputs == {"value": 1}
    assert right.provided_inputs == {"value": 2}
    mutated = deepcopy(left.provided_inputs)
    mutated["value"] = 99
    assert right.provided_inputs == {"value": 2}


async def test_openapi_and_docs_are_generated(client: httpx.AsyncClient) -> None:
    schema_response = await client.get("/openapi.json")
    docs_response = await client.get("/docs")
    assert schema_response.status_code == 200
    assert "/health" in schema_response.json()["paths"]
    assert "/api/tasks/execute" in schema_response.json()["paths"]
    assert docs_response.status_code == 200
    assert "swagger" in docs_response.text.lower()
