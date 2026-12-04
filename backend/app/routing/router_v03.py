from __future__ import annotations

import re
from dataclasses import dataclass

from app.schemas.classification import ClassificationResult, InformationDependency
from app.schemas.routing import AgentName, RouteDecision


@dataclass(frozen=True)
class CapabilitySignalsV03:
    internal_information_needed: bool
    external_lookup_needed: bool
    written_output_needed: bool
    unsupported_side_effect_requested: bool
    internal_evidence: tuple[str, ...]
    external_evidence: tuple[str, ...]
    written_evidence: tuple[str, ...]
    unsupported_evidence: tuple[str, ...]


def _pattern(expression: str) -> re.Pattern[str]:
    return re.compile(expression, re.IGNORECASE)


_INTERNAL_SOURCE = _pattern(
    r"\b(?:provided|attached|internal|company|our)\s+(?:files?|documents?|records?|"
    r"policy|policies|database|data|spreadsheet|workbook|dashboard|notes?|guidance|"
    r"schedule|plan|tracker|systems?)\b|"
    r"\b(?:protocol|knowledge base|crm (?:record|records|notes?)|personnel file|"
    r"employee records?|case files?|incident history|support tickets?|dashboard|"
    r"spreadsheets?|workbooks?|invoices?|resumes?|applications?|internal database|"
    r"asset records?|finance records?|financial records?|project records?|"
    r"bank fees?|fee schedule|expense reports?|payroll records?|google sheets|"
    r"google calendar|airtable|salesforce|hubspot|zendesk|intercom|freshdesk|zoho|"
    r"xero|quickbooks|gorgias|asana|erp|crm|tracker|skills matrix|inspection records?|"
    r"shipment log|inventory|templates?|account statements?|client inquiries|"
    r"customer inquiries|client files?|customer files?)\b"
)
_INFORMATION_CONSUMPTION = _pattern(
    r"\b(?:read(?:s|ing)?|review(?:s|ed|ing)?|check(?:s|ed|ing)?|"
    r"analy[sz](?:e|es|ed|ing)|compar(?:e|es|ed|ing)|extract(?:s|ed|ing)?|"
    r"inspect(?:s|ed|ing)?|identif(?:y|ies|ied|ying)(?:\s+from)?|"
    r"summari[sz](?:e|es|ed|ing)|reconcil(?:e|es|ed|ing)|assess(?:es|ed|ing)?|"
    r"determin(?:e|es|ed|ing)|audit(?:s|ed|ing)?|calculat(?:e|es|ed|ing)|"
    r"evaluat(?:e|es|ed|ing)|consult(?:s|ed|ing)?|"
    r"based on|using|according to|from the|from our)\b"
)
_SIDE_EFFECT_SYSTEM_TARGET = _pattern(
    r"\b(?:crm|erp|airtable|salesforce|hubspot|zendesk|intercom|freshdesk|zoho|"
    r"xero|quickbooks|system|database|tracker|calendar|profile|settings?)\b"
)

_EXTERNAL_ACTION = _pattern(
    r"\b(?:research|search|look up|find online|check online|check the latest|"
    r"check current|verify current|compare against current|identify the applicable|"
    r"check(?:s|ed|ing)?|verif(?:y|ies|ied|ying)|compar(?:e|es|ed|ing)|find|"
    r"consult(?:s|ed|ing)?|investigate public information)\b"
)
_STRONG_EXTERNAL_ACTION = _pattern(r"\b(?:research|search|look up|find online)\b")
_EXTERNAL_SOURCE = _pattern(
    r"\b(?:public (?:source|sources|records?|information)|official (?:source|sources|"
    r"guidance|website|page|rules?|requirements?)|regulators?|regulatory guidance|"
    r"government(?:\s+(?:guidance|rules?|requirements?|website|source))?|authorit(?:y|ies)|"
    r"laws?|legislation|regulations?|standards?|internet|web|websites?|vendor website|"
    r"supplier website|sanctions list|external database|industry guidance|"
    r"current requirements?|latest requirements?|current rules?|latest rules?)\b"
)

_SUMMARY_ACTION = _pattern(r"\b(?:summari[sz](?:e|es|ed|ing)|write up)\b")
_COMMUNICATION_ACTION = _pattern(
    r"\b(?:notif(?:y|ies|ied|ying)|messag(?:e|es|ed|ing)|repl(?:y|ies|ied|ying)|"
    r"respond(?:s|ed|ing)?|answer(?:s|ed|ing)?|tell(?:s|ing)?|told|"
    r"alert(?:s|ed|ing)?|announc(?:e|es|ed|ing)|apologi[sz](?:e|es|ed|ing)|"
    r"thank(?:s|ed|ing)?|reassur(?:e|es|ed|ing)|contact(?:ed|ing)?|"
    r"follow(?:s|ed|ing)?[ -]?up|distribut(?:e|es|ed|ing)|post(?:s|ed|ing)?)\b"
)
_EMAIL_ACTION = _pattern(
    r"\b(?:e-?mailing|e-?mailed|e-?mails)\b|"
    r"\be-?mail\b(?=\s+(?:the|them|him|her|customers?|clients?|employees?|managers?|"
    r"organizers?|team|summary|report|results?|reminders?|updates?|findings?))"
)
_RECOMMEND_ACTION = _pattern(r"\brecommend(?:s|ed|ing)?\b")
_WRITE_ARTIFACT = _pattern(
    r"\b(?:draft(?:s|ed|ing)?|writ(?:e|es|ing)|wrote|prepar(?:e|es|ed|ing)|"
    r"compos(?:e|es|ed|ing)|creat(?:e|es|ed|ing)|produc(?:e|es|ed|ing)|"
    r"generat(?:e|es|ed|ing)|compil(?:e|es|ed|ing)|giv(?:e|es|ing)|gave)\b"
    r"[^.;\n]{0,100}\b(?:recommendation|explanation|findings|short note|note|memo|brief|"
    r"e-?mail|message|letter|response|reply|update|summary|report|recap|announcement|"
    r"notice|declaration|invoice|account statement|next steps|ndas?)\b"
)
_SEND_ARTIFACT = _pattern(
    r"(?<!customer )(?<!client )(?<!supplier )(?<!applicant )(?<!employee )"
    r"\bsend(?:s|ing)?\b[^.;\n]{0,100}\b(?:e-?mails?|letters?|responses?|replies|"
    r"messages?|notices?|declarations?|invoices?|account statements?|ndas?|reports?|"
    r"summaries)\b"
)
_ADD_NOTE = _pattern(r"\badd(?:s|ed|ing)?\b[^.;\n]{0,60}\bnotes?\b")

_UNSUPPORTED_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("send", _pattern(r"\bsend(?:s|ing)?\b")),
    ("submit", _pattern(r"\bsubmit(?:s|ting)?\b")),
    ("upload", _pattern(r"\bupload(?:s|ed|ing)?\b")),
    ("approve", _pattern(r"\bapprov(?:e|es|ing)\b")),
    ("reject", _pattern(r"\breject(?:s|ing)?\b")),
    ("schedule", _pattern(r"\bschedul(?:e|es|ed|ing)\b")),
    ("assign", _pattern(r"\bassign(?:s|ed|ing)?\b")),
    ("transfer", _pattern(r"\btransfer(?:s|red|ring)?\b")),
    ("delete", _pattern(r"\bdelet(?:e|es|ed|ing)\b")),
    ("place order", _pattern(r"\bplace(?:s|d|ing)?\b[^.;\n]{0,30}\border\b")),
    ("purchase", _pattern(r"\bpurchas(?:e|es|ed|ing)\b")),
    ("add to cart", _pattern(r"\badd(?:s|ed|ing)?\b[^.;\n]{0,30}\bto (?:the )?cart\b")),
    ("change system settings", _pattern(r"\b(?:change|enable|disable)\b[^.;\n]{0,60}\b(?:settings?|configuration|profile)\b")),
    ("tag", _pattern(r"\btag(?:s|ged|ging)?\b")),
    ("sign", _pattern(r"\bsign(?:s|ing)?\b")),
    ("file with authority", _pattern(r"\bfile\b[^.;\n]{0,60}\b(?:regulator|government|authority)\b")),
    ("create live record", _pattern(r"\bcreat(?:e|es|ed|ing)\b[^.;\n]{0,60}\b(?:live|crm|erp|system|asana|jira|calendar)\s+(?:record|task|issue|event)\b")),
    ("update system record", _pattern(r"\bupdat(?:e|es|ed|ing)\b[^.;\n]{0,80}\b(?:crm|erp|system|record|tracker|database|airtable|salesforce|hubspot|zendesk|intercom|freshdesk|zoho|xero|quickbooks|status|calendar|sheet|spreadsheet|profile)\b")),
)


def _matches(pattern: re.Pattern[str], text: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(match.group(0).strip() for match in pattern.finditer(text)))


def detect_capability_signals_v03(
    task_text: str, labels: ClassificationResult
) -> CapabilitySignalsV03:
    """Derive the locked, explainable capability signals for Router v0.3."""

    consumption = _matches(_INFORMATION_CONSUMPTION, task_text)
    internal_sources = _matches(_INTERNAL_SOURCE, task_text)
    unsupported = tuple(
        label for label, pattern in _UNSUPPORTED_RULES if pattern.search(task_text)
    )

    internal_information_needed = bool(internal_sources)
    if (
        internal_information_needed
        and unsupported
        and not consumption
        and _SIDE_EFFECT_SYSTEM_TARGET.search(task_text)
        and not _pattern(r"\b(?:invoice|template|record|notes?|file|spreadsheet|workbook)\b").search(task_text)
    ):
        internal_information_needed = False

    label_supported_internal = (
        labels.information_dependency
        in (InformationDependency.INTERNAL_ONLY, InformationDependency.HYBRID)
        and bool(consumption)
    )
    if label_supported_internal:
        internal_information_needed = True

    external_actions = _matches(_EXTERNAL_ACTION, task_text)
    external_sources = _matches(_EXTERNAL_SOURCE, task_text)
    strong_actions = _matches(_STRONG_EXTERNAL_ACTION, task_text)
    strong_internal_search = bool(strong_actions and internal_sources and not external_sources)
    external_lookup_needed = bool(
        (external_actions and external_sources)
        or (strong_actions and not strong_internal_search)
    )

    summary_evidence = _matches(_SUMMARY_ACTION, task_text)
    communication_evidence = _matches(_COMMUNICATION_ACTION, task_text)
    email_evidence = _matches(_EMAIL_ACTION, task_text)
    writing_evidence = _matches(_WRITE_ARTIFACT, task_text)
    send_evidence = _matches(_SEND_ARTIFACT, task_text)
    note_evidence = _matches(_ADD_NOTE, task_text)
    recommendation_evidence = _matches(_RECOMMEND_ACTION, task_text)
    written_output_needed = bool(
        summary_evidence
        or communication_evidence
        or email_evidence
        or writing_evidence
        or send_evidence
        or note_evidence
        or recommendation_evidence
    )

    internal_evidence = (*internal_sources, *consumption)
    if label_supported_internal and consumption:
        internal_evidence = (*internal_evidence, f"TRIBE={labels.information_dependency.value}")
    external_evidence = (*external_actions, *external_sources)
    written_evidence = (
        *summary_evidence,
        *communication_evidence,
        *email_evidence,
        *writing_evidence,
        *send_evidence,
        *note_evidence,
        *recommendation_evidence,
    )
    return CapabilitySignalsV03(
        internal_information_needed=internal_information_needed,
        external_lookup_needed=external_lookup_needed,
        written_output_needed=written_output_needed,
        unsupported_side_effect_requested=bool(unsupported),
        internal_evidence=tuple(dict.fromkeys(internal_evidence)),
        external_evidence=tuple(dict.fromkeys(external_evidence)),
        written_evidence=tuple(dict.fromkeys(written_evidence)),
        unsupported_evidence=unsupported,
    )


def _signal_reason(name: str, active: bool, evidence: tuple[str, ...], absent: str) -> str:
    if active:
        detail = ", ".join(f'"{item}"' for item in evidence) or "TRIBE-supported task language"
        return f"{name}=true: {detail}"
    return f"{name}=false: {absent}"


def route_v03(task_text: str, labels: ClassificationResult) -> RouteDecision:
    """Route with deterministic capability-aware Routing Rules v0.3."""

    signals = detect_capability_signals_v03(task_text, labels)
    agents: list[AgentName] = []
    if signals.internal_information_needed:
        agents.append(AgentName.DOCUMENT)
    if signals.external_lookup_needed:
        agents.append(AgentName.RESEARCH)
    if signals.written_output_needed:
        agents.append(AgentName.DRAFTING)

    reasoning = "; ".join(
        (
            _signal_reason(
                "internal_information_needed",
                signals.internal_information_needed,
                signals.internal_evidence,
                "no internal/provided information-consumption request",
            ),
            _signal_reason(
                "external_lookup_needed",
                signals.external_lookup_needed,
                signals.external_evidence,
                "no explicit public/current/external retrieval request",
            ),
            _signal_reason(
                "written_output_needed",
                signals.written_output_needed,
                signals.written_evidence,
                "no explicit written or communicative deliverable",
            ),
            _signal_reason(
                "unsupported_side_effect_requested",
                signals.unsupported_side_effect_requested,
                signals.unsupported_evidence,
                "no unsupported live-system action",
            ),
        )
    )
    return RouteDecision(agents=agents, reasoning=reasoning)
