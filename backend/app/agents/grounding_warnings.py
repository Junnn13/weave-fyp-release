"""Narrow review signals, not semantic entailment or automatic corrections."""

from __future__ import annotations

import re


_GENDERED = re.compile(r"\b(?i:she|her|hers|he|him|his)\b|\b(?:Mr|Mrs|Ms)\b")
_WEB_REFERENCE = re.compile(r"(?<![\w:])web-\d+\b")


def unknown_narrative_reference_warning(text: str, known_source_ids: set[str]) -> list[str]:
    """Flag undeclared web IDs in prose without repairing or scoring claims."""
    unknown = sorted(set(_WEB_REFERENCE.findall(text)) - known_source_ids)
    if not unknown:
        return []
    return [
        "Grounding review: narrative mentions source IDs absent from the selected source catalog "
        f"({', '.join(unknown)}). These mentions are not validated citations."
    ]


def introduced_gender_warning(output: str, supplied_context: str, *, has_records: bool) -> list[str]:
    """Warn only about new gender terms in record-based work.

    Presence anywhere upstream suppresses the signal; attribution is deliberately
    not guessed. A warning requests review and never declares a claim false.
    """
    if not has_records:
        return []
    supplied = {match.group().lower() for match in _GENDERED.finditer(supplied_context)}
    introduced = sorted({match.group().lower() for match in _GENDERED.finditer(output)} - supplied)
    if not introduced:
        return []
    return [
        "Grounding review: gendered terms absent from the supplied context were introduced "
        f"({', '.join(introduced)}). Confirm attribution before using this record-based output."
    ]
