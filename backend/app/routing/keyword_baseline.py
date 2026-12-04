from __future__ import annotations

import re

from app.schemas.routing import AgentName, RouteDecision


DOCUMENT_TERMS = re.compile(
    r"\b(file|files|document|documents|record|records|case file|client file|submission|contract|invoice|attachment|spreadsheet|folder|database)\b",
    re.IGNORECASE,
)
DOCUMENT_ACTIONS = re.compile(
    r"\b(check|review|read|extract|find|locate|compare|verify|summari[sz]e|analyse|analyze)\b",
    re.IGNORECASE,
)
PUBLIC_TERMS = re.compile(
    r"\b(latest|current|regulation|regulations|requirement|requirements|guideline|guidelines|law|laws|legislation|standard|standards|authority|website|public|npra|ssm|bnm|lhdn|statute)\b",
    re.IGNORECASE,
)
RESEARCH_ACTIONS = re.compile(
    r"\b(research|search|look up|lookup|check|verify|find|review|compare|investigate)\b",
    re.IGNORECASE,
)
DRAFT_TERMS = re.compile(
    r"\b(draft|write|compose|prepare|create|generate|summari[sz]e|email|letter|report|memo|response|reply|notice|brief|statement)\b",
    re.IGNORECASE,
)


def detect_action_capabilities(task_text: str) -> tuple[bool, bool, bool]:
    """Preserve the original narrow keyword baseline detector."""

    needs_document = bool(DOCUMENT_TERMS.search(task_text) and DOCUMENT_ACTIONS.search(task_text))
    needs_research = bool(PUBLIC_TERMS.search(task_text) and RESEARCH_ACTIONS.search(task_text))
    needs_drafting = bool(DRAFT_TERMS.search(task_text))
    return needs_document, needs_research, needs_drafting


def keyword_route(task_text: str) -> RouteDecision:
    """Naive direct keyword-routing baseline with no TRIBE classification."""

    needs_document, needs_research, needs_drafting = detect_action_capabilities(task_text)
    agents: list[AgentName] = []
    if needs_document:
        agents.append(AgentName.DOCUMENT)
    if needs_research:
        agents.append(AgentName.RESEARCH)
    if needs_drafting:
        agents.append(AgentName.DRAFTING)
    return RouteDecision(
        agents=agents,
        reasoning="direct keyword baseline",
    )
