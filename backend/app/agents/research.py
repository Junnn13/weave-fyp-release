"""Brave-backed pure public-web Research agent."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace

from app.agents.grounding_warnings import (
    introduced_gender_warning,
    unknown_narrative_reference_warning,
)
from urllib.parse import urlsplit, urlunsplit

from app.agents.research_reasoning import (
    DEFAULT_RESEARCH_CONTEXT_CHARACTERS,
    DEFAULT_RESEARCH_MAX_ATTEMPTS,
    DEFAULT_RESEARCH_MAX_OUTPUT_TOKENS,
    DEFAULT_RESEARCH_REASONING_MAX_OUTPUT_TOKENS,
    RESEARCH_TRUNCATION_RETRY_MAX_OUTPUT_TOKENS,
    MAX_PLANNER_CONTEXT_CHARACTERS,
    RESEARCH_PROMPT_SHA256,
    compact_document_output_for_research,
    compact_warning_messages,
    RESEARCH_PROMPT_VERSION,
    ResearchModel,
    ResearchModelError,
    ResearchContextError,
    prepare_research_context,
    salvage_validated_reasoning,
)
from app.llm.base import LLMProvider
from app.agents.research_evidence import finding_provenance
from app.agents.research_jurisdiction import requested_scope, publisher_scope
from app.llm.deepseek import DeepSeekConfig, DeepSeekProvider
from app.research.fetch import FetchError, FetchProvider, SafeHttpFetcher
from app.research.search import (
    MAX_SEARCH_RESULTS_PER_QUERY,
    BraveSearchConfig,
    BraveSearchProvider,
    SearchProvider,
    SearchProviderUnavailable,
)
from app.schemas.agent import AgentResult, AgentStatus
from app.schemas.execution import ExecutionContext
from app.schemas.research import (
    FetchedSource,
    ResearchMetadata,
    ResearchOutput,
    ResearchPlan,
    ResearchReasoning,
    ResearchSource,
    SearchResult,
)
from app.schemas.routing import AgentName


MAX_RESEARCH_QUERIES = 3
MAX_FETCHED_PAGES_PER_TASK = 6
SOCIAL_OR_FORUM_HOSTS = frozenset(
    {
        "reddit.com",
        "youtube.com",
        "youtu.be",
        "twitter.com",
        "x.com",
        "facebook.com",
        "instagram.com",
        "tiktok.com",
    }
)
OFFICIAL_NON_GOVERNMENT_HOSTS = frozenset({"ssm.com.my"})


def _hostname(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


def _is_social_or_forum(url: str) -> bool:
    host = _hostname(url)
    return any(host == item or host.endswith("." + item) for item in SOCIAL_OR_FORUM_HOSTS)


def _quality_hint(url: str) -> str:
    host = _hostname(url)
    if (
        host.endswith(".gov")
        or ".gov." in host
        or any(
            host == official or host.endswith("." + official)
            for official in OFFICIAL_NON_GOVERNMENT_HOSTS
        )
    ):
        return "official_government_or_regulator"
    if host.endswith(".edu") or ".edu." in host:
        return "institutional_or_primary"
    return "general_public_web_assess_authority"


def _canonical_url(url: str) -> str:
    """Return a conservative identity key without changing the fetched URL."""

    try:
        parsed = urlsplit(url)
        scheme = parsed.scheme.lower()
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        return url
    if not hostname or scheme not in {"http", "https"}:
        return url
    normalized_host = hostname.lower()
    if ":" in normalized_host:
        normalized_host = f"[{normalized_host}]"
    default_port = (scheme == "http" and port == 80) or (
        scheme == "https" and port == 443
    )
    netloc = normalized_host
    if port is not None and not default_port:
        netloc += f":{port}"
    path = parsed.path or "/"
    if path.endswith("/index.html"):
        path = path[: -len("index.html")]
    return urlunsplit((scheme, netloc, path, parsed.query, ""))


def _safe_token_count(value: object) -> int | None:
    """Keep optional provider telemetry from affecting a successful result."""

    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


_TWO_LEVEL_SUFFIXES = frozenset({"com", "gov", "org", "net", "edu", "ac", "co"})


def _source_group(url: str) -> str:
    """Group sibling agency subdomains while keeping unrelated sites separate."""
    host = _hostname(url).rstrip(".")
    if not host:
        return ""
    parts = host.split(".")
    if len(parts) >= 3 and parts[-2] in _TWO_LEVEL_SUFFIXES and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def _select_candidates(results_by_query: list[list[SearchResult]], scope=None) -> list[SearchResult]:
    """Round-robin query coverage, canonical-URL dedupe, social results last."""

    discovered: list[SearchResult] = []
    seen: set[str] = set()
    max_results = max((len(items) for items in results_by_query), default=0)
    for index in range(max_results):
        for items in results_by_query:
            if index >= len(items):
                continue
            item = items[index]
            canonical_url = _canonical_url(item.url)
            if canonical_url not in seen:
                seen.add(canonical_url)
                discovered.append(item)
    preferred = [item for item in discovered if not _is_social_or_forum(item.url)]
    if scope is not None and scope.mode == "single":
        def priority(item):
            publisher = publisher_scope(item.url)
            if publisher["publisher_jurisdiction"] in scope.countries:
                return 0 if publisher["publisher_regulator"] in scope.regulators else 1
            return 2
        preferred.sort(key=priority)  # Stable: preserve query coverage within tiers.
    selected = preferred[:MAX_FETCHED_PAGES_PER_TASK]
    # If every selected URL belongs to one publisher group but search supplied a
    # different non-social publisher, keep one fallback in the bounded set. This
    # preserves official priority while avoiding six guaranteed failures when a
    # single agency domain is inaccessible. No access restrictions are bypassed.
    if len(selected) > 1 and len({_source_group(item.url) for item in selected}) == 1:
        selected_group = _source_group(selected[0].url)
        fallback = next(
            (item for item in preferred[MAX_FETCHED_PAGES_PER_TASK:]
             if _source_group(item.url) != selected_group),
            None,
        )
        if fallback is not None:
            selected[-1] = fallback
    deprioritized = [item for item in discovered if _is_social_or_forum(item.url)]
    return (selected + deprioritized)[:MAX_FETCHED_PAGES_PER_TASK]


class ResearchAgent:
    name = AgentName.RESEARCH

    def __init__(
        self,
        llm_provider: LLMProvider | None,
        search_provider: SearchProvider | None,
        fetch_provider: FetchProvider,
        *,
        reasoning_llm_provider: LLMProvider | None = None,
        reasoning_retry_llm_provider: LLMProvider | None = None,
        max_model_attempts: int = DEFAULT_RESEARCH_MAX_ATTEMPTS,
        reasoning_context_characters: int = DEFAULT_RESEARCH_CONTEXT_CHARACTERS,
        search_unavailable_reason: str | None = None,
    ) -> None:
        self._model = (
            ResearchModel(
                llm_provider,
                max_model_attempts,
                reasoning_provider=reasoning_llm_provider,
                truncation_retry_provider=reasoning_retry_llm_provider,
            )
            if llm_provider is not None
            else None
        )
        self._search = search_provider
        self._fetch = fetch_provider
        self._reasoning_context_characters = reasoning_context_characters
        self._search_unavailable_reason = search_unavailable_reason

    @classmethod
    def from_env(cls) -> "ResearchAgent":
        llm_provider: LLMProvider | None
        reasoning_llm_provider: LLMProvider | None
        retry_llm_provider: LLMProvider | None
        try:
            base = DeepSeekConfig.from_env()
        except ValueError:
            llm_provider = None
            reasoning_llm_provider = None
            retry_llm_provider = None
        else:
            planner_config = replace(
                base,
                max_tokens=DEFAULT_RESEARCH_MAX_OUTPUT_TOKENS,
                reasoning_effort="none",
            )
            reasoning_config = replace(
                base,
                max_tokens=DEFAULT_RESEARCH_REASONING_MAX_OUTPUT_TOKENS,
                reasoning_effort="none",
            )
            retry_config = replace(
                base,
                max_tokens=RESEARCH_TRUNCATION_RETRY_MAX_OUTPUT_TOKENS,
                reasoning_effort="none",
            )
            llm_provider = DeepSeekProvider(planner_config)
            reasoning_llm_provider = DeepSeekProvider(reasoning_config)
            retry_llm_provider = DeepSeekProvider(retry_config)
        try:
            search_provider: SearchProvider | None = BraveSearchProvider(
                BraveSearchConfig.from_env()
            )
            unavailable = None
        except SearchProviderUnavailable:
            search_provider = None
            unavailable = "BRAVE_API_KEY is not configured"
        return cls(
            llm_provider,
            search_provider,
            SafeHttpFetcher(),
            reasoning_llm_provider=reasoning_llm_provider,
            reasoning_retry_llm_provider=retry_llm_provider,
            search_unavailable_reason=unavailable,
        )

    def execute(self, context: ExecutionContext) -> AgentResult:
        if self._model is None:
            return self._failure(
                AgentStatus.BLOCKED,
                "Research reasoning provider is unavailable",
                "reasoning_provider_unavailable",
            )
        raw_document_output = context.agent_outputs.get(AgentName.DOCUMENT)
        document_output = compact_document_output_for_research(raw_document_output)
        document_handoff_compacted = bool(
            raw_document_output and document_output
            and len(document_output) < len(raw_document_output)
        )
        # Document already contains extracted supplied records. Do not duplicate
        # them; support direct supplied inputs when no Document output exists.
        supplied_inputs = context.provided_inputs if not document_output else None
        planner_key = "planner:" + hashlib.sha256(
            (context.task_text + "\n" + (document_output or "") + "\n"
             + json.dumps(supplied_inputs, ensure_ascii=False, sort_keys=True)).encode("utf-8")
        ).hexdigest()
        plan_call = context._research_cache.get(planner_key)
        if plan_call is None:
            try:
                plan_call = self._model.plan(
                    context.task_text, document_output, provided_inputs=supplied_inputs
                )
            except ResearchContextError:
                return self._failure(
                    AgentStatus.ERROR, "Research planner upstream context exceeds its budget",
                    "planner_upstream_context_exceeds_budget",
                    warnings=["Supplied records could not fit; Research planning was not called"],
                )
            except ResearchModelError as exc:
                return self._failure(
                    AgentStatus.ERROR,
                    "Research planner failed",
                    f"planner_{exc.code}",
                    exc.metadata(),
                    warnings=[
                        "Jurisdiction review: the generated search plan contradicted the requested jurisdiction; "
                        "Research stopped before search and no applicable requirements were verified."
                    ] if any(d.get("category") == "jurisdiction_validation_failure"
                             for d in exc.attempt_diagnostics) else [],
                )
            context._research_cache[planner_key] = plan_call
        plan = plan_call.value
        assert isinstance(plan, ResearchPlan)
        if not plan.research_needed:
            return AgentResult(
                agent=self.name,
                status=AgentStatus.SKIPPED,
                error=plan.reason,
                metadata={"reason": "research_not_needed", "plan": plan.model_dump()},
            )
        if not plan.search_queries:
            return self._failure(
                AgentStatus.BLOCKED,
                "Research was requested but the planner produced no search queries",
                "no_search_queries",
            )
        if self._search is None:
            return self._failure(
                AgentStatus.BLOCKED,
                self._search_unavailable_reason or "Search provider is unavailable",
                "search_provider_unavailable",
            )

        queries = list(dict.fromkeys(plan.search_queries))[:MAX_RESEARCH_QUERIES]
        warnings: list[str] = compact_warning_messages(context.warnings)
        if document_handoff_compacted:
            warnings.append(
                "Research used a compact validated Document handoff; full extracted "
                "source text remains in the saved Document result."
            )
        if document_output and len(document_output) > MAX_PLANNER_CONTEXT_CHARACTERS:
            warnings.append(
                "Research planning received a bounded prefix of Document output; "
                "the complete output is reserved in synthesis context or synthesis is blocked"
            )
        results_by_query: list[list[SearchResult]] = []
        for query in queries:
            cache_key = "search:" + query
            results = context._research_cache.get(cache_key)
            if results is None:
                try:
                    results = self._search.search(query, MAX_SEARCH_RESULTS_PER_QUERY)
                except Exception:
                    warnings.append(f"Public web search failed for query: {query}")
                    results = None
                else:
                    context._research_cache[cache_key] = results
            if results is not None:
                results_by_query.append(results)
        candidates = _select_candidates(results_by_query, requested_scope(context.task_text))
        if not candidates:
            return self._failure(
                AgentStatus.BLOCKED,
                "Public web search returned no candidate sources",
                "no_search_results",
                {"warnings": warnings},
                warnings,
            )

        research_sources: list[ResearchSource] = []
        fetched_by_id: dict[str, FetchedSource] = {}
        seen_retrieved_urls: set[str] = set()
        for index, candidate in enumerate(candidates, start=1):
            source_id = f"web-{index}"
            cache_key = "fetch:" + candidate.url
            fetched = context._research_cache.get(cache_key)
            fetch_error: FetchError | None = None
            if fetched is None:
                try:
                    fetched = self._fetch.fetch(candidate.url)
                except FetchError as exc:
                    fetch_error = exc
                except Exception:
                    fetch_error = FetchError(
                        "fetch_provider_error", "Webpage fetch provider failed"
                    )
                else:
                    context._research_cache[cache_key] = fetched
            if fetched is not None and fetch_error is None:
                retrieved_key = _canonical_url(fetched.url)
                if retrieved_key in seen_retrieved_urls:
                    fetch_error = FetchError(
                        "duplicate_retrieved_url", "Duplicate retrieved webpage"
                    )
                else:
                    seen_retrieved_urls.add(retrieved_key)
            if fetch_error is not None:
                if fetch_error.code == "duplicate_retrieved_url":
                    warnings.append(
                        f"Source {source_id} resolved to an already selected webpage; "
                        "duplicate evidence was omitted"
                    )
                else:
                    warnings.append(
                        f"Source {source_id} could not be fetched ({fetch_error.code})"
                    )
            elif fetched.truncated:
                warnings.append(
                    f"Source {source_id} webpage text was truncated to its safety limit"
                )
            research_source = ResearchSource(
                source_id=source_id,
                title=(
                    (fetched.title or candidate.title)
                    if fetch_error is None and fetched is not None
                    else candidate.title
                ),
                url=(
                    fetched.url
                    if fetch_error is None and fetched is not None
                    else candidate.url
                ),
                search_title=candidate.title,
                search_url=candidate.url,
                snippet=candidate.snippet,
                rank=candidate.rank,
                provider=candidate.provider,
                query=candidate.query,
                quality_hint=_quality_hint(
                    fetched.url
                    if fetch_error is None and fetched is not None
                    else candidate.url
                ),
                fetched=fetched is not None and fetch_error is None,
                fetch_error=fetch_error.code if fetch_error else None,
                retrieved_url=fetched.url if fetched is not None else None,
                content_type=fetched.content_type if fetched is not None else None,
                content_truncated=fetched.truncated if fetched is not None else False,
                page_count=fetched.page_count if fetched is not None else None,
                pages_extracted=fetched.pages_extracted if fetched is not None else None,
                **publisher_scope(fetched.url if fetch_error is None and fetched is not None else candidate.url),
            )
            research_sources.append(research_source)
            if fetched is not None and fetch_error is None:
                fetched_by_id[source_id] = fetched

        if not fetched_by_id:
            source_diagnostics = [
                {
                    "source_id": item.source_id,
                    "url": item.url,
                    "quality_hint": item.quality_hint,
                    "fetched": item.fetched,
                    "fetch_error": item.fetch_error,
                    "content_type": item.content_type,
                }
                for item in research_sources
            ]
            fetch_failure_counts: dict[str, int] = {}
            for item in research_sources:
                code = item.fetch_error or "unknown"
                fetch_failure_counts[code] = fetch_failure_counts.get(code, 0) + 1
            return self._failure(
                AgentStatus.ERROR,
                "No usable public webpage evidence could be retrieved",
                "no_usable_web_evidence",
                {
                    "source_diagnostics": source_diagnostics,
                    "fetch_failure_counts": fetch_failure_counts,
                },
                warnings,
            )
        if len(fetched_by_id) < len(research_sources):
            warnings.append(
                f"{len(research_sources) - len(fetched_by_id)} selected source(s) "
                "failed or were duplicate; "
                "available public evidence was preserved"
            )
        official = "official_government_or_regulator"
        if (
            any(source.quality_hint == official for source in research_sources)
            and not any(
                source.fetched and source.quality_hint == official
                for source in research_sources
            )
        ):
            warnings.append(
                "Selected official/regulator sources could not be retrieved; "
                "other sources cannot verify the authority's own wording"
            )

        try:
            prepared = prepare_research_context(
                context.task_text,
                plan,
                research_sources,
                fetched_by_id,
                warnings,
                self._reasoning_context_characters,
                document_output=document_output,
                provided_inputs=supplied_inputs,
            )
        except ResearchContextError:
            return self._failure(
                AgentStatus.ERROR, "Research upstream context exceeds its synthesis budget",
                "upstream_context_exceeds_budget",
                warnings=[*warnings, "Complete upstream records could not fit; synthesis was not called and no fields were silently omitted"],
            )
        except ValueError:
            return self._failure(
                AgentStatus.ERROR,
                "Research reasoning context could not be prepared safely",
                "context_preparation_failed",
                warnings=warnings,
            )
        reasoning_key = "reasoning:" + hashlib.sha256(
            (RESEARCH_PROMPT_SHA256 + "\n" + prepared.user_prompt).encode("utf-8")
        ).hexdigest()
        reasoning_call = context._research_cache.get(reasoning_key)
        if reasoning_call is None:
            try:
                reasoning_call = self._model.reason(prepared, research_sources)
            except ResearchModelError as exc:
                if exc.partial_value is not None:
                    salvaged, salvage_counts = salvage_validated_reasoning(
                        exc.partial_value, research_sources, prepared.internal_sources
                    )
                    if salvaged is not None:
                        salvage_warnings = [
                            "Research returned partial validated evidence; unsupported findings and citations were excluded.",
                            "Current external coverage is incomplete; review the retained evidence and unresolved questions.",
                        ]
                        salvage_all_warnings = list(dict.fromkeys([
                            *warnings, *prepared.warnings, *salvaged.warnings,
                            *salvage_warnings,
                        ]))
                        attempt_detail = [
                            {
                                key: item.get(key)
                                for key in (
                                    "attempt", "category", "finish_reason",
                                    "prompt_tokens", "completion_tokens",
                                    "total_tokens", "output_budget",
                                )
                                if key in item
                            }
                            for item in exc.attempt_diagnostics
                        ]
                        reasoning_model = (
                            exc.partial_response.model
                            if exc.partial_response is not None else "unknown"
                        )
                        output = ResearchOutput(
                            plan=plan,
                            jurisdiction_scope=requested_scope(context.task_text),
                            summary=salvaged.summary,
                            findings=salvaged.findings,
                            evidence=salvaged.evidence,
                            unresolved_questions=salvaged.unresolved_questions,
                            conflicting_information=salvaged.conflicting_information,
                            sources=research_sources,
                            internal_sources=list(prepared.internal_sources),
                            finding_provenance=finding_provenance(
                                salvaged, prepared.internal_sources
                            ),
                            warnings=salvage_all_warnings,
                            metadata=ResearchMetadata(
                                prompt_version=RESEARCH_PROMPT_VERSION,
                                prompt_sha256=RESEARCH_PROMPT_SHA256,
                                planner_model=plan_call.response.model,
                                reasoning_model=reasoning_model,
                                planner_attempts=plan_call.attempts,
                                reasoning_attempts=exc.attempts,
                                planner_prompt_tokens=_safe_token_count(
                                    plan_call.usage.prompt_tokens
                                ),
                                planner_completion_tokens=_safe_token_count(
                                    plan_call.usage.completion_tokens
                                ),
                                planner_total_tokens=_safe_token_count(
                                    plan_call.usage.total_tokens
                                ),
                                reasoning_prompt_tokens=_safe_token_count(
                                    exc.usage.prompt_tokens
                                ),
                                reasoning_completion_tokens=_safe_token_count(
                                    exc.usage.completion_tokens
                                ),
                                reasoning_total_tokens=_safe_token_count(
                                    exc.usage.total_tokens
                                ),
                                reasoning_output_budget=self._model.reasoning_output_budget,
                                reasoning_retry_output_budget=(
                                    self._model.truncation_retry_output_budget
                                ),
                                truncation_retry_used=any(
                                    item.get("category") == "completion_truncated"
                                    for item in exc.attempt_diagnostics
                                ),
                                reasoning_attempts_detail=attempt_detail,
                                queries_executed=len(queries),
                                pages_selected=len(research_sources),
                                pages_fetched=len(fetched_by_id),
                                reasoning_context_characters=len(prepared.user_prompt),
                                reasoning_context_truncated=prepared.truncated,
                                document_context_supplied=prepared.document_context_supplied,
                                provided_inputs_supplied=prepared.provided_inputs_supplied,
                            ),
                        )
                        return AgentResult(
                            agent=self.name,
                            status=AgentStatus.ERROR,
                            output=json.dumps(
                                output.model_dump(mode="json"),
                                ensure_ascii=False,
                                sort_keys=True,
                                separators=(",", ":"),
                            ),
                            error=(
                                "Research returned partial validated evidence; "
                                "unsupported findings were excluded"
                            ),
                            warnings=salvage_all_warnings,
                            metadata={
                                "reason": "partial_evidence",
                                "validation_category": "provenance_validation_failure",
                                "attempts": exc.attempts,
                                "partial_salvage": salvage_counts,
                                "attempt_diagnostics": exc.attempt_diagnostics,
                                "source_diagnostics": [
                                    {
                                        "source_id": source.source_id,
                                        "url": source.url,
                                        "quality_hint": source.quality_hint,
                                        "fetched": source.fetched,
                                        "fetch_error": source.fetch_error,
                                        "content_type": source.content_type,
                                    }
                                    for source in research_sources
                                ],
                            },
                        )
                return self._failure(
                    AgentStatus.ERROR,
                    "Research evidence reasoning failed",
                    f"reasoning_{exc.code}",
                    {
                        **exc.metadata(),
                        "planner_prompt_tokens": _safe_token_count(
                            plan_call.usage.prompt_tokens
                        ),
                        "planner_completion_tokens": _safe_token_count(
                            plan_call.usage.completion_tokens
                        ),
                        "planner_total_tokens": _safe_token_count(
                            plan_call.usage.total_tokens
                        ),
                        "reasoning_prompt_tokens": _safe_token_count(
                            exc.usage.prompt_tokens
                        ),
                        "reasoning_completion_tokens": _safe_token_count(
                            exc.usage.completion_tokens
                        ),
                        "reasoning_total_tokens": _safe_token_count(
                            exc.usage.total_tokens
                        ),
                        "reasoning_output_budget": self._model.reasoning_output_budget,
                        "reasoning_retry_output_budget": (
                            self._model.truncation_retry_output_budget
                        ),
                        "queries_executed": len(queries),
                        "pages_selected": len(research_sources),
                        "pages_fetched": len(fetched_by_id),
                    },
                    list(dict.fromkeys([*warnings, *prepared.warnings])),
                )
            context._research_cache[reasoning_key] = reasoning_call
        reasoning = reasoning_call.value
        assert isinstance(reasoning, ResearchReasoning)
        combined_warnings = list(
            dict.fromkeys([*warnings, *prepared.warnings, *reasoning.warnings])
        )
        combined_warnings.extend(introduced_gender_warning(
            reasoning.model_dump_json(), prepared.user_prompt,
            has_records=bool(prepared.internal_sources),
        ))
        narrative = "\n".join([
            reasoning.summary, *reasoning.warnings, *reasoning.unresolved_questions,
            *(finding.statement for finding in reasoning.findings),
            *(evidence.fact for evidence in reasoning.evidence),
            *(conflict.description for conflict in reasoning.conflicting_information),
        ])
        combined_warnings.extend(unknown_narrative_reference_warning(
            narrative, {source.source_id for source in research_sources},
        ))
        output = ResearchOutput(
            plan=plan,
            jurisdiction_scope=requested_scope(context.task_text),
            summary=reasoning.summary,
            findings=reasoning.findings,
            evidence=reasoning.evidence,
            unresolved_questions=reasoning.unresolved_questions,
            conflicting_information=reasoning.conflicting_information,
            sources=research_sources,
            internal_sources=list(prepared.internal_sources),
            finding_provenance=finding_provenance(reasoning, prepared.internal_sources),
            warnings=combined_warnings,
            metadata=ResearchMetadata(
                prompt_version=RESEARCH_PROMPT_VERSION,
                prompt_sha256=RESEARCH_PROMPT_SHA256,
                planner_model=plan_call.response.model,
                reasoning_model=reasoning_call.response.model,
                planner_attempts=plan_call.attempts,
                reasoning_attempts=reasoning_call.attempts,
                planner_prompt_tokens=_safe_token_count(plan_call.usage.prompt_tokens),
                planner_completion_tokens=_safe_token_count(
                    plan_call.usage.completion_tokens
                ),
                planner_total_tokens=_safe_token_count(plan_call.usage.total_tokens),
                reasoning_prompt_tokens=_safe_token_count(
                    reasoning_call.usage.prompt_tokens
                ),
                reasoning_completion_tokens=(
                    _safe_token_count(reasoning_call.usage.completion_tokens)
                ),
                reasoning_total_tokens=_safe_token_count(
                    reasoning_call.usage.total_tokens
                ),
                reasoning_output_budget=reasoning_call.output_budget,
                reasoning_retry_output_budget=(
                    self._model.truncation_retry_output_budget
                ),
                truncation_retry_used=reasoning_call.truncation_retry_used,
                response_repair=reasoning_call.repair,
                reasoning_attempts_detail=list(reasoning_call.attempts_detail),
                queries_executed=len(queries),
                pages_selected=len(research_sources),
                pages_fetched=len(fetched_by_id),
                reasoning_context_characters=len(prepared.user_prompt),
                reasoning_context_truncated=prepared.truncated,
                document_context_supplied=prepared.document_context_supplied,
                provided_inputs_supplied=prepared.provided_inputs_supplied,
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
                "output_schema": "ResearchOutput",
                "prompt_version": RESEARCH_PROMPT_VERSION,
                "prompt_sha256": RESEARCH_PROMPT_SHA256,
                "queries_executed": len(queries),
                "pages_fetched": len(fetched_by_id),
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
