"""Grounded human-review Drafting agent."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace

from app.agents.grounding_warnings import introduced_gender_warning
from app.agents.warning_compaction import compact_warning_messages
from app.agents.drafting_reasoning import (
    DEFAULT_DRAFTING_CONTEXT_CHARACTERS,
    DEFAULT_DRAFTING_MAX_ATTEMPTS,
    DEFAULT_DRAFTING_MAX_OUTPUT_TOKENS,
    DRAFTING_PROMPT_SHA256,
    DRAFTING_PROMPT_VERSION,
    DraftingContextError,
    DraftingModel,
    DraftingModelError,
    prepare_drafting_context,
)
from app.llm.base import LLMProvider
from app.llm.deepseek import DeepSeekConfig, DeepSeekProvider
from app.schemas.agent import AgentResult, AgentStatus
from app.schemas.drafting import DraftingMetadata, DraftingOutput
from app.schemas.execution import ExecutionContext, ExecutionMode
from app.schemas.routing import AgentName


class DraftingAgent:
    name = AgentName.DRAFTING

    def __init__(
        self,
        provider: LLMProvider | None,
        *,
        max_model_attempts: int = DEFAULT_DRAFTING_MAX_ATTEMPTS,
        context_characters: int = DEFAULT_DRAFTING_CONTEXT_CHARACTERS,
    ) -> None:
        self._model = (
            DraftingModel(provider, max_model_attempts) if provider is not None else None
        )
        self._context_characters = context_characters

    @classmethod
    def from_env(cls) -> "DraftingAgent":
        try:
            base = DeepSeekConfig.from_env()
        except ValueError:
            provider = None
        else:
            provider = DeepSeekProvider(
                replace(
                    base,
                    max_tokens=DEFAULT_DRAFTING_MAX_OUTPUT_TOKENS,
                    reasoning_effort="none",
                )
            )
        return cls(provider)

    def execute(self, context: ExecutionContext) -> AgentResult:
        if self._model is None:
            return self._failure(
                AgentStatus.BLOCKED,
                "Drafting provider is unavailable",
                "provider_unavailable",
            )

        skipped = {
            item for item in context.metadata.get("skipped_agents", []) if isinstance(item, str)
        }
        missing_upstream = [
            identity.value
            for identity in (AgentName.DOCUMENT, AgentName.RESEARCH)
            if identity in context.route.agents
            and identity not in context.agent_outputs
            and identity.value not in skipped
        ]
        if missing_upstream:
            return self._failure(
                AgentStatus.BLOCKED,
                "Required upstream Drafting context is unavailable",
                "missing_upstream_context",
                {"missing_agents": missing_upstream},
            )

        mode_warnings = []
        if context.execution_mode == ExecutionMode.INTEGRATION_REQUIRED:
            mode_warnings.append(
                "This is a reviewable draft only; unavailable integration or final action remains blocked"
            )
        elif context.execution_mode == ExecutionMode.HUMAN_REQUIRED:
            mode_warnings.append(
                "This is a reviewable draft only; the restricted final action must be performed by a human"
            )

        try:
            prepared = prepare_drafting_context(context, self._context_characters)
        except DraftingContextError:
            return self._failure(
                AgentStatus.ERROR,
                "Drafting context could not be prepared safely",
                "context_preparation_failure",
                warnings=mode_warnings,
            )

        cache_key = "drafting:" + hashlib.sha256(
            (DRAFTING_PROMPT_SHA256 + "\n" + prepared.user_prompt).encode("utf-8")
        ).hexdigest()
        call = context._drafting_cache.get(cache_key)
        if call is None:
            try:
                call = self._model.draft(prepared)
            except DraftingModelError as exc:
                return self._failure(
                    AgentStatus.ERROR,
                    "Drafting model failed",
                    exc.code,
                    exc.metadata(),
                    list(dict.fromkeys([*mode_warnings, *prepared.warnings])),
                )
            context._drafting_cache[cache_key] = call

        combined_warnings = compact_warning_messages(
            list(dict.fromkeys([*mode_warnings, *prepared.warnings, *call.content.warnings])),
            max_unique=90,
        )
        combined_warnings.extend(introduced_gender_warning(
            call.content.model_dump_json(), prepared.user_prompt,
            has_records=bool(
                context.provided_inputs or context.agent_outputs.get(AgentName.DOCUMENT)
            ),
        ))
        # The Drafting contract caps warnings at 100. Compact again after adding
        # the grounding warning so output assembly cannot fail on a warning count.
        combined_warnings = compact_warning_messages(combined_warnings, max_unique=90)
        content = call.content.model_dump(mode="json")
        content["warnings"] = combined_warnings
        response = call.response
        output = DraftingOutput(
            **content,
            metadata=DraftingMetadata(
                prompt_version=DRAFTING_PROMPT_VERSION,
                prompt_sha256=DRAFTING_PROMPT_SHA256,
                model=response.model,
                request_id=response.request_id,
                attempts=call.attempts,
                prompt_tokens=response.usage.prompt_tokens,
                completion_tokens=response.usage.completion_tokens,
                total_tokens=response.usage.total_tokens,
                context_characters=len(prepared.user_prompt),
                context_truncated=prepared.truncated,
                response_repair=call.repair,
            ),
        )
        serialized = json.dumps(
            output.model_dump(mode="json"),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        return AgentResult(
            agent=self.name,
            status=AgentStatus.SUCCESS,
            output=serialized,
            warnings=combined_warnings,
            metadata={
                "output_schema": "DraftingOutput",
                "prompt_version": DRAFTING_PROMPT_VERSION,
                "prompt_sha256": DRAFTING_PROMPT_SHA256,
                "human_review_required": True,
                "external_action_taken": False,
            },
        )

    def _failure(
        self,
        status: AgentStatus,
        error: str,
        reason: str,
        metadata: dict | None = None,
        warnings: list[str] | None = None,
    ) -> AgentResult:
        return AgentResult(
            agent=self.name,
            status=status,
            error=error,
            warnings=warnings or [],
            metadata={"reason": reason, **(metadata or {})},
        )
