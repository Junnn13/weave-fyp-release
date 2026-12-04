"""Reader-facing warning consolidation while retaining saved detail."""
from __future__ import annotations

import re
from app.agents.warning_compaction import compact_warning_messages

_MATERIAL = re.compile(
    r"official|could not be retrieved|could not be fetched|unable to retrieve|no usable|not verified|unverified|"
    r"not established|incomplete|missing|unresolved|conflict|jurisdiction|requested page|requested section|"
    r"section_not_found|page_unavailable|task_index_limit|file_count_limit|context omitted|context was truncated|"
    r"partial|no source|no document|extraction failed|failed to extract|not processed|not found in supplied",
    re.I,
)
_COVERAGE_STRICT = re.compile(
    r"PDF page|image/embedded|image/annotation|OCR|no embedded text|physical page|page numbers|"
    r"headers, footers|nested tables|only partially extracted|partial extraction",
    re.I,
)
_COVERAGE = re.compile(
    r"only selected sections|selected sections|omitted sections|extraction was truncated|extraction is limited|"
    r"source-index|safety limit|partial extraction",
    re.I,
)
_TECHNICAL = re.compile(
    r"grounding review|no email was sent|external action|human review|review required|task fulfilment|"
    r"compact validated|handoff|duplicate evidence|provider|model|attempt|warning|fulfilment|technical|"
    r"saved task record|not proof",
    re.I,
)


def _key(text: str) -> str:
    value = text.lower()
    value = re.sub(r"\b(?:web|doc|drafting|research|route)-\w+\b", "<ref>", value)
    value = re.sub(r"\b[\w .()-]+\.(?:pdf|docx|txt|csv|md|json)\b", "<file>", value)
    value = re.sub(r"\d+", "N", value)
    value = re.sub(r"\s+", " ", value).strip(" .;:")
    return value


def _short(text: str, limit: int = 260) -> str:
    value = re.sub(r"\s+", " ", text).strip()
    return value if len(value) <= limit else value[: limit - 1].rstrip() + "…"


def _semantic(text: str) -> str:
    value = text.lower()
    if ("image/annotation" in value or "image/embedded" in value or "ocr" in value) and ("page" in value or "pdf" in value):
        return "coverage:images"
    if "web sources are provided text only" in value or ("publisher jurisdiction" in value and "not established" in value):
        return "material:web-source-status"
    if "jurisdiction" in value and ("unresolved" in value or "do not infer" in value or "missing evidence" in value):
        return "material:jurisdiction"
    if "jurisdiction" in value and ("publisher only" in value or "metadata describes the publisher" in value or ("official host" in value and "publisher" in value)):
        return "material:jurisdiction-metadata"
    if "do not include the number of affected individuals" in value:
        return "coverage:email-safety"
    if "http 403" in value and ("mda" in value or "medical device authority" in value):
        return "material:mda-access"
    if "document reasoning context was truncated" in value or "analysis context omitted" in value:
        return "material:document-context"
    if "reasoning context was truncated" in value or "the research context was truncated" in value:
        return "material:reasoning-truncated"
    if "checklist reflects only" in value or "only selected sections" in value or "only selected source sections" in value or "selected sections were" in value or "only selected sections were supplied" in value:
        return "material:selected-sections"
    if "partial result" in value or "validated earlier-stage findings" in value:
        return "material:partial"
    if "page numbers are unavailable" in value or "200,000 characters" in value:
        return "coverage:docx-pagination"
    if "research output is partial" in value or "research returned partial validated evidence" in value:
        return "material:research-partial"
    if ("only fetched source" in value or "only retrieved public source" in value) and ("different document" in value or "guidance catalogue" in value):
        return "material:only-fetched-different-source"
    if "72-hour" in value and "7-day" in value:
        return "material:secondary-deadlines"
    if "could not be fetched" in value or "failed or were duplicate" in value:
        return "material:fetch-failures"
    return ""


def summarize_warnings(warnings: list[str], *, material_extra: list[str] | None = None) -> dict:
    cleaned = compact_warning_messages([str(item) for item in warnings if str(item).strip()], max_unique=120)
    material: list[str] = []
    coverage: list[str] = []
    technical: list[str] = []
    seen: set[str] = set()
    seen_semantic: set[str] = set()
    fetched_failures = 0
    per_file_selected: list[str] = []
    for warning in cleaned:
        text = re.sub(r"\s+", " ", warning).strip()
        if not text:
            continue
        if re.match(r"^source web-\d+ could not be fetched", text, re.I):
            fetched_failures += 1
            continue
        if re.match(r"^\d+ selected source\(s\) failed or were duplicate", text, re.I):
            continue
        match = re.match(r"^(.+?): only selected sections were provided", text, re.I)
        if match:
            per_file_selected.append(match.group(1))
            continue
        key = _key(text)
        semantic = _semantic(text)
        if (semantic and semantic in seen_semantic) or key in seen:
            continue
        seen.add(key)
        if semantic:
            seen_semantic.add(semantic)
        if _COVERAGE_STRICT.search(text):
            bucket = "coverage"
        elif semantic.startswith("material:"):
            bucket = "material"
        elif _MATERIAL.search(text):
            bucket = "material"
        elif _COVERAGE.search(text):
            bucket = "coverage"
        elif _TECHNICAL.search(text):
            bucket = "technical"
        else:
            bucket = "coverage"
        {"material": material, "coverage": coverage, "technical": technical}[bucket].append(_short(text))
    for item in material_extra or []:
        text = re.sub(r"\s+", " ", str(item)).strip()
        if not text:
            continue
        key = _key(text)
        semantic = _semantic(text)
        if (semantic and semantic in seen_semantic) or key in seen:
            continue
        seen.add(key)
        if semantic:
            seen_semantic.add(semantic)
        material.append(_short(text))
    if fetched_failures:
        material.append(f"{fetched_failures} selected public source(s) could not be fetched; unavailable source wording was not treated as verified evidence.")
    if per_file_selected and "material:selected-sections" not in seen_semantic:
        names = ", ".join(per_file_selected[:4])
        suffix = f" and {len(per_file_selected) - 4} more" if len(per_file_selected) > 4 else ""
        material.append(f"Only selected sections were available for {names}{suffix}; omitted sections may affect the answer.")
    if len(material) > 6:
        extra = len(material) - 6
        material = material[:6] + [f"{extra} further material limitation(s) remain in the saved task record."]
    if len(coverage) > 4:
        extra = len(coverage) - 4
        coverage = coverage[:4] + [f"{extra} further coverage notice(s) remain in the saved task record."]
    if len(technical) > 4:
        extra = len(technical) - 4
        technical = technical[:4] + [f"{extra} further technical notice(s) remain in the saved task record."]
    return {
        "material": list(dict.fromkeys(material)),
        "coverage": list(dict.fromkeys(coverage)),
        "technical": list(dict.fromkeys(technical)),
        "total": len(warnings),
        "shown": len(material) + len(coverage) + len(technical),
    }
