from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class TextCapabilitySignals:
    internal_source: bool
    information_consumption: bool
    public_lookup: bool
    written_output: bool
    unsupported_execution_actions: tuple[str, ...]


_INTERNAL_SOURCE = re.compile(
    r"\b(?:files?|documents?|records?|case|case file|client file|submission|"
    r"contract|attachments?|spreadsheets?|sheets?|folders?|database|tracker|"
    r"calendar|tickets?|conversations?|orders?|payroll|budget|balance|expenses?|"
    r"requests?|applications?|accounts?|contacts?|inventory|shipments?|"
    r"training records?|guidance|policy|schedule|plan|logs?|matrix|notes?|data|"
    r"proposal|airtable|salesforce|hubspot|zendesk|intercom|freshdesk|zoho|xero|"
    r"quickbooks|google sheets|google calendar|docusign|gorgias|asana|erp|crm|"
    r"re:amaze)\b",
    re.IGNORECASE,
)

_INFORMATION_ACTION = re.compile(
    r"\b(?:check|review|read|extract|find|locate|compare|verify|analyse|analyze|"
    r"audit|reconcile|identify|determine|assess|calculate|evaluate|inspect|track|"
    r"consult)\b",
    re.IGNORECASE,
)
_INFORMATION_DEPENDENCY = re.compile(
    r"\b(?:based on|using|according to|from the|from a|following the)\b",
    re.IGNORECASE,
)

_STRONG_LOOKUP_ACTION = re.compile(
    r"\b(?:research|search|look up|lookup|investigate)\b",
    re.IGNORECASE,
)
_AMBIGUOUS_LOOKUP_ACTION = re.compile(
    r"\b(?:check|verify|find|review|compare)\b",
    re.IGNORECASE,
)
_EXPLICIT_PUBLIC_TARGET = re.compile(
    r"\b(?:public report|government report|official report|government website|"
    r"official website|public website|published report|warn report|public registry|"
    r"official registry|linkedin profile|linkedin data|background checks?|"
    r"current exchange rates?|today['’]s exchange rate|today['’]s rate|"
    r"latest exchange rate|most recent exchange rate|fx rates?|spot rate|"
    r"market rates?|(?:foreign exchange|fx)[^.;\n]{0,80}current rates?|"
    r"latest regulations?|current regulations?|regulations?|"
    r"regulatory requirements?|laws?|legislation|guidelines?|standards?|"
    r"official authority information|statutes?|npra|ssm|bnm|lhdn)\b",
    re.IGNORECASE,
)

_TARGET_BOUNDARY = re.compile(r"[,;.\n]|\b(?:and|then|but)\b", re.IGNORECASE)

_COMMUNICATION_ACTION = re.compile(
    r"\b(?:e-?mail|notify|message|reply|respond|announce|post|inform|contact|"
    r"follow[ -]?up)\b",
    re.IGNORECASE,
)
_CREATION_ACTION = re.compile(
    r"\b(?:draft|write|compose|prepare|generate|create|produce|compile)\b",
    re.IGNORECASE,
)
_WRITTEN_ARTIFACT = re.compile(
    r"\b(?:e-?mail|letter|report|memo|response|reply|notice|briefs?|statement|"
    r"summary|invoice|declaration|form|written update|recap|announcement|message)\b",
    re.IGNORECASE,
)
_SUMMARISE_ACTION = re.compile(r"\bsummari[sz]e\b", re.IGNORECASE)
_SEND_WRITTEN_ARTIFACT = re.compile(
    r"\bsend\b[^.;\n]{0,80}\b(?:e-?mail|letter|report|memo|response|reply|"
    r"notice|briefs?|statement|summary|invoice|declaration|form|written update|"
    r"recap|announcement|message)\b",
    re.IGNORECASE,
)
_CREATE_WRITTEN_ARTIFACT = re.compile(
    r"\b(?:draft|write|compose|prepare|generate|create|produce|compile)\b[^.;\n]{0,80}"
    r"\b(?:e-?mail|letter|report|memo|response|reply|notice|briefs?|statement|"
    r"summary|invoice|declaration|form|written update|recap|announcement|message)\b",
    re.IGNORECASE,
)

_UNSUPPORTED_EXECUTION_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "update system or record",
        re.compile(
            r"\bupdate\b[^.;\n]{0,80}\b(?:system|record|tracker|database|airtable|"
            r"salesforce|hubspot|zendesk|intercom|freshdesk|zoho|xero|quickbooks|"
            r"crm|erp|status|calendar|sheet|spreadsheet)\b",
            re.IGNORECASE,
        ),
    ),
    ("sync", re.compile(r"\bsync(?:hronize)?\b", re.IGNORECASE)),
    ("schedule", re.compile(r"\bschedul(?:e|es|ed|ing)\b", re.IGNORECASE)),
    ("transfer", re.compile(r"\btransfer\b", re.IGNORECASE)),
    ("approve", re.compile(r"\bapprov(?:e|es|ed|ing|al)\b", re.IGNORECASE)),
    ("reject", re.compile(r"\breject(?:s|ed|ing|ion)?\b", re.IGNORECASE)),
    ("issue credit", re.compile(r"\bissu(?:e|es|ed|ing)\b[^.;\n]{0,40}\bcredits?\b", re.IGNORECASE)),
    ("route ticket", re.compile(r"\brout(?:e|es|ed|ing)\b[^.;\n]{0,40}\btickets?\b", re.IGNORECASE)),
    ("tag", re.compile(r"\btag(?:s|ged|ging)?\b", re.IGNORECASE)),
    ("sign", re.compile(r"\bsign(?:s|ed|ing)?\b", re.IGNORECASE)),
    ("upload", re.compile(r"\bupload(?:s|ed|ing)?\b", re.IGNORECASE)),
    ("submit", re.compile(r"\bsubmit(?:s|ted|ting)?\b", re.IGNORECASE)),
    (
        "create system task",
        re.compile(
            r"\bcreate\b[^.;\n]{0,80}\b(?:asana task|jira (?:issue|ticket|story)|"
            r"system task|calendar event|crm record|erp record)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "modify CRM or ERP record",
        re.compile(r"\bmodify\b[^.;\n]{0,80}\b(?:crm|erp)(?:\s+record)?\b", re.IGNORECASE),
    ),
)


def _lookup_target_segment(text: str, position: int) -> str:
    boundaries = list(_TARGET_BOUNDARY.finditer(text))
    prior_ends = [match.end() for match in boundaries if match.end() <= position]
    later_starts = [match.start() for match in boundaries if match.start() > position]
    start = max(prior_ends, default=0)
    end = min(later_starts, default=len(text))
    return text[start:end]


def _detect_public_lookup(task_text: str) -> bool:
    if _EXPLICIT_PUBLIC_TARGET.search(task_text):
        return True

    for match in _STRONG_LOOKUP_ACTION.finditer(task_text):
        target_segment = _lookup_target_segment(task_text, match.start())
        if not _INTERNAL_SOURCE.search(target_segment):
            return True
    return False


def detect_text_capability_signals(task_text: str) -> TextCapabilitySignals:
    """Detect deterministic task-action signals used by Routing Rules v0.2.1."""

    information_consumption = bool(
        _INFORMATION_ACTION.search(task_text) or _INFORMATION_DEPENDENCY.search(task_text)
    )
    unsupported_execution_actions = tuple(
        label for label, pattern in _UNSUPPORTED_EXECUTION_RULES if pattern.search(task_text)
    )

    internal_source = bool(_INTERNAL_SOURCE.search(task_text))
    if internal_source and unsupported_execution_actions and not information_consumption:
        # A system named only as the target of a side effect is not an information source.
        internal_source = False

    written_output = bool(
        _COMMUNICATION_ACTION.search(task_text)
        or _SUMMARISE_ACTION.search(task_text)
        or _SEND_WRITTEN_ARTIFACT.search(task_text)
        or (_CREATION_ACTION.search(task_text) and _CREATE_WRITTEN_ARTIFACT.search(task_text))
    )

    return TextCapabilitySignals(
        internal_source=internal_source,
        information_consumption=information_consumption,
        public_lookup=_detect_public_lookup(task_text),
        written_output=written_output,
        unsupported_execution_actions=unsupported_execution_actions,
    )
