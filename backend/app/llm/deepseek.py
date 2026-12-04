from __future__ import annotations

import os
from dataclasses import dataclass

import httpx

from app.llm.base import LLMProvider, LLMResponse, LLMUsage


@dataclass(frozen=True)
class DeepSeekConfig:
    api_key: str
    base_url: str = "https://api.deepseek.com"
    model: str = "deepseek-flash"
    timeout_seconds: float = 60.0
    max_tokens: int = 512
    reasoning_effort: str = "low"

    @classmethod
    def from_env(cls) -> "DeepSeekConfig":
        api_key = os.getenv("DEEPSEEK_API_KEY", "").strip()
        if not api_key:
            raise ValueError("DEEPSEEK_API_KEY is required for live DeepSeek calls.")
        return cls(
            api_key=api_key,
            base_url=os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com").rstrip("/"),
            model=os.getenv("DEEPSEEK_MODEL", "deepseek-flash"),
            timeout_seconds=float(os.getenv("DEEPSEEK_TIMEOUT_SECONDS", "60")),
            max_tokens=int(os.getenv("DEEPSEEK_MAX_TOKENS", "512")),
            reasoning_effort=os.getenv("DEEPSEEK_REASONING_EFFORT", "low"),
        )


class DeepSeekProvider(LLMProvider):
    """DeepSeek implementation behind Weave's provider-neutral LLM interface."""

    def __init__(self, config: DeepSeekConfig, client: httpx.Client | None = None) -> None:
        self.config = config
        self._client = client

    def complete_json(self, *, system_prompt: str, user_prompt: str) -> LLMResponse:
        payload = {
            "model": self.config.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "response_format": {"type": "json_object"},
            "max_tokens": self.config.max_tokens,
            "reasoning_effort": self.config.reasoning_effort,
        }
        headers = {
            "Authorization": f"Bearer {self.config.api_key}",
            "Content-Type": "application/json",
        }

        if self._client is not None:
            response = self._client.post(
                f"{self.config.base_url}/chat/completions",
                headers=headers,
                json=payload,
            )
        else:
            with httpx.Client(timeout=self.config.timeout_seconds) as client:
                response = client.post(
                    f"{self.config.base_url}/chat/completions",
                    headers=headers,
                    json=payload,
                )

        response.raise_for_status()
        body = response.json()
        choices = body.get("choices") or []
        if not choices:
            raise ValueError("DeepSeek returned no choices.")
        content = ((choices[0].get("message") or {}).get("content") or "").strip()
        if not content:
            raise ValueError("DeepSeek returned empty JSON content.")

        usage_raw = body.get("usage") or {}
        usage = LLMUsage(
            prompt_tokens=usage_raw.get("prompt_tokens"),
            completion_tokens=usage_raw.get("completion_tokens"),
            total_tokens=usage_raw.get("total_tokens"),
        )
        return LLMResponse(
            content=content,
            model=body.get("model") or self.config.model,
            usage=usage,
            request_id=body.get("id"),
            finish_reason=choices[0].get("finish_reason"),
        )
