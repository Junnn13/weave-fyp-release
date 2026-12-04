"""Application routing service entry point.

HTTP endpoint wiring remains deferred, but application callers route through
the selected production router here.
"""
from __future__ import annotations

from app.llm.base import LLMProvider
from app.llm.deepseek import DeepSeekConfig, DeepSeekProvider
from app.routing import DEFAULT_ROUTER, DEFAULT_ROUTER_VERSION
from app.routing.router_v04 import ProviderCapabilityJudge
from app.schemas.classification import ClassificationResult
from app.schemas.routing import RouteDecision


def route_task(
    task_text: str,
    labels: ClassificationResult,
    *,
    provider: LLMProvider | None = None,
) -> RouteDecision:
    """Route through v0.4, lazily creating the configured production provider."""

    selected_provider = provider or DeepSeekProvider(DeepSeekConfig.from_env())
    return DEFAULT_ROUTER(
        task_text,
        labels,
        ProviderCapabilityJudge(selected_provider),
    )
