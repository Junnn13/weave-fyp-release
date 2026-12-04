"""One experimental v0.5.1 revision; only Research and output instructions change."""
from __future__ import annotations

import hashlib

from app.llm.base import LLMProvider
from app.routing.router_v04_experimental import capability_route_decision, judge_user_prompt
from app.routing.router_v05_information_requirements import (
    InformationRequirementsResult,
    SYSTEM_PROMPT as V05_SYSTEM_PROMPT,
)
from app.schemas.classification import ClassificationResult
from app.schemas.routing import RouteDecision

ROUTER_VERSION = 'experimental-router-v0.5.1-information-requirements-r1'
PROMPT_VERSION = 'information-requirements-v051-r1-2026-11-09'

RESEARCH_INSTRUCTIONS = """RESEARCH: retrieve necessary public/external information not supplied with the task. Ask whether the requested answer can be grounded in the supplied information alone. If it depends on an outside fact or applicable legal/regulatory requirement that is not supplied, select Research to obtain that missing information, even when the request implies the need through assessment, review or advice rather than explicitly asking to search. Internal case facts or a document to review do not themselves supply the outside rules needed to assess them. Do not assume that necessary external criteria are supplied merely because no research verb appears. Conversely, legal, compliance or regulatory vocabulary alone does not establish a missing-information requirement. If relevant facts and criteria are already supplied, or scope is explicitly supplied-materials-only, do not add Research. Internal interpretation or composition alone is insufficient. Distinguish work requested now from a decision about possible later investigation. Do not treat live authenticated account operations as public research merely because a system is external."""

OUTPUT_INSTRUCTIONS = """Return one JSON object only, with exactly the following seven keys and JSON types. This object illustrates the schema, not the capability decisions; choose the actual boolean values for the task:
{"needs_document": false, "needs_research": false, "needs_drafting": false, "unsupported_side_effect_requested": false, "document_reason": "brief input reason", "research_reason": "brief missing-information reason", "drafting_reason": "brief output reason"}
Use JSON true/false, never strings, for all four flags. Use nonempty strings for the three reasons. Keep the reason key names exactly document_reason, research_reason and drafting_reason. Do not rename them, add response-format metadata, add other fields, use a wrapper, or include markdown. Reasons must identify the necessary input, missing outside information if any, and requested output respectively.
"""

# Preserve every other prompt byte from v0.5. No task-specific exceptions.
_prefix, _research_and_rest = V05_SYSTEM_PROMPT.split('RESEARCH: ', 1)
_old_research, _rest = _research_and_rest.split('\n\nDRAFTING:', 1)
_unchanged_rest, _old_output = _rest.split('Return JSON with exactly these seven fields:', 1)
SYSTEM_PROMPT = (
    _prefix + RESEARCH_INSTRUCTIONS + '\n\nDRAFTING:'
    + _unchanged_rest + OUTPUT_INSTRUCTIONS
)
PROMPT_SHA256 = hashlib.sha256(SYSTEM_PROMPT.encode()).hexdigest()


def route_v051_information_requirements(
    task_text: str, labels: ClassificationResult, provider: LLMProvider
) -> RouteDecision:
    """One real provider call; unchanged strict v0.5 validation, no retries/repair."""
    response = provider.complete_json(
        system_prompt=SYSTEM_PROMPT,
        user_prompt=judge_user_prompt(task_text, labels.model_dump(mode='json')),
    )
    result = InformationRequirementsResult.model_validate_json(response.content)
    reasoning = '; '.join((
        f'needs_document={str(result.needs_document).lower()}: {result.document_reason}',
        f'needs_research={str(result.needs_research).lower()}: {result.research_reason}',
        f'needs_drafting={str(result.needs_drafting).lower()}: {result.drafting_reason}',
        f'unsupported_side_effect_requested={str(result.unsupported_side_effect_requested).lower()}',
    ))
    decision = capability_route_decision(
        result.needs_document, result.needs_research, result.needs_drafting,
        reasoning=reasoning,
    )
    return decision.model_copy(update={'router_version': ROUTER_VERSION})
