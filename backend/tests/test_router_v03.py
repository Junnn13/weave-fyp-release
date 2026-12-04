from app.routing.router_v03 import detect_capability_signals_v03, route_v03
from app.schemas.classification import (
    Beneficiary,
    ClassificationResult,
    ExecutionComplexity,
    InformationDependency,
    Recurrence,
    Trigger,
)


def labels(
    *,
    trigger: Trigger = Trigger.INTERNAL,
    information_dependency: InformationDependency = InformationDependency.INTERNAL_ONLY,
) -> ClassificationResult:
    return ClassificationResult(
        trigger=trigger,
        recurrence=Recurrence.ONE_TIME,
        information_dependency=information_dependency,
        beneficiary=Beneficiary.INTERNAL,
        execution_complexity=ExecutionComplexity.ATOMIC,
    )


def routes(task: str, classification: ClassificationResult | None = None) -> list[str]:
    result = route_v03(task, classification or labels())
    return [agent.value for agent in result.agents]


def test_external_customer_email_does_not_activate_research():
    task = "A customer sends an email asking about their order."
    assert routes(task, labels(trigger=Trigger.EXTERNAL)) == []


def test_contact_record_noun_does_not_activate_drafting():
    task = "Identify the matching customer in the HubSpot contacts."
    assert routes(task) == ["document"]


def test_explicit_public_lookup_activates_research():
    task = "Check the latest official regulation."
    assert routes(task, labels(information_dependency=InformationDependency.EXTERNAL_ONLY)) == [
        "research"
    ]


def test_hybrid_internal_and_external_routes_document_research():
    task = "Compare our policy with current government guidance."
    assert routes(task, labels(information_dependency=InformationDependency.HYBRID)) == [
        "document",
        "research",
    ]


def test_hybrid_with_written_report_uses_canonical_three_agent_route():
    task = "Compare our policy with current government guidance and prepare a gap report."
    assert routes(task, labels(information_dependency=InformationDependency.HYBRID)) == [
        "document",
        "research",
        "drafting",
    ]


def test_internal_record_and_recommendation_routes_document_drafting():
    task = "Review the CRM notes and prepare a recommendation."
    assert routes(task) == ["document", "drafting"]


def test_simple_extraction_routes_document_only():
    task = "Extract the invoice number from the attached file."
    assert routes(task) == ["document"]


def test_public_research_and_written_response_routes_research_drafting():
    task = "Research the current government rule and draft a response."
    assert routes(task, labels(information_dependency=InformationDependency.EXTERNAL_ONLY)) == [
        "research",
        "drafting",
    ]


def test_live_crm_update_does_not_invent_an_agent():
    result = route_v03("Update the CRM status.", labels())
    assert result.agents == []
    assert "unsupported_side_effect_requested=true" in result.reasoning


def test_unsupported_action_preserves_supported_reasoning_route():
    task = "Review the CRM notes and recommend who should own the lead, then assign it."
    result = route_v03(task, labels())
    assert [agent.value for agent in result.agents] == ["document", "drafting"]
    assert "unsupported_side_effect_requested=true" in result.reasoning


def test_pure_unsupported_action_allows_empty_route():
    assert routes("Delete the live system record.") == []


def test_external_customer_trigger_with_internal_records_is_document_only():
    task = "A customer asks us to check our records for the warranty expiration date."
    assert routes(task, labels(trigger=Trigger.EXTERNAL)) == ["document"]


def test_explicit_written_communications_activate_drafting():
    for task in ("Draft an email.", "Write a letter.", "Prepare a memo.", "Compose a response."):
        assert routes(task, labels(information_dependency=InformationDependency.EXTERNAL_ONLY)) == [
            "drafting"
        ]


def test_inflected_communication_and_writing_verbs_activate_drafting():
    for task in (
        "Notify employees of the outcome.",
        "Notifying employees of the outcome.",
        "Generating a declaration letter.",
        "Apologizing to the client and reassuring them.",
        "Send the invoice to the customer.",
    ):
        assert "drafting" in routes(
            task, labels(information_dependency=InformationDependency.EXTERNAL_ONLY)
        )


def test_debug_reasoning_exposes_all_four_capability_signals():
    task = "Review the CRM notes, check current government guidance, draft a reply, and assign it."
    result = route_v03(task, labels(information_dependency=InformationDependency.HYBRID))
    signals = detect_capability_signals_v03(
        task, labels(information_dependency=InformationDependency.HYBRID)
    )
    assert all(
        (
            signals.internal_information_needed,
            signals.external_lookup_needed,
            signals.written_output_needed,
            signals.unsupported_side_effect_requested,
        )
    )
    for name in (
        "internal_information_needed",
        "external_lookup_needed",
        "written_output_needed",
        "unsupported_side_effect_requested",
    ):
        assert f"{name}=true" in result.reasoning
