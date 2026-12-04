import itertools
import json

from app.llm.base import LLMProvider, LLMResponse, LLMUsage
from app.main import DEFAULT_ROUTER_VERSION, route_task
from app.routing import DEFAULT_ROUTER
from app.routing.router import route_task as route_v021
from app.routing.router_v03 import route_v03
from app.routing.router_v04 import ROUTER_VERSION, route_v04
from app.routing.router_v04_experimental import (
    JUDGE_SYSTEM_PROMPT,
    CapabilityJudgeResult,
)
from app.schemas.classification import (
    Beneficiary,
    ClassificationResult,
    ExecutionComplexity,
    InformationDependency,
    Recurrence,
    Trigger,
)
from app.schemas.routing import RouteDecision


def labels() -> ClassificationResult:
    return ClassificationResult(
        trigger=Trigger.INTERNAL,
        recurrence=Recurrence.ONE_TIME,
        information_dependency=InformationDependency.INTERNAL_ONLY,
        beneficiary=Beneficiary.INTERNAL,
        execution_complexity=ExecutionComplexity.ATOMIC,
    )


class FixedJudge:
    def __init__(
        self,
        needs_document: bool,
        needs_research: bool,
        needs_drafting: bool,
        *,
        unsupported: bool = False,
    ) -> None:
        self.result = CapabilityJudgeResult(
            needs_document=needs_document,
            needs_research=needs_research,
            needs_drafting=needs_drafting,
            unsupported_side_effect_requested=unsupported,
            document_reason="synthetic document reason",
            research_reason="synthetic research reason",
            drafting_reason="synthetic drafting reason",
        )

    def judge(self, task_text, saved_tribe):
        assert task_text
        assert saved_tribe["information_dependency"] == "internal_only"
        return self.result


class FakeProvider(LLMProvider):
    def __init__(self, result: CapabilityJudgeResult) -> None:
        self.result = result
        self.calls = []

    def complete_json(self, *, system_prompt: str, user_prompt: str) -> LLMResponse:
        self.calls.append((system_prompt, user_prompt))
        return LLMResponse(
            content=self.result.model_dump_json(),
            model="synthetic-provider",
            usage=LLMUsage(),
        )


def test_default_router_version_is_v04_and_v041_is_not_selected() -> None:
    assert DEFAULT_ROUTER_VERSION == ROUTER_VERSION == "router-v0.4"
    assert DEFAULT_ROUTER is route_v04


def test_all_eight_routes_are_representable_in_canonical_order() -> None:
    expected_order = ("document", "research", "drafting")
    represented = set()
    for choices in itertools.product((False, True), repeat=3):
        decision = route_v04("Synthetic routing task", labels(), FixedJudge(*choices))
        route = tuple(agent.value for agent in decision.agents)
        represented.add(route)
        assert route == tuple(agent for agent, active in zip(expected_order, choices) if active)
        assert decision.router_version == "router-v0.4"
    assert len(represented) == 8


def test_unsupported_side_effect_does_not_create_fake_agents() -> None:
    decision = route_v04(
        "Update a synthetic system record.",
        labels(),
        FixedJudge(False, False, False, unsupported=True),
    )
    assert decision.agents == []
    assert "unsupported_side_effect_requested=true" in decision.reasoning


def test_existing_route_decision_payload_remains_valid() -> None:
    legacy = RouteDecision.model_validate({"agents": ["research"], "reasoning": "lookup"})
    assert [agent.value for agent in legacy.agents] == ["research"]
    assert legacy.router_version is None


def test_historical_v021_and_v03_remain_explicitly_usable() -> None:
    assert route_v021("Review the attached file.", labels()).agents
    assert route_v03("Review the attached file.", labels()).agents


def test_application_service_delegates_to_v04_with_frozen_prompt() -> None:
    judgment = CapabilityJudgeResult(
        needs_document=False,
        needs_research=True,
        needs_drafting=True,
        unsupported_side_effect_requested=False,
        document_reason="no source",
        research_reason="public lookup",
        drafting_reason="written artifact",
    )
    provider = FakeProvider(judgment)
    decision = route_task(
        "Research a synthetic topic and draft a note.", labels(), provider=provider
    )

    assert [agent.value for agent in decision.agents] == ["research", "drafting"]
    assert decision.router_version == "router-v0.4"
    assert len(provider.calls) == 1
    system_prompt, user_prompt = provider.calls[0]
    assert system_prompt is JUDGE_SYSTEM_PROMPT
    assert "Research a synthetic topic and draft a note." in user_prompt
    saved_context = json.loads(
        user_prompt.split("secondary context only; do not reclassify):\n", 1)[1]
    )
    assert saved_context["information_dependency"] == "internal_only"
