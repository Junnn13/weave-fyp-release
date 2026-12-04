"""P6.5.2 Research output-capacity and structured-response regressions."""
from __future__ import annotations

import json

import httpx
import pytest

from app.agents.drafting import DraftingAgent
from app.agents.drafting_reasoning import DEFAULT_DRAFTING_MAX_OUTPUT_TOKENS
from app.agents.document_reasoning import DEFAULT_REASONING_MAX_OUTPUT_TOKENS
from app.agents.research import ResearchAgent
from app.agents.research_reasoning import (
    DEFAULT_RESEARCH_MAX_OUTPUT_TOKENS,
    DEFAULT_RESEARCH_REASONING_MAX_OUTPUT_TOKENS,
    RESEARCH_TRUNCATION_RETRY_MAX_OUTPUT_TOKENS,
    ResearchModel,
    ResearchModelError,
)
from app.llm.base import LLMResponse, LLMUsage
from app.llm.deepseek import DeepSeekConfig, DeepSeekProvider
from app.orchestration import Orchestrator
from app.schemas.agent import AgentResult, AgentStatus
from app.schemas.research import ResearchOutput
from app.schemas.routing import AgentName
from app.schemas.task import ExecutionErrorCode
from app.services.task_storage import _safe_agent_metadata
from test_drafting_agent import FakeProvider, draft_payload, model_response
from test_execution_service import registry, request, service_for
from test_research_agent import (
    FakeFetch,
    FakeLLM,
    FakeSearch,
    context,
    fetched,
    llm_response,
    make_agent,
    plan_payload,
    reasoning_payload,
    search_result,
)
from test_research_evidence_contract import (
    document,
    prepared,
    sources,
    web_evidence,
)


def _truncated(*, completion_tokens: int = 6000) -> LLMResponse:
    return LLMResponse(
        content=json.dumps(reasoning_payload()),
        model="synthetic-deepseek",
        usage=LLMUsage(
            prompt_tokens=100,
            completion_tokens=completion_tokens,
            total_tokens=100 + completion_tokens,
        ),
        finish_reason="length",
    )


def _research_agent_with_retry(first_llm: FakeLLM, retry_llm: FakeLLM) -> ResearchAgent:
    planner = FakeLLM(llm_response(plan_payload()))
    return ResearchAgent(
        planner,
        FakeSearch({plan_payload()["search_queries"][0]: [search_result()]}),
        FakeFetch({search_result().url: fetched()}),
        reasoning_llm_provider=first_llm,
        reasoning_retry_llm_provider=retry_llm,
        max_model_attempts=2,
    )


def test_research_budgets_are_stage_specific_and_retry_is_higher() -> None:
    assert DEFAULT_RESEARCH_MAX_OUTPUT_TOKENS == 1_500
    assert DEFAULT_RESEARCH_REASONING_MAX_OUTPUT_TOKENS == 6_000
    assert RESEARCH_TRUNCATION_RETRY_MAX_OUTPUT_TOKENS == 8_000
    # P6.5 fixes remain untouched by this milestone.
    assert DEFAULT_REASONING_MAX_OUTPUT_TOKENS == 6_000
    assert DEFAULT_DRAFTING_MAX_OUTPUT_TOKENS == 6_000


def test_truncated_synthesis_uses_exactly_one_8000_token_retry() -> None:
    first = FakeLLM(_truncated())
    retry = FakeLLM(llm_response(reasoning_payload()))
    model = ResearchModel(
        FakeLLM(),
        max_attempts=2,
        reasoning_provider=first,
        truncation_retry_provider=retry,
    )

    call = model.reason(prepared(), sources())

    assert call.attempts == 2
    assert call.truncation_retry_used is True
    assert call.output_budget == 8_000
    assert len(first.calls) == 1
    assert len(retry.calls) == 1
    assert "larger output budget" in retry.calls[0][1]


def test_exhausted_truncation_diagnostics_retain_budgets_and_finish_reasons() -> None:
    first = FakeLLM(_truncated())
    retry = FakeLLM(_truncated(completion_tokens=8000))
    model = ResearchModel(
        FakeLLM(),
        max_attempts=2,
        reasoning_provider=first,
        truncation_retry_provider=retry,
    )

    with pytest.raises(ResearchModelError) as caught:
        model.reason(prepared(), sources())

    diagnostics = caught.value.attempt_diagnostics
    assert [item["output_budget"] for item in diagnostics] == [6_000, 8_000]
    assert [item["finish_reason"] for item in diagnostics] == ["length", "length"]
    assert [item["completion_tokens"] for item in diagnostics] == [6000, 8000]
    assert [item["prompt_tokens"] for item in diagnostics] == [100, 100]
    assert [item["total_tokens"] for item in diagnostics] == [6100, 8100]


def test_schema_failure_stays_at_normal_budget_without_budget_escalation() -> None:
    bad = reasoning_payload()
    del bad["summary"]
    provider = FakeLLM(llm_response(bad), llm_response(reasoning_payload()))
    model = ResearchModel(provider, max_attempts=2, reasoning_provider=provider)

    call = model.reason(prepared(), sources())

    assert call.attempts == 2
    assert call.truncation_retry_used is False
    assert call.output_budget == 6_000
    assert len(provider.calls) == 2


def test_control_character_json_is_repaired_without_changing_content() -> None:
    payload = reasoning_payload(summary="Line one\nLine two")
    raw = json.dumps(payload, ensure_ascii=False).replace("\\n", "\n")
    model = ResearchModel(
        FakeLLM(), max_attempts=1, reasoning_provider=FakeLLM(llm_response(raw))
    )

    call = model.reason(prepared(), sources())

    assert call.repair == "json_control_character_repaired"
    assert call.value.summary == "Line one\nLine two"


@pytest.mark.parametrize(
    "payload,finish,category",
    [
        ('{"summary":', "stop", "json_parse_failure"),
        (reasoning_payload(), "length", "completion_truncated"),
    ],
)
def test_malformed_or_truncated_output_is_never_accepted(payload, finish, category) -> None:
    response = LLMResponse(
        content=payload if isinstance(payload, str) else json.dumps(payload),
        model="synthetic-deepseek",
        usage=LLMUsage(prompt_tokens=20, completion_tokens=10, total_tokens=30),
        finish_reason=finish,
    )
    with pytest.raises(ResearchModelError) as caught:
        ResearchModel(
            FakeLLM(),
            max_attempts=1,
            reasoning_provider=FakeLLM(response),
        ).reason(prepared(), sources())
    assert caught.value.attempt_diagnostics[0]["category"] == category


def test_missing_source_url_is_schema_validation_failure() -> None:
    evidence = web_evidence()
    del evidence["url"]
    with pytest.raises(ResearchModelError) as caught:
        ResearchModel(
            FakeLLM(),
            max_attempts=1,
            reasoning_provider=FakeLLM(
                llm_response(reasoning_payload(evidence=[evidence]))
            ),
        ).reason(prepared(), sources())
    assert caught.value.attempt_diagnostics[0]["category"] == "schema_validation_failure"


def test_fabricated_evidence_reference_is_rejected() -> None:
    evidence = web_evidence(source_id="web-999")
    with pytest.raises(ResearchModelError) as caught:
        ResearchModel(
            FakeLLM(),
            max_attempts=1,
            reasoning_provider=FakeLLM(
                llm_response(reasoning_payload(evidence=[evidence]))
            ),
        ).reason(prepared(), sources())
    assert caught.value.attempt_diagnostics[0]["category"] == "provenance_validation_failure"
    assert caught.value.attempt_diagnostics[0]["provenance_category"] == "source_id_mismatch"


def test_duplicate_evidence_ids_remain_bound_to_the_exact_source() -> None:
    first = web_evidence(fact="The rule requires review.")
    second = web_evidence(fact="The rule also requires records.")
    model = ResearchModel(
        FakeLLM(),
        max_attempts=1,
        reasoning_provider=FakeLLM(
            llm_response(reasoning_payload(evidence=[first, second]))
        ),
    )

    call = model.reason(prepared(), sources())

    assert [item.source_id for item in call.value.evidence] == ["web-1", "web-1"]
    assert [item.fact for item in call.value.evidence] == [
        "The rule requires review.",
        "The rule also requires records.",
    ]


def test_empty_evidence_is_valid_when_no_external_finding_is_claimed() -> None:
    model = ResearchModel(
        FakeLLM(),
        max_attempts=1,
        reasoning_provider=FakeLLM(llm_response(reasoning_payload())),
    )
    call = model.reason(prepared(), sources())
    assert call.value.evidence == []
    assert call.value.findings == []


def test_agent_success_records_truncation_retry_and_full_usage() -> None:
    first = FakeLLM(_truncated())
    retry = FakeLLM(
        LLMResponse(
            content=json.dumps(reasoning_payload()),
            model="synthetic-deepseek",
            usage=LLMUsage(prompt_tokens=120, completion_tokens=400, total_tokens=520),
            finish_reason="stop",
        )
    )
    result = _research_agent_with_retry(first, retry).execute(context())

    assert result.status == AgentStatus.SUCCESS
    metadata = ResearchOutput.model_validate_json(result.output).metadata
    assert metadata.reasoning_attempts == 2
    assert metadata.truncation_retry_used is True
    assert metadata.reasoning_output_budget == 8_000
    assert metadata.reasoning_retry_output_budget == 8_000
    assert metadata.reasoning_prompt_tokens == 220
    assert metadata.reasoning_completion_tokens == 6_400
    assert metadata.reasoning_total_tokens == 6_620
    assert metadata.response_repair is None
    assert metadata.reasoning_attempts_detail == [
        {
            "attempt": 1,
            "output_budget": 6_000,
            "finish_reason": "length",
            "prompt_tokens": 100,
            "completion_tokens": 6_000,
            "total_tokens": 6_100,
            "category": "completion_truncated",
        },
        {
            "attempt": 2,
            "output_budget": 8_000,
            "finish_reason": "stop",
            "prompt_tokens": 120,
            "completion_tokens": 400,
            "total_tokens": 520,
        },
    ]


def test_agent_failure_records_per_attempt_usage_and_budget_escalation() -> None:
    first = FakeLLM(_truncated())
    retry = FakeLLM(_truncated(completion_tokens=8000))
    result = _research_agent_with_retry(first, retry).execute(context())

    assert result.status == AgentStatus.ERROR
    metadata = result.metadata
    assert metadata["validation_category"] == "completion_truncated"
    assert metadata["attempts"] == 2
    assert metadata["reasoning_prompt_tokens"] == 200
    assert metadata["reasoning_completion_tokens"] == 14_000
    assert metadata["reasoning_total_tokens"] == 14_200
    assert metadata["reasoning_output_budget"] == 6_000
    assert metadata["reasoning_retry_output_budget"] == 8_000
    assert [item["output_budget"] for item in metadata["attempt_diagnostics"]] == [
        6_000,
        8_000,
    ]


def test_long_valid_research_reaches_real_drafting_without_context_failure() -> None:
    findings = [
        {
            "statement": f"Retrieved rule finding {index}: " + "x" * 160,
            "supporting_source_ids": ["web-1"],
            "basis": "source_fact",
            "confidence": "medium",
        }
        for index in range(40)
    ]
    evidence = [
        {
            "source_id": "web-1",
            "title": "Official Rule",
            "url": search_result().url,
            "locator": None,
            "fact": f"Retrieved evidence fact {index}: " + "y" * 160,
            "basis": "source_fact",
        }
        for index in range(40)
    ]
    payload = reasoning_payload(
        summary="Synthetic long research summary. " * 200,
        findings=findings,
        evidence=evidence,
    )
    assert len(json.dumps(payload)) > 20_000
    llm = FakeLLM(
        llm_response(plan_payload()),
        LLMResponse(
            content=json.dumps(payload),
            model="synthetic-deepseek",
            usage=LLMUsage(prompt_tokens=20_000, completion_tokens=4_200, total_tokens=24_200),
            finish_reason="stop",
        ),
    )
    draft = FakeProvider(model_response(draft_payload()))
    execution = context(route=(AgentName.RESEARCH, AgentName.DRAFTING))
    execution.agent_outputs[AgentName.DOCUMENT] = document()

    result = Orchestrator(
        {
            AgentName.RESEARCH: make_agent(llm),
            AgentName.DRAFTING: DraftingAgent(draft),
        }
    ).execute(execution)

    assert result.status.value == "success"
    assert len(draft.calls) == 1
    research_output = ResearchOutput.model_validate_json(
        execution.agent_outputs[AgentName.RESEARCH]
    )
    assert len(research_output.findings) == 40
    assert len(research_output.evidence) == 40
    assert research_output.metadata.reasoning_completion_tokens == 4_200


@pytest.mark.parametrize(
    "category,expected",
    [
        ("completion_truncated", ExecutionErrorCode.RESEARCH_OUTPUT_LIMIT_EXCEEDED),
        ("json_parse_failure", ExecutionErrorCode.RESEARCH_JSON_PARSE_FAILED),
        ("schema_validation_failure", ExecutionErrorCode.RESEARCH_SCHEMA_VALIDATION_FAILED),
        ("provenance_validation_failure", ExecutionErrorCode.RESEARCH_EVIDENCE_VALIDATION_FAILED),
        ("unexpected_category", ExecutionErrorCode.RESEARCH_INVALID_MODEL_RESPONSE),
    ],
)
def test_execution_service_maps_research_validation_categories(category, expected) -> None:
    class ResearchFailure:
        name = AgentName.RESEARCH

        def execute(self, _context):
            return AgentResult(
                agent=self.name,
                status=AgentStatus.ERROR,
                error="Research evidence reasoning failed",
                metadata={
                    "reason": "reasoning_invalid_model_response",
                    "validation_category": category,
                    "attempts": 2,
                },
            )

    execution, _, _ = service_for(
        (AgentName.RESEARCH,), agents={AgentName.RESEARCH: ResearchFailure()}
    )
    result = execution.execute_task(request())
    assert result.errors[0].code == expected
    assert result.errors[0].diagnostic_id.startswith("research-")


def test_research_failure_preserves_document_result_and_blocks_drafting() -> None:
    calls: list[AgentName] = []
    agents = registry(calls)
    agents[AgentName.RESEARCH].status = AgentStatus.ERROR
    agents[AgentName.RESEARCH].error = "Research evidence reasoning failed"
    execution, _, _ = service_for(tuple(AgentName), agents=agents)

    result = execution.execute_task(request())

    assert result.agent_results[0].status == AgentStatus.SUCCESS
    assert result.agent_results[0].output == "document-output"
    assert result.agent_results[1].status == AgentStatus.ERROR
    assert result.agent_results[2].status == AgentStatus.BLOCKED
    assert result.final_output is None
    assert calls == [AgentName.DOCUMENT, AgentName.RESEARCH]


def test_safe_metadata_retains_numeric_diagnostics_but_not_provider_bodies() -> None:
    safe = _safe_agent_metadata(
        {
            "reason": "reasoning_invalid_model_response",
            "validation_category": "completion_truncated",
            "planner_total_tokens": 6_430,
            "reasoning_total_tokens": 21_000,
            "reasoning_output_budget": 8_000,
            "reasoning_retry_output_budget": 8_000,
            "truncation_retry_used": True,
            "raw_response": "SECRET",
            "api_key": "SECRET",
            "attempt_diagnostics": [
                {
                    "attempt": 1,
                    "category": "completion_truncated",
                    "finish_reason": "length",
                    "prompt_tokens": 100,
                    "completion_tokens": 6_000,
                    "total_tokens": 6_100,
                    "output_budget": 6_000,
                    "raw_response": "SECRET",
                }
            ],
        }
    )
    assert safe["planner_total_tokens"] == 6_430
    assert safe["reasoning_total_tokens"] == 21_000
    assert safe["attempt_diagnostics"][0] == {
        "attempt": 1,
        "category": "completion_truncated",
        "finish_reason": "length",
        "prompt_tokens": 100,
        "completion_tokens": 6_000,
        "total_tokens": 6_100,
        "output_budget": 6_000,
        "field": None,
        "provenance_category": None,
        "provider_category": None,
    }
    assert "raw_response" not in safe
    assert "api_key" not in safe


def test_provider_timeout_is_classified_without_retaining_exception_text() -> None:
    timeout = httpx.ReadTimeout(
        "synthetic transport detail", request=httpx.Request("POST", "https://api.deepseek.com")
    )
    model = ResearchModel(
        FakeLLM(), max_attempts=1, reasoning_provider=FakeLLM(timeout)
    )
    with pytest.raises(ResearchModelError) as caught:
        model.reason(prepared(), sources())
    diagnostic = caught.value.attempt_diagnostics[0]
    assert diagnostic["category"] == "provider_failure"
    assert diagnostic["provider_category"] == "provider_timeout"
    assert "synthetic transport detail" not in json.dumps(diagnostic)


@pytest.mark.parametrize(
    "reason,expected",
    [
        ("planner_provider_timeout", ExecutionErrorCode.RESEARCH_PROVIDER_TIMEOUT),
        ("reasoning_provider_timeout", ExecutionErrorCode.RESEARCH_PROVIDER_TIMEOUT),
        ("planner_provider_rate_limit", ExecutionErrorCode.RESEARCH_PROVIDER_RATE_LIMIT),
        ("reasoning_provider_authentication", ExecutionErrorCode.RESEARCH_PROVIDER_AUTHENTICATION),
    ],
)
def test_execution_service_maps_provider_failures_specifically(reason, expected) -> None:
    class ResearchFailure:
        name = AgentName.RESEARCH

        def execute(self, _context):
            return AgentResult(
                agent=self.name,
                status=AgentStatus.ERROR,
                error="Research provider failed",
                metadata={"reason": reason, "attempts": 1},
            )

    execution, _, _ = service_for(
        (AgentName.RESEARCH,), agents={AgentName.RESEARCH: ResearchFailure()}
    )
    result = execution.execute_task(request())
    assert result.errors[0].code == expected


def test_execution_service_maps_provider_timeout_specifically() -> None:
    class ResearchFailure:
        name = AgentName.RESEARCH

        def execute(self, _context):
            return AgentResult(
                agent=self.name,
                status=AgentStatus.ERROR,
                error="Research evidence reasoning failed",
                metadata={
                    "reason": "reasoning_provider_timeout",
                    "attempts": 2,
                    "validation_category": "provider_failure",
                    "provider_category": "provider_timeout",
                },
            )

    execution, _, _ = service_for(
        (AgentName.RESEARCH,), agents={AgentName.RESEARCH: ResearchFailure()}
    )
    result = execution.execute_task(request())
    assert result.errors[0].code == ExecutionErrorCode.RESEARCH_PROVIDER_TIMEOUT
    assert result.errors[0].retryable is True


def test_deepseek_request_payload_accepts_8000_output_tokens() -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12},
            },
        )

    provider = DeepSeekProvider(
        DeepSeekConfig(api_key="test-key", max_tokens=8_000),
        httpx.Client(transport=httpx.MockTransport(handler)),
    )
    provider.complete_json(system_prompt="system", user_prompt="user")
    assert json.loads(captured[0].content)["max_tokens"] == 8_000
