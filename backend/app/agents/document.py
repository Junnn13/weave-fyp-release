"""Concrete deterministic Document agent."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import secrets
from dataclasses import replace
from pathlib import Path

from app.agents.document_extraction import (
    MAX_FILES_PER_TASK,
    ExtractionFailure,
    LocalFileExtractor,
    extract_inline,
)
from app.agents.document_reasoning import (
    DEFAULT_REASONING_CONTEXT_CHARACTERS,
    DEFAULT_REASONING_MAX_ATTEMPTS,
    DEFAULT_REASONING_MAX_OUTPUT_TOKENS,
    DOCUMENT_REASONING_PROMPT_SHA256,
    DOCUMENT_REASONING_PROMPT_VERSION,
    ContextPreparationError,
    DocumentReasoner,
    DocumentReasoningError,
    prepare_reasoning_context,
)
from app.llm.base import LLMProvider
from app.llm.deepseek import DeepSeekConfig, DeepSeekProvider
from app.schemas.agent import AgentResult, AgentStatus
from app.schemas.document import (
    DocumentAnalysisFailure,
    DocumentExtractionError,
    DocumentOutput,
    DocumentReasoningMetadata,
    DocumentReasoning,
)
from app.schemas.execution import ExecutionContext
from app.schemas.routing import AgentName


logger = logging.getLogger(__name__)


class DocumentAgent:
    """Safely extract inputs, then reason over the bounded extracted data."""

    name = AgentName.DOCUMENT

    def __init__(
        self,
        allowed_root: str | Path,
        provider: LLMProvider | None = None,
        *,
        reasoning_context_characters: int = DEFAULT_REASONING_CONTEXT_CHARACTERS,
        max_reasoning_attempts: int = DEFAULT_REASONING_MAX_ATTEMPTS,
    ) -> None:
        self._file_extractor = LocalFileExtractor(allowed_root)
        self._reasoner = (
            DocumentReasoner(provider, max_attempts=max_reasoning_attempts)
            if provider is not None
            else None
        )
        self._reasoning_context_characters = reasoning_context_characters

    @classmethod
    def from_deepseek_env(
        cls,
        allowed_root: str | Path,
        *,
        reasoning_context_characters: int = DEFAULT_REASONING_CONTEXT_CHARACTERS,
        max_reasoning_attempts: int = DEFAULT_REASONING_MAX_ATTEMPTS,
    ) -> "DocumentAgent":
        """Build the live agent using Weave's existing configured provider."""

        base_config = DeepSeekConfig.from_env()
        document_config = replace(
            base_config,
            max_tokens=DEFAULT_REASONING_MAX_OUTPUT_TOKENS,
            reasoning_effort="none",
        )
        return cls(
            allowed_root,
            DeepSeekProvider(document_config),
            reasoning_context_characters=reasoning_context_characters,
            max_reasoning_attempts=max_reasoning_attempts,
        )

    def execute(self, context: ExecutionContext) -> AgentResult:
        if not context.provided_inputs and not context.provided_files:
            return AgentResult(
                agent=self.name,
                status=AgentStatus.BLOCKED,
                error="No provided or internal Document input is available",
                metadata={"reason": "no_document_input"},
            )

        sources = []
        warnings: list[str] = []
        errors: list[DocumentExtractionError] = []

        for key in sorted(context.provided_inputs):
            source_id = f"inline:{key}"
            try:
                extraction = extract_inline(source_id, context.provided_inputs[key])
            except ExtractionFailure as exc:
                errors.append(
                    DocumentExtractionError(
                        id=source_id, code=exc.code, message=str(exc)
                    )
                )
            else:
                sources.append(extraction.source)
                warnings.extend(extraction.warnings)

        files = context.provided_files[:MAX_FILES_PER_TASK]
        if len(context.provided_files) > MAX_FILES_PER_TASK:
            omitted = context.provided_files[MAX_FILES_PER_TASK:]
            warning = (
                f"File count exceeded the {MAX_FILES_PER_TASK}-file limit; "
                f"{len(omitted)} file(s) were not processed"
            )
            warnings.append(warning)
            errors.extend(
                DocumentExtractionError(
                    id=item.id,
                    filename=item.filename,
                    code="file_count_limit_exceeded",
                    message=warning,
                )
                for item in omitted
            )

        indexed_characters=sum(len(source.extracted_text) for source in sources)
        for provided in files:
            if indexed_characters>=4_000_000:
                errors.append(DocumentExtractionError(id=provided.id,filename=provided.filename,code='task_index_limit',message='The task reached its source-index budget. Split attachments into smaller tasks to examine the remaining files.'))
                continue
            try:
                extraction = self._file_extractor.extract(provided)
            except ExtractionFailure as exc:
                errors.append(
                    DocumentExtractionError(
                        id=provided.id,
                        filename=provided.filename,
                        code=exc.code,
                        message=str(exc),
                    )
                )
            else:
                sources.append(extraction.source)
                indexed_characters+=len(extraction.source.extracted_text)
                warnings.extend(extraction.warnings)

        if len(files) > 1:
            seen: dict[tuple[str, int | None], str] = {}
            for provided in files:
                key = (provided.filename.lower(), provided.size_bytes)
                if key in seen:
                    warnings.append(
                        f"Attachments {seen[key]!r} and {provided.id!r} share the filename "
                        f"{provided.filename!r} and size; verify they are genuinely different documents."
                    )
                else:
                    seen[key] = provided.id

        if errors and sources:
            warnings.append(
                f"{len(errors)} Document input(s) failed extraction; "
                "successful inputs were preserved"
            )

        extraction_output = DocumentOutput(
            documents_processed=len(sources),
            sources=sources,
            warnings=warnings,
            extraction_errors=errors,
        )
        if not sources:
            summary = "; ".join(
                f"{item.id}: {item.message}" for item in errors
            ) or "No Document input could be extracted"
            failed_output = extraction_output.model_copy(
                update={
                    "analysis_error": DocumentAnalysisFailure(
                        code="extraction_failed",
                        message=(
                            "No readable document content could be extracted from the "
                            "attached file(s)."
                        ),
                        retryable=False,
                    )
                }
            )
            return AgentResult(
                agent=self.name,
                status=AgentStatus.ERROR,
                output=self._serialize(failed_output),
                error=summary,
                warnings=warnings,
                metadata={
                    "reason": "all_inputs_failed",
                    "extraction_errors": [
                        item.model_dump(mode="json") for item in errors
                    ],
                },
            )

        if self._reasoner is None:
            unavailable_output = extraction_output.model_copy(
                update={
                    "analysis_error": DocumentAnalysisFailure(
                        code="provider_unavailable",
                        message="Document reasoning provider is unavailable",
                        retryable=True,
                    )
                }
            )
            return AgentResult(
                agent=self.name,
                status=AgentStatus.ERROR,
                output=self._serialize(unavailable_output),
                error="Document reasoning provider is unavailable",
                warnings=warnings,
                metadata={"reason": "provider_unavailable"},
            )

        from app.agents.document_retrieval import retrieve
        diagnostic_id = "doc-" + secrets.token_hex(6)
        original_sources = extraction_output.sources
        wide = bool(re.search(r'\b(entire|whole|all sections|every section|document-wide|full document)\b',context.task_text,re.I))
        try:
            batches = 2 if wide and sum(len(x.extracted_text) for x in original_sources)>42_000 else 1
            selected_batches = [retrieve(context.task_text,original_sources,batch=i,batches=batches) for i in range(batches)]
            selected = selected_batches[0]
        except Exception:
            logger.exception(
                "document_retrieval_failed diagnostic_id=%s source_count=%s",
                diagnostic_id,
                len(original_sources),
            )
            failed_output = extraction_output.model_copy(
                update={
                    "analysis_error": DocumentAnalysisFailure(
                        code="retrieval_failed",
                        message=(
                            "The attached documents were extracted, but relevant sections "
                            "could not be assembled for analysis."
                        ),
                        retryable=True,
                        diagnostic_id=diagnostic_id,
                    )
                }
            )
            return AgentResult(
                agent=self.name,
                status=AgentStatus.ERROR,
                output=self._serialize(failed_output),
                error="Document retrieval or context assembly failed",
                warnings=warnings,
                metadata={
                    "reason": "retrieval_failed",
                    "diagnostic_id": diagnostic_id,
                },
            )
        unsupported = [x for x in selected if x.coverage.get('request_status') in ('unsupported_pagination','page_unavailable','section_not_found')]
        if unsupported and len(unsupported)==len(selected):
            limitations=list(dict.fromkeys(v for x in unsupported for v in x.coverage.get('limitations',[]))) or ['The requested section could not be located. Supply a clearer heading or a smaller relevant extract.']
            output=extraction_output.model_copy(update={'sources':selected,'reasoning':DocumentReasoning(summary=' '.join(limitations),relevant_facts=[],evidence=[],missing_information=limitations,uncertainties=['The requested location was not verified.'],warnings=[]),'warnings':list(dict.fromkeys(warnings+limitations))})
            return AgentResult(agent=self.name,status=AgentStatus.SUCCESS,output=self._serialize(output),warnings=output.warnings,metadata={'fulfilment_limited':True,'provider_calls':0})
        extraction_output=extraction_output.model_copy(update={'sources':selected})
        for item in selected:
            if item.coverage.get('omitted_ids'):warnings.append(f"{item.filename or item.id}: only selected sections were provided for analysis; other indexed sections were omitted.")
        extraction_output=extraction_output.model_copy(update={'warnings':warnings})
        try:
            prepared = prepare_reasoning_context(
                context.task_text,
                extraction_output,
                self._reasoning_context_characters,
            )
        except (ContextPreparationError, ValueError):
            logger.exception(
                "document_context_preparation_failed diagnostic_id=%s", diagnostic_id
            )
            failed_output = extraction_output.model_copy(
                update={
                    "analysis_error": DocumentAnalysisFailure(
                        code="context_preparation_failed",
                        message=(
                            "The extracted document content could not be assembled into a "
                            "safe analysis context."
                        ),
                        retryable=False,
                        diagnostic_id=diagnostic_id,
                    )
                }
            )
            return AgentResult(
                agent=self.name,
                status=AgentStatus.ERROR,
                output=self._serialize(failed_output),
                error="Document reasoning context could not be prepared safely",
                warnings=warnings,
                metadata={
                    "reason": "context_preparation_failed",
                    "diagnostic_id": diagnostic_id,
                },
            )

        cache_key = hashlib.sha256(
            (
                DOCUMENT_REASONING_PROMPT_SHA256
                + "\n"
                + prepared.user_prompt
            ).encode("utf-8")
        ).hexdigest()
        cached = context._document_reasoning_cache.get(cache_key)
        if cached is not None:
            cached_output = DocumentOutput.model_validate_json(cached)
            return AgentResult(
                agent=self.name,
                status=AgentStatus.SUCCESS,
                output=cached,
                warnings=cached_output.warnings,
                metadata={
                    "documents_processed": len(sources),
                    "extraction_error_count": len(errors),
                    "output_schema": "DocumentOutput",
                    "reasoning_cached": True,
                    "prompt_version": DOCUMENT_REASONING_PROMPT_VERSION,
                    "prompt_sha256": DOCUMENT_REASONING_PROMPT_SHA256,
                },
            )

        try:
            if batches==1:
                call = self._reasoner.reason(prepared,selected,diagnostic_id=diagnostic_id)
            else:
                analyses=[]
                for batch_sources in selected_batches:
                    batch_output=extraction_output.model_copy(update={'sources':batch_sources})
                    batch_prepared=prepare_reasoning_context(context.task_text,batch_output,self._reasoning_context_characters)
                    analyses.append(self._reasoner.reason(batch_prepared,batch_sources,diagnostic_id=diagnostic_id))
                combined=[]
                for index,source in enumerate(original_sources):
                    chosen={c['id']:c for batch_sources in selected_batches for c in batch_sources[index].chunks}
                    coverage={**selected[index].coverage,'selected_ids':list(chosen),'selected_locations':[{'id':c['id'],'section':c['section'],'location':c['location'],'page':c.get('page')} for c in chosen.values()],'omitted_ids':[c['id'] for c in source.chunks if c['id'] not in chosen],'fully_examined':False,'analysis_passes':2}
                    coverage['supported_content_examined']=not coverage['omitted_ids'] and not source.truncated
                    combined.append(source.model_copy(update={'chunks':list(chosen.values()),'coverage':coverage,'extracted_text':'\n'.join(c['text'] for c in chosen.values())}))
                synthesis_sources=[source.model_copy(update={'extracted_text':'Section-analysis findings (not additional original source text):\n'+'\n'.join(a.result.model_dump_json() for a in analyses)}) for source in combined]
                prepared=prepare_reasoning_context(context.task_text,extraction_output.model_copy(update={'sources':synthesis_sources}),self._reasoning_context_characters)
                call=self._reasoner.reason(prepared,combined,diagnostic_id=diagnostic_id)
                extraction_output=extraction_output.model_copy(update={'sources':combined})
                selected=combined
        except DocumentReasoningError as exc:
            failure_warnings = list(dict.fromkeys([*warnings, *prepared.warnings]))
            failed_output = extraction_output.model_copy(
                update={
                    "warnings": failure_warnings,
                    "analysis_error": DocumentAnalysisFailure(
                        code=exc.code,
                        message=str(exc),
                        retryable=exc.retryable,
                        diagnostic_id=exc.diagnostic_id or diagnostic_id,
                        attempts=exc.attempts,
                    ),
                }
            )
            logger.warning(
                "document_analysis_failed diagnostic_id=%s code=%s attempts=%s "
                "retryable=%s documents_extracted=%s extraction_errors=%s diagnostics=%s",
                exc.diagnostic_id or diagnostic_id,
                exc.code,
                exc.attempts,
                exc.retryable,
                len(sources),
                len(errors),
                json.dumps(exc.diagnostics, ensure_ascii=True, separators=(",", ":")),
            )
            return AgentResult(
                agent=self.name,
                status=AgentStatus.ERROR,
                output=self._serialize(failed_output),
                error=str(exc),
                warnings=failure_warnings,
                metadata={
                    "reason": exc.code,
                    "attempts": exc.attempts,
                    "diagnostics": exc.diagnostics,
                    "retryable": exc.retryable,
                    "diagnostic_id": exc.diagnostic_id or diagnostic_id,
                    "reasoning_context_characters": prepared.character_count,
                    "reasoning_context_truncated": prepared.truncated,
                },
            )

        combined_warnings = list(
            dict.fromkeys([*warnings, *prepared.warnings, *call.result.warnings])
        )
        final_output = extraction_output.model_copy(
            update={
                "warnings": combined_warnings,
                "reasoning": call.result,
                "reasoning_metadata": DocumentReasoningMetadata(
                    prompt_version=DOCUMENT_REASONING_PROMPT_VERSION,
                    prompt_sha256=DOCUMENT_REASONING_PROMPT_SHA256,
                    model=call.response.model,
                    request_id=call.response.request_id,
                    attempts=call.attempts,
                    prompt_tokens=call.response.usage.prompt_tokens,
                    completion_tokens=call.response.usage.completion_tokens,
                    total_tokens=call.response.usage.total_tokens,
                    context_characters=prepared.character_count,
                    context_truncated=prepared.truncated,
                ),
            }
        )
        serialized = self._serialize(final_output)
        context._document_reasoning_cache[cache_key] = serialized
        return AgentResult(
            agent=self.name,
            status=AgentStatus.SUCCESS,
            output=serialized,
            warnings=combined_warnings,
            metadata={
                "documents_processed": len(sources),
                "extraction_error_count": len(errors),
                "output_schema": "DocumentOutput",
                "reasoning_cached": False,
                "prompt_version": DOCUMENT_REASONING_PROMPT_VERSION,
                "prompt_sha256": DOCUMENT_REASONING_PROMPT_SHA256,
                "attempts": call.attempts,
                "diagnostic_id": diagnostic_id,
            },
        )

    @staticmethod
    def _serialize(output: DocumentOutput) -> str:
        return json.dumps(
            output.model_dump(mode="json"),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
