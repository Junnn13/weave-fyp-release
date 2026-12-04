"""Experimental v0.5 revision 1: source requirements, never production-selected.

Distinct from the preserved 2026-10-13 rejected Drafting specialist.
"""
from __future__ import annotations
import hashlib
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from app.llm.base import LLMProvider
from app.routing.router_v04_experimental import capability_route_decision, judge_user_prompt
from app.schemas.classification import ClassificationResult
from app.schemas.routing import RouteDecision

ROUTER_VERSION = 'experimental-router-v0.5-information-requirements-r1'
PROMPT_VERSION = 'information-requirements-v05-r1-2026-11-09'
SYSTEM_PROMPT = """You are an experimental Weave capability router. Select only capabilities necessary for the requested work. Human supervision, professional title and the identity of the initiator do not select capabilities. TRIBE is secondary context; inspect the task requirements independently.

Separate three questions before deciding:
1. What task-specific information must be consumed, and is it supplied/internal?
2. What additional facts or authoritative evaluation criteria are necessary but unavailable in that supplied information?
3. What substantive written output must actually be composed?

DOCUMENT: consume supplied/internal documents, structured data, case/customer records, policies, or other task-specific business information. The task can require these inputs even if they have not literally been uploaded yet. Do not confuse missing input availability with absence of a required capability. Do not invent internal records for a generic public-information request. Transmission or system mutation alone is not consumption.

RESEARCH: retrieve necessary missing public/external information. A task can require an outside criterion in addition to an internal document: determine whether the requested assessment actually needs an authoritative rule, standard, current fact or comparison source not supplied. A research verb is not necessary when this information gap follows from the requested verification. Conversely, domain words such as legal, compliance or regulation do not establish a gap by themselves. If relevant facts and criteria are already supplied, or scope is explicitly supplied-materials-only, do not add Research. Internal interpretation or composition alone is insufficient. Distinguish work requested now from a decision about possible later investigation. Do not treat live authenticated account operations as public research merely because a system is external.

DRAFTING: substantive composition, synthesis, rewriting or explanatory communication required by the requested deliverable. Do not add it solely for factual values, extracted fields, structured rows, literal copying/forwarding, an unelaborated decision, or a system action. Evaluate the actual output requirement separately from information retrieval.

Unsupported side effects such as submitting, calling, authorising or changing account records do not create agents. Supported information work requested before those actions still counts. A task may be a narrative description of recurring work; assess its stated work requirements rather than discarding it only because it is not phrased as an imperative. Do not invent extra deliverables. All eight subsets including empty are permitted. Canonical order is Document, Research, Drafting.

Return JSON with exactly these seven fields: needs_document, needs_research, needs_drafting, unsupported_side_effect_requested (all JSON booleans), document_reason, research_reason, drafting_reason (all nonempty strings). Reasons must identify the necessary input, missing outside information if any, and requested output respectively. Do not output any other fields.
"""
PROMPT_SHA256 = hashlib.sha256(SYSTEM_PROMPT.encode()).hexdigest()


class InformationRequirementsResult(BaseModel):
    model_config = ConfigDict(extra='forbid')
    needs_document: StrictBool
    needs_research: StrictBool
    needs_drafting: StrictBool
    unsupported_side_effect_requested: StrictBool
    document_reason: str = Field(min_length=1)
    research_reason: str = Field(min_length=1)
    drafting_reason: str = Field(min_length=1)


def route_v05_information_requirements(
    task_text: str, labels: ClassificationResult, provider: LLMProvider
) -> RouteDecision:
    """One uncached provider call, validated before constructing the typed route.

    Errors propagate to the evaluation boundary; no fallbacks or retries.
    """
    context = labels.model_dump(mode='json')
    response = provider.complete_json(system_prompt=SYSTEM_PROMPT,
                                      user_prompt=judge_user_prompt(task_text, context))
    result = InformationRequirementsResult.model_validate_json(response.content)
    reasoning = '; '.join((
        f'needs_document={str(result.needs_document).lower()}: {result.document_reason}',
        f'needs_research={str(result.needs_research).lower()}: {result.research_reason}',
        f'needs_drafting={str(result.needs_drafting).lower()}: {result.drafting_reason}',
        f'unsupported_side_effect_requested={str(result.unsupported_side_effect_requested).lower()}',
    ))
    decision = capability_route_decision(result.needs_document,result.needs_research,
                                         result.needs_drafting,reasoning=reasoning)
    return decision.model_copy(update={'router_version':ROUTER_VERSION})
