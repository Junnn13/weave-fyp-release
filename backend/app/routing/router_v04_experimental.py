"""Development-only Router v0.4 capability routing experiments.

This module is deliberately not imported by production router wiring.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Mapping, Protocol, Sequence

import httpx
import numpy as np
from pydantic import BaseModel, ConfigDict

from app.llm.base import LLMProvider
from app.schemas.routing import AgentName, RouteDecision


CAPABILITIES = ("document", "research", "drafting")
MODEL_NAMES = {
    "minilm": "sentence-transformers/all-MiniLM-L6-v2",
    "mpnet": "sentence-transformers/all-mpnet-base-v2",
}

DOCUMENT_PROTOTYPES = (
    "Use information from an attached or provided document to complete the task.",
    "Read an internal spreadsheet or workbook and extract or calculate the needed values.",
    "Look up a customer, employee, case, order, or account in internal business records.",
    "Analyze information stored in an internal CRM, database, tracker, calendar, or company system.",
    "Review supplied notes, invoices, reports, forms, applications, or templates.",
    "Compare, reconcile, or verify facts using internal or provided records.",
    "Use an existing company file or record as an input to the task.",
    "Inspect a provided image, PDF, document, or dataset for relevant information.",
)
RESEARCH_PROTOTYPES = (
    "Retrieve information that is not provided from a public internet source.",
    "Check a current government, regulator, or official website for rules, requirements, or guidance.",
    "Look up a person, organization, publication, patent, property, or product in a public database.",
    "Find current prices, listings, routes, schedules, market data, or vendor information online.",
    "Verify a fact against an external authoritative source.",
    "Search public records, scholarly databases, or official registries for missing information.",
    "Find the latest or current external information needed to complete the task.",
    "Use a public website or external service to obtain information unavailable in internal records.",
)
DRAFTING_PROTOTYPES = (
    "Write or compose a substantive email, memo, report, letter, or response.",
    "Create a written summary, recommendation, briefing note, or executive recap.",
    "Prepare a presentation, training guide, checklist, policy, or other business document.",
    "Rewrite, edit, or transform information into a polished professional written deliverable.",
    "Communicate findings in a narrative or formatted document intended for another person.",
    "Produce a structured written analysis with explanations or recommendations.",
    "Draft client-facing, staff-facing, or management-facing written communication.",
    "Create a substantive new document rather than only returning factual values or extracted fields.",
)
PROTOTYPES = {
    "document": DOCUMENT_PROTOTYPES,
    "research": RESEARCH_PROTOTYPES,
    "drafting": DRAFTING_PROTOTYPES,
}


@dataclass(frozen=True)
class SemanticCapabilityScore:
    score: float
    closest_prototype_index: int
    closest_prototype: str


class Encoder(Protocol):
    def encode(self, sentences: Sequence[str], **kwargs: Any) -> Any: ...


def capabilities_to_route(
    needs_document: bool, needs_research: bool, needs_drafting: bool
) -> list[str]:
    """Construct the canonical Document -> Research -> Drafting route."""

    return [
        capability
        for capability, active in zip(
            CAPABILITIES,
            (needs_document, needs_research, needs_drafting),
            strict=True,
        )
        if active
    ]


def capability_route_decision(
    needs_document: bool, needs_research: bool, needs_drafting: bool, *, reasoning: str
) -> RouteDecision:
    return RouteDecision(
        agents=[AgentName(value) for value in capabilities_to_route(
            needs_document, needs_research, needs_drafting
        )],
        reasoning=reasoning,
    )


def semantic_capability_scores(
    task_texts: Sequence[str], encoder: Encoder
) -> list[dict[str, SemanticCapabilityScore]]:
    """Score each task by max cosine similarity to each prototype (never concatenated)."""

    all_text = list(task_texts) + [p for name in CAPABILITIES for p in PROTOTYPES[name]]
    embeddings = np.asarray(
        encoder.encode(all_text, normalize_embeddings=True, show_progress_bar=False),
        dtype=float,
    )
    task_embeddings = embeddings[: len(task_texts)]
    cursor = len(task_texts)
    prototype_embeddings: dict[str, np.ndarray] = {}
    for capability in CAPABILITIES:
        size = len(PROTOTYPES[capability])
        prototype_embeddings[capability] = embeddings[cursor : cursor + size]
        cursor += size

    results: list[dict[str, SemanticCapabilityScore]] = []
    for task_embedding in task_embeddings:
        row: dict[str, SemanticCapabilityScore] = {}
        for capability in CAPABILITIES:
            similarities = prototype_embeddings[capability] @ task_embedding
            closest = int(np.argmax(similarities))
            row[capability] = SemanticCapabilityScore(
                score=float(similarities[closest]),
                closest_prototype_index=closest + 1,
                closest_prototype=PROTOTYPES[capability][closest],
            )
        results.append(row)
    return results


def choose_f1_threshold(scores: Sequence[float], labels: Sequence[bool]) -> float:
    """Select 0.20..0.80 by F1, then recall, then lower threshold."""

    if len(scores) != len(labels) or not scores:
        raise ValueError("Threshold selection requires equal non-empty score and label lists")
    best: tuple[float, float, float] | None = None
    chosen = 0.20
    for step in range(20, 81):
        threshold = step / 100
        predictions = [score >= threshold for score in scores]
        tp = sum(expected and predicted for expected, predicted in zip(labels, predictions))
        fp = sum(not expected and predicted for expected, predicted in zip(labels, predictions))
        fn = sum(expected and not predicted for expected, predicted in zip(labels, predictions))
        precision = tp / (tp + fp) if tp + fp else 1.0
        recall = tp / (tp + fn) if tp + fn else 1.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        key = (f1, recall, -threshold)
        if best is None or key > best:
            best, chosen = key, threshold
    return chosen


class CapabilityJudgeResult(BaseModel):
    # DeepSeek occasionally adds response-format metadata (for example
    # ``type=json_object``). Routing still requires every locked field below;
    # irrelevant extra keys are ignored and never enter the cached result.
    model_config = ConfigDict(extra="ignore")

    needs_document: bool
    needs_research: bool
    needs_drafting: bool
    unsupported_side_effect_requested: bool
    document_reason: str
    research_reason: str
    drafting_reason: str


JUDGE_PROMPT_VERSION = "router-v04-capability-judge-2026-10-12"
JUDGE_SYSTEM_PROMPT = """You are the development-only Weave Router v0.4 capability judge.

Reason about what is NECESSARY to successfully complete the task, not merely words appearing in the task.

DOCUMENT
True when successful completion requires consuming information from attached/provided files, internal business records, spreadsheets/workbooks, CRM/business systems, case/customer/employee/account records, internal policies, or supplied notes/images/documents/data. Document means information consumption. A direct live-system mutation by itself does NOT imply Document.

RESEARCH
True when successful completion requires retrieving information not already provided from an external/public source, including the public web, official government/regulator sites, public databases, scholarly databases, public registries, supplier/vendor websites, current prices/listings/routes/schedules, current rules/guidance, or current external market information. An external trigger alone is NOT Research.

DRAFTING
True when the supported requested output requires a substantive written or communicative artifact such as an email, memo, report, letter, presentation, summary, recommendation, briefing note, training material, checklist, policy, narrative written analysis, or professionally rewritten/edited document. Returning only factual values, extracted fields, IDs, links, route durations, structured bibliographic data, or a factual table row does NOT automatically imply Drafting.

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

Return JSON only with exactly these fields:
needs_document, needs_research, needs_drafting, unsupported_side_effect_requested,
document_reason, research_reason, drafting_reason.
"""
JUDGE_PROMPT_SHA256 = hashlib.sha256(JUDGE_SYSTEM_PROMPT.encode()).hexdigest()


def judge_user_prompt(task_text: str, saved_tribe: Mapping[str, str]) -> str:
    return (
        "TASK:\n" + task_text.strip() + "\n\n"
        "SAVED TRIBE CONTEXT (secondary context only; do not reclassify):\n"
        + json.dumps(dict(saved_tribe), ensure_ascii=False, sort_keys=True)
    )


@dataclass(frozen=True)
class JudgeCallRecord:
    dev_id: str
    success: bool
    attempts: int
    retries: int
    result: dict[str, Any] | None
    model: str | None
    prompt_tokens: int | None
    completion_tokens: int | None
    total_tokens: int | None
    error: str | None


class CachedCapabilityJudge:
    """One successful cached result per task; retry transport failures only."""

    def __init__(self, provider: LLMProvider, cache_path: Path, max_attempts: int = 3):
        self.provider = provider
        self.cache_path = cache_path
        self.max_attempts = max_attempts
        self._cache = self._load_cache()

    def _load_cache(self) -> dict[str, JudgeCallRecord]:
        if not self.cache_path.exists():
            return {}
        records: dict[str, JudgeCallRecord] = {}
        for line in self.cache_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                record = JudgeCallRecord(**json.loads(line))
                if record.success:
                    records[record.dev_id] = record
        return records

    def _append(self, record: JudgeCallRecord) -> None:
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        with self.cache_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(asdict(record), ensure_ascii=False) + "\n")

    def judge(
        self, dev_id: str, task_text: str, saved_tribe: Mapping[str, str]
    ) -> JudgeCallRecord:
        cached = self._cache.get(dev_id)
        if cached is not None:
            return cached
        for attempt in range(1, self.max_attempts + 1):
            try:
                response = self.provider.complete_json(
                    system_prompt=JUDGE_SYSTEM_PROMPT,
                    user_prompt=judge_user_prompt(task_text, saved_tribe),
                )
                parsed = CapabilityJudgeResult.model_validate_json(response.content)
                record = JudgeCallRecord(
                    dev_id=dev_id,
                    success=True,
                    attempts=attempt,
                    retries=attempt - 1,
                    result=parsed.model_dump(),
                    model=response.model,
                    prompt_tokens=response.usage.prompt_tokens,
                    completion_tokens=response.usage.completion_tokens,
                    total_tokens=response.usage.total_tokens,
                    error=None,
                )
                self._append(record)
                self._cache[dev_id] = record
                return record
            except (httpx.TransportError, httpx.TimeoutException) as exc:
                if attempt < self.max_attempts:
                    continue
                error = f"{type(exc).__name__}: {exc}"
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
                attempt = 1
            record = JudgeCallRecord(
                dev_id=dev_id,
                success=False,
                attempts=attempt,
                retries=attempt - 1,
                result=None,
                model=None,
                prompt_tokens=None,
                completion_tokens=None,
                total_tokens=None,
                error=error,
            )
            self._append(record)
            return record
        raise AssertionError("unreachable")
