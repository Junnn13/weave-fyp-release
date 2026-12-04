"""Production integration for the frozen Router v0.4 capability judge."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Protocol

from app.llm.base import LLMProvider
from app.routing.router_v04_experimental import (
    JUDGE_SYSTEM_PROMPT,
    CapabilityJudgeResult,
    capability_route_decision,
    judge_user_prompt,
)
from app.schemas.classification import ClassificationResult
from app.schemas.routing import RouteDecision


ROUTER_VERSION = "router-v0.4"


class CapabilityJudge(Protocol):
    """Boundary used by the production router and replaced by fakes in tests."""

    def judge(
        self, task_text: str, saved_tribe: Mapping[str, str]
    ) -> CapabilityJudgeResult: ...


@dataclass(frozen=True)
class ProviderCapabilityJudge:
    """Run the frozen v0.4 judge through Weave's provider-neutral interface."""

    provider: LLMProvider

    def judge(
        self, task_text: str, saved_tribe: Mapping[str, str]
    ) -> CapabilityJudgeResult:
        response = self.provider.complete_json(
            system_prompt=JUDGE_SYSTEM_PROMPT,
            user_prompt=judge_user_prompt(task_text, saved_tribe),
        )
        return CapabilityJudgeResult.model_validate_json(response.content)


def _classification_context(labels: ClassificationResult) -> dict[str, str]:
    return {name: value.value for name, value in labels.model_dump().items()}


def _reasoning(judgment: CapabilityJudgeResult) -> str:
    return "; ".join(
        (
            f"needs_document={str(judgment.needs_document).lower()}: "
            f"{judgment.document_reason}",
            f"needs_research={str(judgment.needs_research).lower()}: "
            f"{judgment.research_reason}",
            f"needs_drafting={str(judgment.needs_drafting).lower()}: "
            f"{judgment.drafting_reason}",
            "unsupported_side_effect_requested="
            f"{str(judgment.unsupported_side_effect_requested).lower()}",
        )
    )


def route_v04(
    task_text: str,
    labels: ClassificationResult,
    capability_judge: CapabilityJudge,
) -> RouteDecision:
    """Select the canonical capability path using the frozen v0.4 judgment."""

    judgment = capability_judge.judge(task_text, _classification_context(labels))
    decision = capability_route_decision(
        judgment.needs_document,
        judgment.needs_research,
        judgment.needs_drafting,
        reasoning=_reasoning(judgment),
    )
    return decision.model_copy(update={"router_version": ROUTER_VERSION})
