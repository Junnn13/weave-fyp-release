"""Development-only isolated Drafting specialist for Router v0.5."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.llm.base import LLMProvider
from app.routing.router_v04_experimental import CapabilityJudgeResult, capabilities_to_route


DRAFTING_PROMPT_VERSION = "drafting-specialist-v05-2026-10-13"
DRAFTING_SYSTEM_PROMPT = """You are the Weave Router v0.5 Drafting specialist. Decide Drafting only. Do not decide Document or Research.

Set needs_drafting=true only when successful completion requires composing, rewriting, synthesizing, or substantially transforming content into a meaningful written or communicative deliverable for a human audience.

TRUE includes substantive emails, messages, responses, reports, recommendations with explanation, narrative summaries or analyses, proposals, substantial rewriting/editing, and explanatory prose synthesized from information. Operational verbs such as respond, notify, prepare, summarize, recommend, explain, write, or draft count only when new substantive human-readable content must actually be composed.

FALSE includes factual fields, IDs, links, names, dates, extracted values, structured rows, literal copying, forwarding already-written text, prescribed literal file content, software/code/configuration changes, clicking/sending/publishing an already-supplied artifact, system/account mutations, and purely structured retrieval. Operational action alone is not Drafting.

Generic examples:
- Compose an explanatory recommendation for a manager: true.
- Synthesize findings into a client-facing report: true.
- Return a registration ID and date: false.
- Forward the supplied message unchanged or update a system setting: false.

Return strict JSON with exactly two fields:
{"needs_drafting": boolean, "reason": "one short reason"}
"""
DRAFTING_PROMPT_SHA256 = hashlib.sha256(DRAFTING_SYSTEM_PROMPT.encode()).hexdigest()


class DraftingSpecialistResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    needs_drafting: bool
    reason: str = Field(min_length=1)


@dataclass(frozen=True)
class DraftingJudgeRecord:
    dev_id: str
    task_sha256: str
    reference_drafting: bool
    v04_drafting_prediction: bool
    v05_drafting_prediction: bool | None
    reason: str | None
    attempts: int
    schema_retries: int
    transport_retries: int
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    model: str | None
    success: bool
    error: str | None
    prompt_version: str
    prompt_sha256: str


class CachedDraftingSpecialist:
    """Cache successful judgments and retry only unresolved rows up to three times."""

    def __init__(
        self, provider: LLMProvider, cache_path: Path, max_attempts: int = 3
    ) -> None:
        self.provider = provider
        self.cache_path = cache_path
        self.max_attempts = max_attempts
        self._cache = self._load_successes()

    def _load_successes(self) -> dict[str, DraftingJudgeRecord]:
        if not self.cache_path.exists():
            return {}
        records: dict[str, DraftingJudgeRecord] = {}
        for line in self.cache_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                record = DraftingJudgeRecord(**json.loads(line))
                if record.success:
                    records[record.dev_id] = record
        return records

    def _append(self, record: DraftingJudgeRecord) -> None:
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        with self.cache_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(asdict(record), ensure_ascii=False) + "\n")

    def judge(
        self,
        dev_id: str,
        task_text: str,
        reference_drafting: bool,
        v04_drafting_prediction: bool,
    ) -> DraftingJudgeRecord:
        cached = self._cache.get(dev_id)
        if cached is not None:
            return cached

        task_sha256 = hashlib.sha256(task_text.encode()).hexdigest()
        schema_retries = transport_retries = 0
        prompt_tokens = completion_tokens = total_tokens = 0
        error: str | None = None
        model: str | None = None

        for attempt in range(1, self.max_attempts + 1):
            try:
                response = self.provider.complete_json(
                    system_prompt=DRAFTING_SYSTEM_PROMPT,
                    user_prompt="TASK:\n" + task_text.strip(),
                )
                model = response.model
                prompt_tokens += response.usage.prompt_tokens or 0
                completion_tokens += response.usage.completion_tokens or 0
                total_tokens += response.usage.total_tokens or 0
                result = DraftingSpecialistResult.model_validate_json(response.content)
                record = DraftingJudgeRecord(
                    dev_id=dev_id,
                    task_sha256=task_sha256,
                    reference_drafting=reference_drafting,
                    v04_drafting_prediction=v04_drafting_prediction,
                    v05_drafting_prediction=result.needs_drafting,
                    reason=result.reason.strip(),
                    attempts=attempt,
                    schema_retries=schema_retries,
                    transport_retries=transport_retries,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    total_tokens=total_tokens,
                    model=model,
                    success=True,
                    error=None,
                    prompt_version=DRAFTING_PROMPT_VERSION,
                    prompt_sha256=DRAFTING_PROMPT_SHA256,
                )
                self._append(record)
                self._cache[dev_id] = record
                return record
            except httpx.HTTPError as exc:
                transport_retries += 1
                error = f"{type(exc).__name__}: {exc}"
            except (ValidationError, ValueError, json.JSONDecodeError) as exc:
                schema_retries += 1
                error = f"{type(exc).__name__}: {exc}"

        record = DraftingJudgeRecord(
            dev_id=dev_id,
            task_sha256=task_sha256,
            reference_drafting=reference_drafting,
            v04_drafting_prediction=v04_drafting_prediction,
            v05_drafting_prediction=None,
            reason=None,
            attempts=self.max_attempts,
            schema_retries=schema_retries,
            transport_retries=transport_retries,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            model=model,
            success=False,
            error=error,
            prompt_version=DRAFTING_PROMPT_VERSION,
            prompt_sha256=DRAFTING_PROMPT_SHA256,
        )
        self._append(record)
        return record


def build_v05_route(
    original_v04: CapabilityJudgeResult, specialist_needs_drafting: bool
) -> list[str]:
    """Inherit v0.4 Document/Research and substitute only Drafting."""

    return capabilities_to_route(
        original_v04.needs_document,
        original_v04.needs_research,
        specialist_needs_drafting,
    )
