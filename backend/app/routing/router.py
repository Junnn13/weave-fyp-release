from __future__ import annotations

from app.routing.capability_signals import detect_text_capability_signals
from app.schemas.classification import ClassificationResult, InformationDependency
from app.schemas.routing import AgentName, RouteDecision


def route_task(task_text: str, labels: ClassificationResult) -> RouteDecision:
    """Apply deterministic, TRIBE-informed Routing Rules v0.2."""

    signals = detect_text_capability_signals(task_text)
    needs_document = signals.internal_source or (
        labels.information_dependency
        in (InformationDependency.INTERNAL_ONLY, InformationDependency.HYBRID)
        and signals.information_consumption
    )
    needs_research = signals.public_lookup
    needs_drafting = signals.written_output

    agents: list[AgentName] = []
    reasons: list[str] = []
    if needs_document:
        agents.append(AgentName.DOCUMENT)
        reasons.append("internal/provided information required")
    if needs_research:
        agents.append(AgentName.RESEARCH)
        reasons.append("public/external lookup required")
    if needs_drafting:
        agents.append(AgentName.DRAFTING)
        reasons.append("written output required")

    if signals.unsupported_execution_actions:
        actions = ", ".join(signals.unsupported_execution_actions)
        if not agents:
            reasons.append("task primarily requires unsupported execution actions")
        reasons.append(f"unsupported execution actions detected: {actions}")

    return RouteDecision(
        agents=agents,
        reasoning="; ".join(reasons) if reasons else "no supported cognitive capability detected",
    )
