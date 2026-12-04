from enum import StrEnum

from pydantic import BaseModel


class AgentName(StrEnum):
    RESEARCH = "research"
    DOCUMENT = "document"
    DRAFTING = "drafting"


class RouteDecision(BaseModel):
    """Canonical deterministic routing contract."""

    agents: list[AgentName]
    reasoning: str
    router_version: str | None = None
