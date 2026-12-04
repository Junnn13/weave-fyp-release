"""Deterministic request-fulfilment checks using validated structured output.

This module does not score legal correctness and never calls a provider. It only
checks whether the saved execution addressed the requested shape, whether current
official material was actually retrieved, and whether precise legal-looking claims
in the reader-facing text are supported by the recorded evidence.
"""
from __future__ import annotations

import json
import re
from typing import Any

_EMAIL = re.compile(r"\b(?:e-?mail|send(?:able)?(?:\s+it)?\s+to|write\s+(?:me\s+)?(?:an?\s+)?e-?mail|draft\s+(?:an?\s+)?e-?mail|message\s+to\s+my\s+(?:boss|manager))\b", re.I)
_CHECKLIST = re.compile(r"\bchecklist\b|\binspection\s+items?\b|\bchecks?\s+we\s+can\s+use\b", re.I)
_COMPARISON = re.compile(r"\b(?:compare|comparison|discrepanc(?:y|ies)|differences?|versus|vs\.?)\b", re.I)
_REPORT = re.compile(r"\b(?:report|briefing|memo|management\s+summary)\b", re.I)
_CONCISE = re.compile(r"\b(?:quick|brief|short|concise|just|only\s+need|main\s+points|important\s+things)\b", re.I)
_DOCUMENT_ONLY = re.compile(r"\b(?:using\s+only|only\s+the\s+(?:uploaded|attached)|no\s+need\s+to\s+(?:look|search|check)\s+online|don't\s+need\s+to\s+(?:search|look)|do\s+not\s+search|without\s+(?:external|online))\b", re.I)
_CURRENT = re.compile(r"\b(?:latest|current|newer|newest|up[ -]?to[ -]?date|official\s+(?:guidance|website|instructions?|versions?)|check\s+(?:online|the\s+(?:web|website))|look\s+(?:online|on\s+the\s+web)|search\s+(?:online|the\s+web))\b", re.I)
_SPECIFIC_PROVISION = re.compile(r"\b(?:section|s\.)\s?\d+[A-Z]?\b|\b(?:regulation|reg\.)\s?\d+[A-Z]?\b|\bwhich\s+parts?\b|\bprovisions?\b", re.I)
_BROWSE_LIMIT = re.compile(r"\b(?:cannot|can't|could\s+not|unable\s+to|no)\s+(?:browse|access\s+the\s+(?:web|internet)|check\s+online|search\s+online)\b|\bno\s+(?:live\s+)?(?:web|internet)\s+access\b", re.I)
_DEADLINE = re.compile(r"\b(?:within\s+)?\d{1,4}\s*[-\s]\s*(?:hours?|days?|weeks?|months?)\b", re.I)
_THRESHOLD = re.compile(r"\b\d{1,3}(?:,\d{3})+\b")
_MONEY = re.compile(r"\bRM\s?\d[\d,]*(?:\.\d+)?\b", re.I)
_SECTION = re.compile(r"\b(?:section|s\.)\s?\d+[A-Z]?\b", re.I)
_REG = re.compile(r"\b(?:regulation|reg\.)\s?\d+[A-Z]?\b", re.I)
_DRAFT_TYPE_MAP = {
    "email": "email", "message": "email", "report": "report", "memo": "report",
    "briefing": "report", "recommendation": "report", "proposal": "report",
    "summary": "short_answer", "rewrite": "general", "other": "general",
}


def _json(value: Any) -> dict:
    if not isinstance(value, str) or not value:
        return {}
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _agent_data(result: dict) -> dict[str, dict]:
    found: dict[str, dict] = {}
    for item in result.get("agent_results") or []:
        if not isinstance(item, dict):
            continue
        name = item.get("agent")
        if isinstance(name, str) and name not in found:
            data = _json(item.get("output"))
            if data:
                found[name] = data
    return found


def _without_negated_requests(task: str) -> str:
    had_negation = bool(re.search(r"\b(?:no need to|don't need to|do not need to)\b", task, re.I))
    text = re.sub(r"\b(?:no need to|don't need to|do not need to)\s+(?:look|search|check|browse)(?:\s+\w+){0,4}\s+(?:online|on the web|the web)\b", " ", task, flags=re.I)
    text = re.sub(r"\b(?:don't|do not)\s+(?:search|look|check)\s+(?:online|on the web)\s+(?:or|and)\s+(?:write|make|produce|create|prepare)\s+(?:a\s+)?(?:report|memo|briefing)\b", " ", text, flags=re.I)
    text = re.sub(r"\b(?:no need to|don't need to|do not need to)\s+(?:make|write|produce|create|prepare)\s+(?:a\s+)?(?:report|memo|briefing)\b", " ", text, flags=re.I)
    if had_negation:
        text = re.sub(r"\b(?:or|and)\s+(?:make|write|produce|create|prepare)\s+(?:a\s+)?(?:report|memo|briefing)\b", " ", text, flags=re.I)
    text = re.sub(r"\b(?:don't|do not)\s+(?:search|look|check)\s+(?:online|on the web)\b", " ", text, flags=re.I)
    text = re.sub(r"\bno online (?:search|check|research)\b", " ", text, flags=re.I)
    return text


def _requested_format(task: str) -> str:
    task = _without_negated_requests(task)
    if _CHECKLIST.search(task):
        return "checklist"
    if _EMAIL.search(task):
        return "email"
    if _COMPARISON.search(task):
        return "comparison"
    if _REPORT.search(task):
        return "report"
    if _CONCISE.search(task) or re.search(r"\b(?:what|which|where|how|can|does|is|are)\b", task, re.I):
        return "short_answer"
    return "general"


def _word_count(value: str) -> int:
    return len(re.findall(r"[A-Za-z0-9][A-Za-z0-9'’_-]*", value))


def _has_table(value: str) -> bool:
    lines = value.splitlines()
    return any("|" in line and i + 1 < len(lines) and re.fullmatch(r"[\s|:\-]+", lines[i + 1]) and "-" in lines[i + 1] for i, line in enumerate(lines))


def _unique(values: list[str], limit: int = 12) -> list[str]:
    seen: set[str] = set()
    output: list[str] = []
    for value in values:
        text = re.sub(r"\s+", " ", str(value)).strip()
        if not text:
            continue
        key = re.sub(r"\b(?:web|doc|drafting|research)-[A-Za-z0-9_-]+\b", "<ref>", text.lower())
        key = re.sub(r"\d+", "N", key)
        if key in seen:
            continue
        seen.add(key)
        output.append(text)
        if len(output) >= limit:
            break
    return output


def _sentences(value: str) -> list[str]:
    return [item.strip() for item in re.split(r"(?<=[.!?])\s+|\n+", value) if item.strip()]


def _tokens(value: str) -> list[dict]:
    found: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for label, pattern in (("deadline", _DEADLINE), ("threshold", _THRESHOLD), ("money", _MONEY), ("section", _SECTION), ("regulation", _REG)):
        for match in pattern.finditer(value):
            token = match.group(0).lower().strip()
            key = (label, re.sub(r"\s+", " ", token))
            if key in seen:
                continue
            seen.add(key)
            start = max(0, value.rfind(".", 0, match.start()) + 1)
            end = value.find(".", match.end())
            sentence = value[start:end + 1 if end >= 0 else match.end() + 120].strip()
            found.append({"kind": label, "text": token, "sentence": sentence[:400]})
    return found


def _source_catalog(research: dict) -> dict[str, dict]:
    return {
        str(item.get("source_id")): item
        for item in research.get("sources") or []
        if isinstance(item, dict) and item.get("source_id")
    }


def _corpora(document: dict, research: dict) -> dict[str, str]:
    doc_parts: list[str] = []
    reasoning = document.get("reasoning") or {}
    for key in ("summary",):
        doc_parts.append(str(reasoning.get(key) or ""))
    for fact in reasoning.get("relevant_facts") or []:
        doc_parts.append(str(fact.get("statement") or ""))
    for evidence in reasoning.get("evidence") or []:
        doc_parts.append(str(evidence.get("fact") or ""))
    research_parts: list[str] = []
    official_parts: list[str] = []
    unresolved_parts: list[str] = []
    catalog = _source_catalog(research)
    for key in ("summary",):
        research_parts.append(str(research.get(key) or ""))
    for finding in research.get("findings") or []:
        statement = str(finding.get("statement") or "")
        research_parts.append(statement)
        ids = [str(item) for item in finding.get("supporting_source_ids") or []]
        if any((catalog.get(item) or {}).get("fetched") and (catalog.get(item) or {}).get("quality_hint") == "official_government_or_regulator" for item in ids):
            official_parts.append(statement)
    for evidence in research.get("evidence") or []:
        statement = str(evidence.get("fact") or "")
        research_parts.append(statement)
        source = catalog.get(str(evidence.get("source_id"))) or {}
        if source.get("fetched") and source.get("quality_hint") == "official_government_or_regulator":
            official_parts.append(statement)
    for item in research.get("unresolved_questions") or []:
        unresolved_parts.append(str(item))
    for item in research.get("conflicting_information") or []:
        unresolved_parts.append(str(item.get("description") or ""))
    return {
        "internal": "\n".join(doc_parts).lower(),
        "research": "\n".join(research_parts).lower(),
        "official": "\n".join(official_parts).lower(),
        "unresolved": "\n".join(unresolved_parts).lower(),
    }


def _claim_status(token: dict, corpora: dict[str, str], document_only: bool) -> str:
    text = re.sub(r"\s+", " ", str(token["text"])).lower()
    variants = [text, text.replace("-", " ")]
    if text.startswith("within "):
        variants.append(text[len("within "):])
        variants.append(text[len("within "):].replace("-", " "))
    for variant in variants:
        if variant and variant in corpora["unresolved"]:
            return "unresolved"
    for variant in variants:
        if variant and variant in corpora["official"]:
            return "official"
    for variant in variants:
        if variant and variant in corpora["internal"]:
            return "document" if document_only else "internal_only"
    for variant in variants:
        if variant and variant in corpora["research"]:
            return "secondary"
    return "unsupported"


def _stage_summary(agents: dict[str, dict], result: dict) -> dict[str, str]:
    summary: dict[str, str] = {}
    document = agents.get("document") or {}
    research = agents.get("research") or {}
    drafting = agents.get("drafting") or {}
    if document:
        sources = document.get("sources") or []
        names = [str(item.get("filename") or item.get("id") or "source") for item in sources if isinstance(item, dict)]
        summary["document"] = f"Document checked {len(sources)} uploaded source(s)" + (": " + ", ".join(names[:4]) + ("…" if len(names) > 4 else "") if names else ".")
    if research:
        sources = research.get("sources") or []
        fetched = [item for item in sources if isinstance(item, dict) and item.get("fetched")]
        official = [item for item in fetched if item.get("quality_hint") == "official_government_or_regulator"]
        summary["research"] = f"Research retrieved {len(fetched)} of {len(sources)} selected source(s), including {len(official)} official/regulator source(s)."
    if drafting:
        summary["drafting"] = "Drafting produced the requested draft from validated upstream records."
    for item in result.get("agent_results") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("agent") or "")
        if name in summary:
            continue
        status = str(item.get("status") or "")
        if status in {"error", "blocked", "skipped"}:
            summary[name] = f"{name.title()} {status}: {str(item.get('error') or 'no validated output')[:240]}"
    return summary


def assess_query_fulfilment(task_text: str, result: dict | None, fulfilment: dict | None = None) -> dict:
    if not result:
        return {
            "requested_format": _requested_format(task_text),
            "delivered_format": "none",
            "status": "unmet",
            "checks": [{"id": "answer", "status": "fail", "detail": "No saved result is available to assess."}],
            "issues": ["No answer was retained for this request."],
            "legal_specifics": [],
            "official_sources_retrieved": 0,
            "copy_ready_email_safe": False,
            "contradictions": [],
            "stage_summary": {},
        }
    agents = _agent_data(result)
    document = agents.get("document") or {}
    research = agents.get("research") or {}
    drafting = agents.get("drafting") or {}
    route_agents = list((result.get("route") or {}).get("agents") or [])
    drafting_selected = "drafting" in route_agents
    drafting_status = str(next((item.get("status") for item in result.get("agent_results") or [] if item.get("agent") == "drafting"), "") or "")
    requested = _requested_format(task_text)
    document_only = bool(_DOCUMENT_ONLY.search(task_text))
    current_requested = bool(_CURRENT.search(_without_negated_requests(task_text)))
    concise_requested = bool(_CONCISE.search(task_text))
    draft_text = str(drafting.get("draft") or "")
    draft_type = str(drafting.get("draft_type") or "")
    summary_text = "\n\n".join([
        str((document.get("reasoning") or {}).get("summary") or ""),
        str(research.get("summary") or ""),
    ]).strip()
    user_text = draft_text or summary_text
    has_answer = bool(user_text.strip())
    has_draft = bool(draft_text.strip())
    words = _word_count(draft_text or summary_text)
    delivered = _DRAFT_TYPE_MAP.get(draft_type, "general") if has_draft else "findings"
    if has_draft and requested == "checklist" and (_CHECKLIST.search(draft_text) or "[REGULATION]" in draft_text.upper() or "[GUIDANCE]" in draft_text.upper() or _has_table(draft_text)):
        delivered = "checklist"
    if has_draft and requested == "comparison" and _has_table(draft_text):
        delivered = "comparison"
    checks: list[dict] = []
    issues: list[str] = []

    def check(identifier: str, passed: bool, detail: str, *, review: bool = False) -> None:
        checks.append({"id": identifier, "status": "pass" if passed else "review" if review else "fail", "detail": detail})
        if not passed:
            issues.append(detail)

    check("answer_present", has_answer, "No reader-facing answer was retained." if not has_answer else "A reader-facing answer is present.")
    if requested == "email":
        if not drafting_selected and not has_draft:
            check("requested_format", has_answer, "The selected route did not include Drafting; validated findings are presented instead.", review=True)
        else:
            check("requested_format", has_draft and draft_type == "email", "The requested email was not produced because Drafting was selected but blocked or failed after an upstream stage." if (drafting_selected and not has_draft) else ("The request asked for an email; no validated email draft was produced." if not (has_draft and draft_type == "email") else "A validated email draft is present."), review=bool(has_draft))
    elif requested == "checklist":
        check("requested_format", bool(has_draft and delivered == "checklist") or (not has_draft and has_answer), "The request asked for a checklist; the output does not expose usable checklist items." if not (has_draft and delivered == "checklist") else "Checklist items are present.", review=not has_draft)
    elif requested == "comparison":
        comparison_text=(draft_text or summary_text)
        comparison_explained=bool(re.search(r"\b(?:differ|difference|compare|contrast|whereas|unlike|on the other hand)\b",comparison_text,re.I))
        comparison_ok=bool(has_answer and (comparison_explained or (has_draft and _has_table(draft_text)) or (not has_draft and _has_table(summary_text)) or (has_draft and draft_type in {"report","memo","briefing","recommendation","summary"}) or not has_draft))
        check("requested_format", comparison_ok, "The request asked for a comparison; no readable comparison explanation or table was found." if not comparison_ok else "A comparison explanation or table is present.", review=not has_draft)
    elif requested == "report":
        if not drafting_selected and not has_draft:
            check("requested_format", has_answer, "The selected route did not include Drafting; validated findings are presented instead.", review=True)
        else:
            check("requested_format", has_draft and draft_type in {"report", "memo", "briefing", "recommendation", "proposal"}, "The requested report was not produced because Drafting was selected but blocked or failed after an upstream stage." if (drafting_selected and not has_draft) else ("The request asked for a report; no validated report draft was produced." if not (has_draft and draft_type in {"report", "memo", "briefing", "recommendation", "proposal"}) else "A validated report draft is present."), review=bool(has_draft))
    elif requested == "short_answer":
        if concise_requested and words > 900:
            check("requested_format", False, f"The request asked for a short answer, but the delivered output is about {words} words.")
        else:
            check("requested_format", True, "The output is within the requested short-answer scope." if concise_requested else "A direct answer is present.")

    sources = research.get("sources") or []
    fetched = [item for item in sources if isinstance(item, dict) and item.get("fetched")]
    official = [item for item in fetched if item.get("quality_hint") == "official_government_or_regulator"]
    if current_requested:
        if not research:
            check("current_official", False, "Current official information was requested, but Research did not run; current official material remains unverified.")
        elif not fetched:
            check("current_official", False, "Current official information was requested, but no public source was retrieved.")
        elif not official:
            check("current_official", False, f"Current official information was requested; {len(fetched)} public source(s) were retrieved but none is an official/regulator source.")
        else:
            check("current_official", True, f"{len(official)} official/regulator source(s) were retrieved; content was not manually adjudicated.")

    # Precise legal-looking details are checked only against recorded evidence.
    corpora = _corpora(document, research)
    legal_specifics: list[dict] = []
    for token in _tokens(draft_text or summary_text):
        status = _claim_status(token, corpora, document_only)
        token["verification"] = status
        legal_specifics.append(token)
    weak_claims = [item for item in legal_specifics if item["verification"] in {"unresolved", "secondary", "unsupported"}]
    if weak_claims:
        labels = ", ".join(sorted({item["text"] for item in weak_claims})[:6])
        check("legal_specifics", False, f"Precise legal detail(s) are not confirmed by a retrieved authoritative text: {labels}. Verify before relying on or sending them.")
    elif legal_specifics:
        check("legal_specifics", True, "Precise legal-looking details are supported by the recorded document or official-source evidence.")

    contradictions: list[str] = []
    if _BROWSE_LIMIT.search(draft_text or summary_text) and fetched:
        contradictions.append("A stage-local browsing limitation remains in the final text even though Research retrieved public sources; scope it to the Document stage.")
        check("stage_scope", False, contradictions[-1])

    email_unsafe = [item for item in weak_claims if (draft_type == "email" or requested == "email")]
    copy_ready = not email_unsafe
    if email_unsafe:
        issues.append("The email draft contains unverified legal details that should be removed or verified before sending.")
    if not has_answer:
        status = "unmet"
    elif issues:
        status = "partial"
    else:
        status = "met"
    if not has_draft and requested in {"email", "report", "checklist", "comparison"} and drafting_selected:
        detail=f"The requested {requested} was not produced because Drafting was selected but {drafting_status or 'did not complete'} after an upstream stage did not complete."
        if not any('Drafting was selected' in item for item in issues):
            issues.append(detail)
        if status == "met":
            status = "partial"
    return {
        "requested_format": requested,
        "delivered_format": delivered,
        "status": status,
        "checks": checks,
        "issues": _unique(issues, 12),
        "official_sources_retrieved": len(official),
        "legal_specifics": legal_specifics[:12],
        "copy_ready_email_safe": copy_ready,
        "contradictions": contradictions,
        "stage_summary": _stage_summary(agents, result),
        "word_count": words,
        "document_only": document_only,
        "current_official_requested": current_requested,
        "concise_requested": concise_requested,
        "has_draft": has_draft,
    }
