"""Common contract implemented by every Weave capability agent."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from app.schemas.agent import AgentResult
from app.schemas.execution import ExecutionContext
from app.schemas.routing import AgentName


@runtime_checkable
class Agent(Protocol):
    """A stable capability identity with one task-scoped execution method."""

    @property
    def name(self) -> AgentName: ...

    def execute(self, context: ExecutionContext) -> AgentResult: ...
