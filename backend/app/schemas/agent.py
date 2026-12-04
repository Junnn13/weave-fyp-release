from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field

from .routing import AgentName


class AgentStatus(StrEnum):
    SUCCESS = "success"
    SKIPPED = "skipped"
    BLOCKED = "blocked"
    ERROR = "error"


class AgentResult(BaseModel):
    """Canonical result returned by a Weave agent."""

    agent: AgentName
    status: AgentStatus
    output: str | None = None
    error: str | None = None
    warnings: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    duration_ms: float | None = Field(default=None, ge=0)
