"""Small request/publication-scope guard, never a legal-applicability classifier.

Only explicit request terms and six known publisher hosts are recognized. Unknown
hosts, document scope, treaties, and comparative applicability remain for review.
"""
from __future__ import annotations

import re
from urllib.parse import urlsplit

from app.schemas.research import ResearchJurisdictionScope, ResearchPlan, ResearchReasoning, ResearchSource

_COUNTRIES = {
    "Malaysia": r"\bMalaysia(?:n)?\b",
    "Ghana": r"\bGhana(?:ian)?\b",
    "United States": r"\bUnited States\b|(?-i:\bUSA\b|\bUS\b|\bU\.S\.)",
}
_REGULATORS = {
    "NPRA": ("Malaysia", r"\bNPRA\b|\bNational Pharmaceutical Regulatory Agency\b"),
    "SSM": ("Malaysia", r"\bSSM\b|\bCompanies Commission of Malaysia\b"),
    "BNM": ("Malaysia", r"\bBank Negara(?: Malaysia)?\b|\bBNM\b"),
    "Ghana FDA": ("Ghana", r"\bGhana(?:'s)? FDA\b|\bGhana Food and Drugs Authority\b"),
    "US FDA": ("United States", r"\b(?:US|U\.S\.|United States) FDA\b"),
}
_HOSTS = {
    "npra.gov.my": ("Malaysia", "NPRA"),
    "ssm.com.my": ("Malaysia", "SSM"),
    "bnm.gov.my": ("Malaysia", "BNM"),
    "fdaghana.gov.gh": ("Ghana", "Ghana FDA"),
    "fda.gov": ("United States", "US FDA"),
    "who.int": ("international", "WHO"),
}
_COMPARATIVE = re.compile(r"\bcompar(?:e|ing|ison|ative)\b|\bversus\b|\bvs\.?\b|cross[- ]border", re.I)
_REGULATORY = re.compile(r"\b(?:regulat\w*|guidance|law|legal|compliance|requirements?|annual[- ]returns?|beneficial[- ]ownership)\b", re.I)


class ResearchJurisdictionError(ValueError):
    def __init__(self, category: str, field: str):
        super().__init__(f"Research jurisdiction contradiction at {field}")
        self.category, self.field = category, field


def explicit_countries(text: str) -> set[str]:
    return {country for country, pattern in _COUNTRIES.items() if re.search(pattern, text, re.I)}


def requested_scope(task: str) -> ResearchJurisdictionScope:
    countries = explicit_countries(task)
    regulators = [name for name, (_, pattern) in _REGULATORS.items() if re.search(pattern, task, re.I)]
    inferred = { _REGULATORS[name][0] for name in regulators }
    signals = [f"explicit country: {c}" for c in sorted(countries)] + [f"named regulator: {r}" for r in regulators]
    if not regulators and not _REGULATORY.search(task):
        mode = "non_regulatory"
    elif _COMPARATIVE.search(task):
        mode = "comparative"
    elif countries and inferred - countries:
        mode = "ambiguous"
    elif len(countries | inferred) > 1:
        mode = "ambiguous"
    elif countries or inferred:
        mode = "single"
    else:
        mode = "unspecified"
    return ResearchJurisdictionScope(mode=mode, countries=sorted(countries | inferred), regulators=regulators, signals=signals)


def publisher_scope(url: str) -> dict[str, str | None]:
    """Known publisher host only; never inferred from incidental country prose."""
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        host = ""
    for official, (country, regulator) in _HOSTS.items():
        if host == official or host.endswith("." + official):
            return {"publisher_jurisdiction": country, "publisher_regulator": regulator,
                    "jurisdiction_basis": f"Known publisher host: {official}; not proof of claim applicability"}
    return {"publisher_jurisdiction": None, "publisher_regulator": None,
            "jurisdiction_basis": "Unknown publisher jurisdiction; title/domain suffix alone is insufficient"}


def validate_plan_scope(plan: ResearchPlan, scope: ResearchJurisdictionScope) -> None:
    if scope.mode != "single" or not plan.search_queries:
        return
    target = set(scope.countries)
    # A whole plan explicitly searching only another recognized country is a
    # material contradiction. Do not rewrite the queries or reject comparisons.
    if all(explicit_countries(q) and not (explicit_countries(q) & target)
           and not _COMPARATIVE.search(q) for q in plan.search_queries):
        raise ResearchJurisdictionError("jurisdiction_plan_contradiction", "search_queries")


def source_scope_warnings(scope: ResearchJurisdictionScope, sources: list[ResearchSource]) -> list[str]:
    if scope.mode == "non_regulatory":
        return []
    if scope.mode in {"unspecified", "ambiguous"}:
        return ["Jurisdiction review: requested regulatory jurisdiction is unresolved; do not infer applicability from source location."]
    if scope.mode == "comparative":
        return ["Jurisdiction review: comparative material must retain separate jurisdiction labels; foreign guidance is not automatically applicable domestically."]
    warnings = []
    fetched = [s for s in sources if s.fetched]
    metadata = [(s, publisher_scope(s.url)) for s in fetched]
    matching = [s for s, m in metadata if m['publisher_jurisdiction'] in scope.countries
                and (not scope.regulators or m['publisher_regulator'] in scope.regulators)]
    if not matching:
        warnings.append("Jurisdiction review: no fetched known official publisher matches the requested scope "
                        + ", ".join(scope.regulators or scope.countries)
                        + "; available secondary/foreign material cannot establish the requested authority's requirements. This is missing evidence, not absence of requirements.")
    foreign = [s.source_id for s, m in metadata if m['publisher_jurisdiction']
               and m['publisher_jurisdiction'] not in {*scope.countries, 'international'}]
    if foreign:
        warnings.append("Jurisdiction review: selected foreign-publisher sources (" + ", ".join(foreign)
                        + ") are contextual references, not proof of requirements in " + ", ".join(scope.countries) + ".")
    warnings.append("Jurisdiction metadata describes the publisher only; matching an official host does not verify source passage support, currency or legal applicability.")
    return warnings


def validate_claim_jurisdiction(reasoning: ResearchReasoning, sources: list[ResearchSource]) -> None:
    """Reject a narrowly explicit Malaysian attribution with foreign-only support.

    Other prose/inference/summary drift is not reliably detectable this way.
    Unknown, international, or mixed supporting publishers cannot establish a
    contradiction and are left for review. Existing provenance runs first.
    """
    fetched = {s.source_id: s for s in sources if s.fetched}
    attribution = re.compile(r"^(?:Under Malaysian (?:law|regulations?),?\s+|Malaysian (?:law|regulations?) (?:requires?|mandates?)\b|NPRA (?:requires?|mandates?)\b)", re.I)
    disclaimer = re.compile(r"\b(?:comparison only|foreign reference only|not Malaysian law|does not establish Malaysian)\b", re.I)
    for index, finding in enumerate(reasoning.findings):
        if finding.basis != "source_fact" or not attribution.search(finding.statement) or disclaimer.search(finding.statement):
            continue
        referenced = [fetched[ref] for ref in finding.supporting_source_ids if ref in fetched]
        def contradictory_authority(source):
            publisher = publisher_scope(source.url)
            regulator = publisher['publisher_regulator']
            if regulator not in {'Ghana FDA', 'US FDA'}:
                return False
            foreign_pattern = _REGULATORS[regulator][1]
            # Host, publication title and the model's own evidence declaration
            # must agree. Publisher location alone cannot prove applicability.
            if (not re.search(foreign_pattern, source.title, re.I)
                    or explicit_countries(source.title) & {'Malaysia'}
                    or re.search(_REGULATORS['NPRA'][1], source.title, re.I)
                    or _COMPARATIVE.search(source.title)):
                return False
            return any(e.source_id == source.source_id
                       and re.match(foreign_pattern, e.fact, re.I)
                       and not _COMPARATIVE.search(e.fact)
                       and 'Malaysia' not in explicit_countries(e.fact)
                       and not re.search(_REGULATORS['NPRA'][1], e.fact, re.I)
                       for e in reasoning.evidence)
        if referenced and all(contradictory_authority(source) for source in referenced):
            raise ResearchJurisdictionError("foreign_only_support_for_malaysian_attribution", f"findings.{index}.supporting_source_ids")
