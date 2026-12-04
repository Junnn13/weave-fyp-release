import inspect

import app.routing.keyword_baseline as keyword_baseline_module
from app.routing import capability_signals
from app.routing.keyword_baseline import keyword_route
from app.routing.router import route_task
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
    recurrence: Recurrence = Recurrence.ONE_TIME,
    information_dependency: InformationDependency = InformationDependency.INTERNAL_ONLY,
    beneficiary: Beneficiary = Beneficiary.INTERNAL,
    execution_complexity: ExecutionComplexity = ExecutionComplexity.ATOMIC,
) -> ClassificationResult:
    return ClassificationResult(
        trigger=trigger,
        recurrence=recurrence,
        information_dependency=information_dependency,
        beneficiary=beneficiary,
        execution_complexity=execution_complexity,
    )


def route_values(task_text: str, classification: ClassificationResult) -> list[str]:
    return [agent.value for agent in route_task(task_text, classification).agents]


def test_attached_client_file_and_follow_up_email_routes_document_drafting():
    task = "Review the attached client file and draft a follow-up email."
    assert route_values(task, labels()) == ["document", "drafting"]


def test_latest_npra_requirements_routes_research_only():
    task = "Check the latest NPRA registration requirements."
    assert route_values(task, labels(information_dependency=InformationDependency.EXTERNAL_ONLY)) == [
        "research"
    ]


def test_latest_npra_requirements_and_summary_routes_research_drafting():
    task = "Check the latest NPRA registration requirements and prepare a summary."
    assert route_values(task, labels(information_dependency=InformationDependency.EXTERNAL_ONLY)) == [
        "research",
        "drafting",
    ]


def test_client_case_file_routes_document_even_with_external_only_label():
    task = "Check the client case file for the missing identification copy."
    assert route_values(task, labels(information_dependency=InformationDependency.EXTERNAL_ONLY)) == [
        "document"
    ]


def test_internal_submission_public_requirements_and_report_use_canonical_order():
    task = (
        "Review the internal submission record, verify the latest NPRA requirements, "
        "and prepare a compliance report."
    )
    assert route_values(task, labels(information_dependency=InformationDependency.HYBRID)) == [
        "document",
        "research",
        "drafting",
    ]


def test_payroll_reconciliation_and_notification_routes_document_drafting():
    task = "Reconcile payroll records and notify HR of any discrepancies."
    assert route_values(task, labels()) == ["document", "drafting"]


def test_execution_only_crm_update_has_empty_route_and_unsupported_reasoning():
    result = route_task("Update the CRM status.", labels())
    assert result.agents == []
    assert "task primarily requires unsupported execution actions" in result.reasoning
    assert "update system or record" in result.reasoning


def test_keyword_baseline_is_independent_of_intelligent_signal_detector(monkeypatch):
    def fail_if_called(task_text: str):
        raise AssertionError(f"intelligent detector called for baseline: {task_text}")

    monkeypatch.setattr(capability_signals, "detect_text_capability_signals", fail_if_called)
    result = keyword_route("Research current NPRA requirements and draft a summary report.")
    assert [agent.value for agent in result.agents] == ["research", "drafting"]
    source = inspect.getsource(keyword_baseline_module)
    assert "capability_signals" not in source
    assert "detect_text_capability_signals" not in source


def test_changing_trigger_alone_does_not_change_route():
    task = "Review the attached file."
    internal = labels(trigger=Trigger.INTERNAL)
    external = labels(trigger=Trigger.EXTERNAL)
    assert route_values(task, internal) == route_values(task, external) == ["document"]


def test_changing_recurrence_alone_does_not_change_route():
    task = "Prepare a written summary."
    one_time = labels(recurrence=Recurrence.ONE_TIME)
    recurring = labels(recurrence=Recurrence.RECURRING)
    assert route_values(task, one_time) == route_values(task, recurring) == ["drafting"]


def test_beneficiary_alone_does_not_activate_drafting():
    task = "Perform the assigned task."
    result = route_task(task, labels(beneficiary=Beneficiary.CLIENT_FACING))
    assert result.agents == []


def test_external_only_alone_does_not_activate_research():
    task = "Perform the assigned task."
    result = route_task(task, labels(information_dependency=InformationDependency.EXTERNAL_ONLY))
    assert result.agents == []


def test_market_keyword_research_and_client_brief_routes_research_drafting():
    task = "Research relevant market keywords and prepare a short client brief."
    assert route_values(task, labels(information_dependency=InformationDependency.EXTERNAL_ONLY)) == [
        "research",
        "drafting",
    ]


def test_internal_invoices_external_exchange_rate_and_report_route_all_agents():
    task = (
        "Review the open invoices, compare the booking rate with today's exchange rate, "
        "and email the impact report."
    )
    assert route_values(task, labels(information_dependency=InformationDependency.HYBRID)) == [
        "document",
        "research",
        "drafting",
    ]


def test_application_linkedin_and_background_check_route_all_agents():
    task = (
        "Compile a candidate brief using the application email, LinkedIn profile, "
        "and a background check."
    )
    assert route_values(task, labels(information_dependency=InformationDependency.HYBRID)) == [
        "document",
        "research",
        "drafting",
    ]


def test_public_government_report_search_routes_research_only():
    task = "Search the public government layoff report for Acme Corporation."
    assert route_values(task, labels(information_dependency=InformationDependency.EXTERNAL_ONLY)) == [
        "research"
    ]


def test_internal_spreadsheet_lookup_and_notification_excludes_research():
    task = "Look up the current version in our internal spreadsheet and notify the operations team."
    assert route_values(task, labels()) == ["document", "drafting"]


def test_salesforce_search_excludes_research():
    task = "Search Salesforce for the client's current status."
    assert route_values(task, labels()) == ["document"]


def test_client_file_and_npra_verification_routes_document_research():
    task = "Review the client file and verify the latest NPRA requirements."
    assert route_values(task, labels(information_dependency=InformationDependency.HYBRID)) == [
        "document",
        "research",
    ]


def test_todays_exchange_rate_routes_research_only():
    task = "Check today's exchange rate."
    assert route_values(task, labels(information_dependency=InformationDependency.EXTERNAL_ONLY)) == [
        "research"
    ]


def test_warn_report_is_a_public_research_target():
    task = "Scan the WARN report for listed employers."
    assert route_values(task, labels(information_dependency=InformationDependency.EXTERNAL_ONLY)) == [
        "research"
    ]


def test_foreign_exchange_current_rates_are_dynamic_external_data():
    task = "Compare the foreign exchange booking value with current rates."
    assert route_values(task, labels(information_dependency=InformationDependency.EXTERNAL_ONLY)) == [
        "research"
    ]


def test_compile_brief_is_written_artifact_creation():
    task = "Compile an interview preparation brief from the candidate records."
    assert route_values(task, labels()) == ["document", "drafting"]


def test_compile_plural_briefs_is_written_artifact_creation():
    task = "Compile candidate preparation briefs using the application records."
    assert route_values(task, labels()) == ["document", "drafting"]
