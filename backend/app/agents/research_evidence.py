"""Deterministic internal evidence identities; no model inference or URL mapping."""
from __future__ import annotations

import json
from typing import Any

from pydantic import ValidationError

from app.schemas.document import DocumentOutput
from app.schemas.research import (
    ResearchFindingProvenance, ResearchInternalSource, ResearchReasoning,
)


def internal_evidence_catalog(
    document_output: str | None, provided_inputs: dict[str, Any] | None,
) -> tuple[ResearchInternalSource, ...]:
    if document_output:
        try:
            document = DocumentOutput.model_validate_json(document_output)
        except ValidationError:
            # Legacy partial contexts remain data, but cannot grant identities.
            return ()
        catalog: dict[str, ResearchInternalSource] = {}
        for source in document.sources:
            reference = "document:" + source.id
            if reference in catalog:
                raise ValueError("Ambiguous duplicate internal source identity")
            catalog[reference] = ResearchInternalSource(
                reference_id=reference, origin="document", source_id=source.id, facts=[],
            )
        if document.reasoning:
            facts = [(fact.statement, fact.source_ids) for fact in document.reasoning.relevant_facts if fact.basis == "source"]
            facts += [(fact.fact, [fact.source_id]) for fact in document.reasoning.evidence if fact.basis == "source"]
            for statement, references in facts:
                for source_id in references:
                    item = catalog.get("document:" + source_id)
                    if item is None:
                        raise ValueError("Document fact references an unknown internal source")
                    if statement not in item.facts:
                        item.facts.append(statement)
        return tuple(catalog.values())
    # Without Document, preserve a literal serialization of each supplied record.
    # This is a data statement, not generated reasoning or a regulatory finding.
    return tuple(
        ResearchInternalSource(
            reference_id="provided_input:input:" + key,
            origin="provided_input", source_id="input:" + key,
            facts=[json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))],
        ) for key, value in sorted((provided_inputs or {}).items())
    )


def finding_provenance(
    reasoning: ResearchReasoning, internal: tuple[ResearchInternalSource, ...],
) -> list[ResearchFindingProvenance]:
    """Call only after validation. Does not assert entailment/legal correctness."""
    identities = {source.reference_id for source in internal}
    result = []
    for index, finding in enumerate(reasoning.findings):
        inside = [ref for ref in finding.supporting_source_ids if ref in identities]
        outside = [ref for ref in finding.supporting_source_ids if ref not in identities]
        if inside and outside:
            kind = "combined_inference"
        elif inside:
            kind = "internal_fact"
        elif finding.basis == "source_fact":
            kind = "external_fact"
        else:
            kind = "external_inference" if outside else "unreferenced_inference"
        result.append(ResearchFindingProvenance(
            finding_index=index, kind=kind,
            internal_reference_ids=inside, external_source_ids=outside,
        ))
    return result


def model_internal_catalog(
    internal: tuple[ResearchInternalSource, ...],
) -> list[dict[str, Any]]:
    """Match the frozen finding field's source_id vocabulary without aliases.

    Original identities remain explicit data; they are never accepted as an
    alternative model reference or remapped after generation.
    """
    return [
        {
            "source_id": source.reference_id,
            "origin": source.origin,
            "original_source_id": source.source_id,
            "facts": source.facts,
        }
        for source in internal
    ]
