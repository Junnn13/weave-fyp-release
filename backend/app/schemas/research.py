"""Typed contracts for public-web Research v1."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ResearchPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    research_needed: bool
    questions_to_answer: list[str] = Field(max_length=10)
    search_queries: list[str] = Field(max_length=3)
    reason: str = Field(min_length=1, max_length=4000)


class SearchResult(BaseModel):
    title: str = Field(min_length=1, max_length=1000)
    url: str = Field(min_length=1, max_length=4000)
    snippet: str = Field(default="", max_length=4000)
    rank: int = Field(ge=1)
    provider: str = Field(min_length=1, max_length=100)
    query: str = Field(default="", max_length=1000)


class FetchedSource(BaseModel):
    url: str = Field(min_length=1, max_length=4000)
    title: str | None = Field(default=None, max_length=1000)
    content_type: str
    text: str
    status_code: int
    body_bytes: int = Field(ge=0)
    truncated: bool = False
    page_count: int | None = Field(default=None, ge=1)
    pages_extracted: int | None = Field(default=None, ge=1)


class ResearchFinding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    statement: str = Field(min_length=1, max_length=6000)
    supporting_source_ids: list[str] = Field(max_length=50)
    basis: Literal["source_fact", "inference"]
    confidence: Literal["high", "medium", "low"]


class ResearchEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=1000)
    url: str = Field(min_length=1, max_length=4000)
    locator: str | None = Field(default=None, max_length=1000)
    fact: str = Field(min_length=1, max_length=6000)
    basis: Literal["source_fact", "inference"]


class ResearchConflict(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: str = Field(min_length=1, max_length=6000)
    source_ids: list[str] = Field(min_length=2, max_length=50)


class ResearchReasoning(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: str = Field(min_length=1, max_length=10000)
    findings: list[ResearchFinding] = Field(max_length=100)
    evidence: list[ResearchEvidence] = Field(max_length=100)
    unresolved_questions: list[str] = Field(max_length=100)
    conflicting_information: list[ResearchConflict] = Field(max_length=100)
    warnings: list[str] = Field(max_length=100)


class ResearchSource(BaseModel):
    source_id: str
    title: str
    url: str = Field(min_length=1, max_length=4000)
    search_title: str | None = Field(default=None, max_length=1000)
    search_url: str | None = Field(default=None, max_length=4000)
    snippet: str
    rank: int
    provider: str
    query: str
    quality_hint: str
    fetched: bool
    fetch_error: str | None = None
    retrieved_url: str | None = Field(default=None, max_length=4000)
    content_type: str | None = None
    content_truncated: bool = False
    page_count: int | None = Field(default=None, ge=1)
    pages_extracted: int | None = Field(default=None, ge=1)
    publisher_jurisdiction: str | None = None
    publisher_regulator: str | None = None
    jurisdiction_basis: str | None = None


class ResearchJurisdictionScope(BaseModel):
    mode: Literal["single", "comparative", "ambiguous", "unspecified", "non_regulatory"]
    countries: list[str] = Field(default_factory=list)
    regulators: list[str] = Field(default_factory=list)
    signals: list[str] = Field(default_factory=list)


class ResearchMetadata(BaseModel):
    prompt_version: str
    prompt_sha256: str
    planner_model: str
    reasoning_model: str
    planner_attempts: int = Field(ge=1)
    reasoning_attempts: int = Field(ge=1)
    planner_prompt_tokens: int | None = Field(default=None, ge=0)
    planner_completion_tokens: int | None = Field(default=None, ge=0)
    planner_total_tokens: int | None = Field(default=None, ge=0)
    reasoning_prompt_tokens: int | None = Field(default=None, ge=0)
    reasoning_completion_tokens: int | None = Field(default=None, ge=0)
    reasoning_total_tokens: int | None = Field(default=None, ge=0)
    reasoning_output_budget: int | None = Field(default=None, ge=1)
    reasoning_retry_output_budget: int | None = Field(default=None, ge=1)
    truncation_retry_used: bool = False
    response_repair: str | None = Field(default=None, max_length=100)
    reasoning_attempts_detail: list[dict] = Field(default_factory=list)
    queries_executed: int = Field(ge=0)
    pages_selected: int = Field(ge=0)
    pages_fetched: int = Field(ge=0)
    reasoning_context_characters: int = Field(ge=1)
    reasoning_context_truncated: bool = False
    # These indicate transmission, not semantic use by the model.
    document_context_supplied: bool = False
    provided_inputs_supplied: bool = False


class ResearchInternalSource(BaseModel):
    """Application-owned catalog; never a fetched regulatory source."""

    model_config = ConfigDict(extra="forbid")

    reference_id: str
    origin: Literal["document", "provided_input"]
    source_id: str
    facts: list[str]


class ResearchFindingProvenance(BaseModel):
    """Derived from validated references, never supplied by the model."""

    model_config = ConfigDict(extra="forbid")

    finding_index: int = Field(ge=0)
    kind: Literal[
        "internal_fact", "external_fact", "combined_inference",
        "external_inference", "unreferenced_inference",
    ]
    internal_reference_ids: list[str]
    external_source_ids: list[str]


class ResearchOutput(BaseModel):
    plan: ResearchPlan
    jurisdiction_scope: ResearchJurisdictionScope | None = None
    summary: str
    findings: list[ResearchFinding] = Field(default_factory=list)
    evidence: list[ResearchEvidence] = Field(default_factory=list)
    unresolved_questions: list[str] = Field(default_factory=list)
    conflicting_information: list[ResearchConflict] = Field(default_factory=list)
    sources: list[ResearchSource] = Field(default_factory=list)
    internal_sources: list[ResearchInternalSource] = Field(default_factory=list)
    finding_provenance: list[ResearchFindingProvenance] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    metadata: ResearchMetadata
