"""P6.5.3 retrieval, Drafting warning and partial-completion regressions."""
from __future__ import annotations

import json

import httpx
import pytest

from app.agents.drafting import DraftingAgent
from app.orchestration import Orchestrator
from app.schemas.agent import AgentResult, AgentStatus
from app.schemas.execution import OrchestrationStatus
from app.schemas.routing import AgentName
from app.schemas.task import ExecutionErrorCode
from app.services.execution import WeaveExecutionService
from app.services.fulfilment import assess
from app.services.task_storage import safe_result
from app.research.fetch import FetchError, SafeHttpFetcher
from app.agents.research import _select_candidates
from test_drafting_agent import (
    FakeProvider,
    context as drafting_context,
    draft_payload,
    document_output,
    model_response,
    parsed,
)
from test_research_agent import (
    FakeLLM,
    FakeSearch,
    FakeFetch,
    context as research_context,
    fetched,
    llm_response,
    make_agent,
    plan_payload,
    reasoning_payload,
    search_result,
)
from test_research_evidence_contract import web_evidence
from test_execution_service import service_for, request

PUBLIC_IP = ["93.184.216.34"]


def _fetcher(handler):
    return SafeHttpFetcher(
        httpx.Client(transport=httpx.MockTransport(handler)),
        resolver=lambda _host: PUBLIC_IP,
    )


def test_single_publisher_fetch_selection_keeps_a_secondary_domain_fallback():
    query = "MDA official guidance"
    official = [
        search_result(
            f"https://www.mda.gov.my/guidance-{index}.html",
            title=f"MDA guidance {index}", rank=index, query=query,
        )
        for index in range(1, 7)
    ]
    fallback = search_result(
        "https://industry.example/mda-analysis", title="Industry analysis",
        rank=7, query=query,
    )

    selected = _select_candidates([official + [fallback]])

    assert len(selected) == 6
    assert fallback.url in [item.url for item in selected]
    assert selected[-1].url == fallback.url


def test_http_403_is_classified_and_not_retried():
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        return httpx.Response(403, headers={"content-type": "text/html"}, text="blocked")

    with pytest.raises(FetchError) as caught:
        _fetcher(handler).fetch("https://agency.gov/blocked")
    assert caught.value.code == "http_forbidden"
    assert caught.value.status_code == 403
    assert calls == 1


def test_transient_http_503_is_retried_once_then_used():
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(503, headers={"content-type": "text/plain"}, text="try later")
        return httpx.Response(200, headers={"content-type": "text/plain"}, text="public guidance")

    result = _fetcher(handler).fetch("https://agency.gov/guidance")
    assert result.text == "public guidance"
    assert calls == 2


def test_drafting_bounds_102_warning_items_before_output_validation():
    context = drafting_context()
    context.warnings = [
        f"PDF page {index} contains image/embedded graphical or annotation content; only extractable text is available. OCR is not implemented."
        for index in range(1, 103)
    ]
    result = DraftingAgent(FakeProvider(model_response(draft_payload()))).execute(context)

    assert result.status == AgentStatus.SUCCESS
    output = parsed(result)
    assert len(output.warnings) <= 100
    assert any("PDF pages" in warning for warning in output.warnings)


def _validated_document_result(*, status="error", error_stage="research"):
    return {
        "orchestration_status": status,
        "errors": [{
            "stage": error_stage,
            "code": "research_evidence_unavailable" if error_stage == "research" else "drafting_internal_error",
            "message": "Current external verification could not be completed.",
            "next_step": "Review the retained findings.",
            "diagnostic_id": f"{error_stage}-synthetic",
        }],
        "agent_results": [{
            "agent": "document",
            "status": "success",
            "output": document_output(),
        }],
    }


def test_error_with_validated_document_work_is_partial_not_completed_or_failed():
    value = assess("Check the supplied document", _validated_document_result())
    assert value["status"] == "partial"
    assert any("current external information" in item.lower() for item in value["issues"])
    assert any("partial result" in item.lower() for item in value["issues"])


def test_error_without_validated_upstream_work_remains_failed():
    value = assess("Check the supplied document", {
        "orchestration_status": "error",
        "errors": [{"stage": "research", "message": "failed", "next_step": "retry"}],
        "agent_results": [{"agent": "document", "status": "success", "output": json.dumps({"sources": [], "reasoning": None})}],
    })
    assert value["status"] == "failed"


def test_unsupported_finding_is_excluded_and_validated_research_is_retained():
    valid = {
        "statement": "The synthetic rule requires review.",
        "supporting_source_ids": ["web-1"],
        "basis": "source_fact",
        "confidence": "high",
    }
    unsupported = {
        "statement": "An invented regulator requires ten years.",
        "supporting_source_ids": ["web-999"],
        "basis": "source_fact",
        "confidence": "high",
    }
    payload = reasoning_payload(
        summary="Synthetic partial Research result.",
        findings=[valid, unsupported],
        evidence=[web_evidence()],
    )
    llm = FakeLLM(llm_response(plan_payload()), llm_response(payload))
    agent = make_agent(llm)
    result = agent.execute(research_context(route=(AgentName.RESEARCH, AgentName.DRAFTING)))

    assert result.status == AgentStatus.ERROR
    assert result.output is not None
    assert result.metadata["reason"] == "partial_evidence"
    assert result.metadata["partial_salvage"]["discarded_findings"] == 1
    partial = json.loads(result.output)
    assert [item["statement"] for item in partial["findings"]] == [valid["statement"]]
    assert partial["evidence"][0]["source_id"] == "web-1"
    assert any("unsupported Research finding" in warning for warning in result.warnings)

    execution = research_context(route=(AgentName.RESEARCH, AgentName.DRAFTING))
    execution.agent_outputs[AgentName.DOCUMENT] = document_output()
    fresh_agent = make_agent(FakeLLM(llm_response(plan_payload()), llm_response(payload)))
    orchestration = Orchestrator({
        AgentName.RESEARCH: fresh_agent,
        AgentName.DRAFTING: DraftingAgent(FakeProvider()),
    }).execute(execution)
    assert orchestration.status == OrchestrationStatus.ERROR
    assert orchestration.agent_results[0].output is not None
    assert orchestration.agent_results[1].status == AgentStatus.BLOCKED


def test_research_partial_salvage_output_survives_safe_persistence():
    valid = {
        "statement": "The synthetic rule requires review.",
        "supporting_source_ids": ["web-1"],
        "basis": "source_fact",
        "confidence": "high",
    }
    unsupported = {
        "statement": "Invented regulator requirement.",
        "supporting_source_ids": ["web-999"],
        "basis": "source_fact",
        "confidence": "high",
    }
    llm = FakeLLM(llm_response(plan_payload()), llm_response(reasoning_payload(
        summary="Synthetic partial Research result.",
        findings=[valid, unsupported], evidence=[web_evidence()],
    )))
    result = make_agent(llm).execute(
        research_context(route=(AgentName.RESEARCH,))
    )
    safe = safe_result(type("R", (), {
        "model_dump": lambda self, mode="json": {
            "orchestration_status": "error",
            "errors": [{"stage": "research", "code": "research_partial_evidence"}],
            "agent_results": [{
                "agent": "research", "status": "error", "output": result.output,
                "error": result.error, "warnings": result.warnings,
                "metadata": result.metadata, "duration_ms": result.duration_ms,
            }],
            "final_output": None,
        },
    })())
    assert safe["agent_results"][0]["output"]
    assert "web-999" not in safe["agent_results"][0]["output"]
    assert safe["agent_results"][0]["metadata"]["partial_salvage"]["discarded_findings"] == 1


def test_execution_service_classifies_partial_evidence_specifically() -> None:
    class PartialResearch:
        name = AgentName.RESEARCH

        def execute(self, _context):
            return AgentResult(
                agent=self.name,
                status=AgentStatus.ERROR,
                output='{"summary":"partial"}',
                error="Research returned partial validated evidence",
                metadata={"reason": "partial_evidence"},
            )

    execution, _, _ = service_for(
        (AgentName.RESEARCH,), agents={AgentName.RESEARCH: PartialResearch()}
    )
    result = execution.execute_task(request())
    assert result.errors[0].code == ExecutionErrorCode.RESEARCH_PARTIAL_EVIDENCE
    assert result.errors[0].retryable is True


def test_safe_result_keeps_bounded_saved_research_metadata() -> None:
    class Result:
        def model_dump(self, mode="json"):
            return {
                "orchestration_status": "success",
                "errors": [],
                "agent_results": [{
                    "agent": "research",
                    "status": "success",
                    "output": json.dumps({
                        "summary": "Synthetic saved Research.",
                        "metadata": {
                            "prompt_version": "research-fixture",
                            "prompt_sha256": "0" * 64,
                            "planner_model": "fixture",
                            "reasoning_model": "fixture",
                            "planner_attempts": 1,
                            "reasoning_attempts": 1,
                            "planner_prompt_tokens": 10,
                            "planner_completion_tokens": 2,
                            "planner_total_tokens": 12,
                            "reasoning_prompt_tokens": 20,
                            "reasoning_completion_tokens": 5,
                            "reasoning_total_tokens": 25,
                            "queries_executed": 1,
                            "pages_selected": 1,
                            "pages_fetched": 1,
                            "reasoning_context_characters": 100,
                            "raw_response": "SECRET",
                        },
                        "sources": [],
                    }),
                    "error": None,
                    "warnings": [],
                    "metadata": {},
                    "duration_ms": 1.0,
                }],
                "final_output": None,
            }

    safe = safe_result(Result())
    output = json.loads(safe["agent_results"][0]["output"])
    assert output["metadata"]["prompt_version"] == "research-fixture"
    assert output["metadata"]["reasoning_total_tokens"] == 25
    assert "raw_response" not in output["metadata"]


def test_optional_skipped_research_does_not_block_drafting():
    from app.schemas.agent import AgentResult
    from app.schemas.execution import ExecutionContext, ExecutionMode
    from app.schemas.routing import RouteDecision
    from test_drafting_agent import FakeProvider, draft_payload, document_output, model_response

    context = ExecutionContext(
        task_id="optional-skip",
        task_text="Prepare a report from the supplied documents.",
        route=RouteDecision(
            agents=[AgentName.DOCUMENT, AgentName.RESEARCH, AgentName.DRAFTING],
            reasoning="Synthetic optional research route",
            router_version="router-v0.4",
        ),
        execution_mode=ExecutionMode.EXECUTABLE_NOW,
        agent_outputs={AgentName.DOCUMENT: document_output()},
    )

    class DocumentOnly:
        name = AgentName.DOCUMENT

        def execute(self, _context):
            return AgentResult(
                agent=self.name, status=AgentStatus.SUCCESS,
                output=document_output(), metadata={},
            )

    class OptionalResearch:
        name = AgentName.RESEARCH

        def execute(self, _context):
            return AgentResult(
                agent=self.name, status=AgentStatus.SKIPPED,
                error="The supplied records are sufficient for this task.",
                metadata={"reason": "research_not_needed"},
            )

    provider = FakeProvider(model_response(draft_payload()))
    result = Orchestrator({
        AgentName.DOCUMENT: DocumentOnly(),
        AgentName.RESEARCH: OptionalResearch(),
        AgentName.DRAFTING: DraftingAgent(provider),
    }).execute(context)

    assert result.status == OrchestrationStatus.SUCCESS
    assert result.agent_results[1].status == AgentStatus.SKIPPED
    assert context.agent_outputs[AgentName.DOCUMENT]
    assert AgentName.RESEARCH not in context.agent_outputs
    assert len(provider.calls) == 1
    assert result.final_output is not None
    assert any("Research was skipped" in warning for warning in result.warnings)


def test_unexpected_drafting_exception_preserves_validated_document_work():
    from app.schemas.agent import AgentResult
    from app.schemas.execution import ExecutionContext, ExecutionMode
    from app.schemas.routing import RouteDecision

    context = ExecutionContext(
        task_id="forced-drafting-exception",
        task_text="Prepare a report from the supplied document.",
        route=RouteDecision(
            agents=[AgentName.DOCUMENT, AgentName.DRAFTING],
            reasoning="Synthetic forced exception route",
            router_version="router-v0.4",
        ),
        execution_mode=ExecutionMode.EXECUTABLE_NOW,
    )

    class DocumentOnly:
        name = AgentName.DOCUMENT

        def execute(self, _context):
            return AgentResult(
                agent=self.name, status=AgentStatus.SUCCESS,
                output=document_output(), metadata={},
            )

    class ExplodingDrafting:
        name = AgentName.DRAFTING

        def execute(self, _context):
            raise RuntimeError("synthetic internal exception")

    result = Orchestrator({
        AgentName.DOCUMENT: DocumentOnly(),
        AgentName.DRAFTING: ExplodingDrafting(),
    }).execute(context)

    assert result.status == OrchestrationStatus.ERROR
    assert result.agent_results[0].status == AgentStatus.SUCCESS
    assert result.agent_results[0].output is not None
    assert result.agent_results[1].status == AgentStatus.ERROR
    assert result.agent_results[1].metadata["reason"] == "unexpected_exception"
    payload = {
        "orchestration_status": "error",
        "errors": [{
            "stage": "drafting", "code": "drafting_internal_error",
            "message": "An unexpected internal error stopped Drafting.",
            "next_step": "Retry.", "diagnostic_id": "drafting-synthetic",
        }],
        "agent_results": [
            {
                "agent": item.agent.value, "status": item.status.value,
                "output": item.output, "error": item.error,
                "warnings": item.warnings, "metadata": item.metadata,
            }
            for item in result.agent_results
        ],
    }
    assert assess("Prepare a report from the supplied document.", payload)["status"] == "partial"
