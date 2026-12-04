"""Typed contracts for grounded human-review Drafting v1."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


DraftType = Literal[
    "email",
    "message",
    "report",
    "memo",
    "recommendation",
    "summary",
    "proposal",
    "briefing",
    "rewrite",
    "other",
]
EvidenceOrigin = Literal["task", "provided_input", "document", "research"]


class DraftEvidenceReference(BaseModel):
    model_config = ConfigDict(extra="forbid")

    origin: EvidenceOrigin
    source_id: str = Field(min_length=1, max_length=300)
    claim: str = Field(min_length=1, max_length=4000)


class DraftingContent(BaseModel):
    """Strict provider-produced content before execution metadata is attached."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=500)
    draft_type: DraftType
    audience: str = Field(min_length=1, max_length=1000)
    draft: str = Field(min_length=1, max_length=30_000)
    key_points: list[str] = Field(max_length=100)
    evidence_used: list[DraftEvidenceReference] = Field(max_length=100)
    assumptions: list[str] = Field(max_length=100)
    unresolved_items: list[str] = Field(max_length=100)
    warnings: list[str] = Field(max_length=100)
    human_review_required: Literal[True]
    external_action_taken: Literal[False]


class DraftingMetadata(BaseModel):
    prompt_version: str
    prompt_sha256: str
    model: str
    request_id: str | None = None
    attempts: int = Field(ge=1)
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    context_characters: int = Field(ge=1)
    context_truncated: bool = False
    response_repair: str | None = None


class DraftingOutput(DraftingContent):
    """Validated draft artifact stored in the execution context."""

    metadata: DraftingMetadata
