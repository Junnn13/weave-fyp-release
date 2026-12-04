from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass(frozen=True)
class LLMUsage:
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None


@dataclass(frozen=True)
class LLMResponse:
    content: str
    model: str
    usage: LLMUsage
    request_id: str | None = None
    finish_reason: str | None = None


class LLMProvider(ABC):
    """Provider-neutral JSON completion interface used by Weave."""

    @abstractmethod
    def complete_json(self, *, system_prompt: str, user_prompt: str) -> LLMResponse:
        raise NotImplementedError
