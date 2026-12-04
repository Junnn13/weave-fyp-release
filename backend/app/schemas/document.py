"""Typed inputs and outputs for deterministic Document extraction."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class UploadedDocument(BaseModel):
    """Public upload receipt: intentionally no storage path or scope token."""
    model_config = ConfigDict(extra="forbid")
    id: str
    filename: str
    media_type: str
    size_bytes: int
    created_at: float
    expires_at: float


class ProvidedFile(BaseModel):
    """Reference to a file stored below the configured upload root.

    ``storage_path`` is always relative. The Document agent performs a second,
    filesystem-aware containment check before opening it.
    """

    id: str = Field(min_length=1, max_length=200)
    filename: str = Field(min_length=1, max_length=255)
    storage_path: str = Field(min_length=1, max_length=1024)
    media_type: str | None = Field(default=None, max_length=255)
    size_bytes: int | None = Field(default=None, ge=0)

    @field_validator("filename")
    @classmethod
    def filename_must_be_a_basename(cls, value: str) -> str:
        if value in {".", ".."} or "/" in value or "\\" in value or "\x00" in value:
            raise ValueError("filename must be a plain basename")
        return value

    @field_validator("storage_path")
    @classmethod
    def storage_path_must_be_relative_and_contained(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("storage_path must not contain NUL bytes")
        normalized = value.replace("\\", "/")
        parts = normalized.split("/")
        if normalized.startswith("/") or any(part == ".." for part in parts):
            raise ValueError("storage_path must be relative and must not traverse parents")
        if any(part in {"", "."} for part in parts):
            raise ValueError("storage_path must be a normalized relative path")
        # Reject Windows drive/URI-like absolute references on every platform.
        if ":" in parts[0]:
            raise ValueError("storage_path must not contain a drive or URI scheme")
        return "/".join(parts)


class DocumentSource(BaseModel):
    id: str
    kind: Literal["inline", "file"]
    format: str
    filename: str | None = None
    media_type: str | None = None
    size_bytes: int | None = None
    extracted_text: str
    structured_records: Any | None = None
    truncated: bool = False
    chunks: list[dict] = Field(default_factory=list)
    coverage: dict = Field(default_factory=dict)


class DocumentExtractionError(BaseModel):
    id: str
    filename: str | None = None
    code: str
    message: str


class DocumentFact(BaseModel):
    model_config = ConfigDict(extra="forbid")

    statement: str = Field(min_length=1, max_length=4000)
    basis: Literal["source", "inference"]
    source_ids: list[str] = Field(max_length=50)


class DocumentEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: str = Field(min_length=1, max_length=200)
    source_name: str = Field(min_length=1, max_length=255)
    source_type: Literal["inline", "file"]
    locator: str = Field(min_length=1, max_length=1000)
    fact: str = Field(min_length=1, max_length=4000)
    basis: Literal["source", "inference"]


class DocumentReasoning(BaseModel):
    """Validated task-focused analysis returned by the model."""

    model_config = ConfigDict(extra="forbid")

    summary: str = Field(min_length=1, max_length=8000)
    relevant_facts: list[DocumentFact] = Field(max_length=100)
    evidence: list[DocumentEvidence] = Field(max_length=100)
    missing_information: list[str] = Field(max_length=100)
    uncertainties: list[str] = Field(max_length=100)
    warnings: list[str] = Field(max_length=100)


class DocumentReasoningMetadata(BaseModel):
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


class DocumentAnalysisFailure(BaseModel):
    """Safe, typed explanation of an analysis-stage failure."""

    code: str = Field(min_length=1, max_length=80)
    message: str = Field(min_length=1, max_length=500)
    retryable: bool = False
    diagnostic_id: str | None = Field(default=None, max_length=40)
    attempts: int | None = Field(default=None, ge=0, le=10)


class DocumentOutput(BaseModel):
    """Machine-readable content handed to downstream agents as JSON."""

    documents_processed: int
    sources: list[DocumentSource] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    extraction_errors: list[DocumentExtractionError] = Field(default_factory=list)
    reasoning: DocumentReasoning | None = None
    reasoning_metadata: DocumentReasoningMetadata | None = None
    analysis_error: DocumentAnalysisFailure | None = None
