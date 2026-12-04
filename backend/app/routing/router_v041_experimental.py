"""Development-only v0.4.1 capability judge prompt and cache.

This is the single controlled communication-clarification experiment. It is not
imported by production routing and does not modify the frozen v0.4 prompt.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Mapping

import httpx
from pydantic import ValidationError

from app.llm.base import LLMProvider
from app.routing.router_v04_experimental import CapabilityJudgeResult, judge_user_prompt


JUDGE_PROMPT_VERSION_V041 = "capability-judge-v04.1-communication-2026-10-12"
JUDGE_SYSTEM_PROMPT_V041 = """You are the development-only Weave Router v0.4 capability judge.

Reason about what is NECESSARY to successfully complete the task, not merely words appearing in the task.

DOCUMENT
True when successful completion requires consuming information from attached/provided files, internal business records, spreadsheets/workbooks, CRM/business systems, case/customer/employee/account records, internal policies, or supplied notes/images/documents/data. Document means information consumption. A direct live-system mutation by itself does NOT imply Document.

RESEARCH
True when successful completion requires retrieving information not already provided from an external/public source, including the public web, official government/regulator sites, public databases, scholarly databases, public registries, supplier/vendor websites, current prices/listings/routes/schedules, current rules/guidance, or current external market information. An external trigger alone is NOT Research.

DRAFTING
True when the supported requested output requires a substantive written or communicative artifact such as an email, memo, report, letter, presentation, summary, recommendation, briefing note, training material, checklist, policy, narrative written analysis, or professionally rewritten/edited document. Returning only factual values, extracted fields, IDs, links, route durations, structured bibliographic data, or a factual table row does NOT automatically imply Drafting.

A substantive audience-facing communication still requires Drafting when the request uses an operational communication verb such as notify, respond, reply, inform, announce, or post a substantive message instead of explicitly saying write or draft. Drafting is true only when new substantive communicative content must be composed. Drafting remains false when the task merely copies supplied text, forwards an existing artifact, sends an already-written message, posts text that is already fully supplied, transfers a file, performs a live system action without creating substantive content, or returns only factual or structured values.

Important distinctions:
- attached/internal information -> Document
- external/public retrieval -> Research
- external trigger alone -> not Research
- substantive written artifact -> Drafting
- factual fields/IDs/links/structured values alone -> not Drafting
- live unsupported actions do not create fake agents
- supported information work before an unsupported action still counts

EXAMPLE 1
Task:
Review the attached invoice and draft an email explaining any incorrect charges.
Expected:
Document = true
Research = false
Drafting = true

EXAMPLE 2
Task:
Check the latest filing deadline on the official tax authority website and return the date.
Expected:
Document = false
Research = true
Drafting = false

EXAMPLE 3
Task:
Use the attached client list to look up each company's current registration status in the public registry and fill in the status field.
Expected:
Document = true
Research = true
Drafting = false

EXAMPLE 4
Task:
Inform a client that their application is incomplete, explain which documents are missing, and tell them how to resubmit.
Expected:
Document = false
Research = false
Drafting = true
Reason:
The task requires composing new substantive client-facing communication even though it is phrased as inform rather than draft an email.

Return JSON only with exactly these fields:
needs_document, needs_research, needs_drafting, unsupported_side_effect_requested,
document_reason, research_reason, drafting_reason.
"""
JUDGE_PROMPT_SHA256_V041 = hashlib.sha256(
    JUDGE_SYSTEM_PROMPT_V041.encode("utf-8")
).hexdigest()


@dataclass(frozen=True)
class JudgeCallRecordV041:
    dev_id: str
    success: bool
    attempts: int
    retries: int
    retry_reasons: list[str]
    result: dict[str, Any] | None
    model: str | None
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    error: str | None


class CachedCapabilityJudgeV041:
    """Separate v0.4.1 cache; retries provider/transport/schema failures only."""

    def __init__(self, provider: LLMProvider, cache_path: Path, max_attempts: int = 3):
        self.provider = provider
        self.cache_path = cache_path
        self.max_attempts = max_attempts
        self._cache = self._load_successes()

    def _load_successes(self) -> dict[str, JudgeCallRecordV041]:
        if not self.cache_path.exists():
            return {}
        output: dict[str, JudgeCallRecordV041] = {}
        for line in self.cache_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                record = JudgeCallRecordV041(**json.loads(line))
                if record.success:
                    output[record.dev_id] = record
        return output

    def _append(self, record: JudgeCallRecordV041) -> None:
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        with self.cache_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(asdict(record), ensure_ascii=False) + "\n")

    def judge(
        self, dev_id: str, task_text: str, saved_tribe: Mapping[str, str]
    ) -> JudgeCallRecordV041:
        cached = self._cache.get(dev_id)
        if cached is not None:
            return cached

        retry_reasons: list[str] = []
        prompt_tokens = completion_tokens = total_tokens = 0
        last_error: str | None = None
        last_model: str | None = None
        for attempt in range(1, self.max_attempts + 1):
            try:
                response = self.provider.complete_json(
                    system_prompt=JUDGE_SYSTEM_PROMPT_V041,
                    user_prompt=judge_user_prompt(task_text, saved_tribe),
                )
                last_model = response.model
                prompt_tokens += response.usage.prompt_tokens or 0
                completion_tokens += response.usage.completion_tokens or 0
                total_tokens += response.usage.total_tokens or 0
                parsed = CapabilityJudgeResult.model_validate_json(response.content)
                record = JudgeCallRecordV041(
                    dev_id=dev_id,
                    success=True,
                    attempts=attempt,
                    retries=attempt - 1,
                    retry_reasons=retry_reasons,
                    result=parsed.model_dump(),
                    model=last_model,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    total_tokens=total_tokens,
                    error=None,
                )
                self._append(record)
                self._cache[dev_id] = record
                return record
            except (json.JSONDecodeError, ValidationError, ValueError) as exc:
                last_error = f"schema-invalid: {type(exc).__name__}: {exc}"
            except httpx.TransportError as exc:
                last_error = f"transport: {type(exc).__name__}: {exc}"
            except httpx.HTTPStatusError as exc:
                last_error = f"provider: {type(exc).__name__}: {exc}"
            except (RuntimeError, OSError) as exc:
                last_error = f"provider: {type(exc).__name__}: {exc}"

            if attempt < self.max_attempts:
                retry_reasons.append(last_error)

        record = JudgeCallRecordV041(
            dev_id=dev_id,
            success=False,
            attempts=self.max_attempts,
            retries=self.max_attempts - 1,
            retry_reasons=retry_reasons,
            result=None,
            model=last_model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            error=last_error,
        )
        self._append(record)
        return record
