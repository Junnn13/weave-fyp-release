"""P6.5.5.1 corrections: missing-Draft wording, warning reconciliation, email safety."""
import json
from app.artifacts.content import email_content, normalise, sections
from app.artifacts.rendering import render_docx
from app.services.fulfilment import assess
from app.services.warning_summary import summarize_warnings


def document_output(summary="The internal record requires practical security steps."):
    return {
        "documents_processed": 1,
        "sources": [{"id": "doc-1", "kind": "file", "format": "pdf", "filename": "source.pdf", "truncated": False}],
        "warnings": [], "extraction_errors": [],
        "reasoning": {
            "summary": summary,
            "relevant_facts": [{"statement": "Practical security steps are required.", "basis": "source", "source_ids": ["doc-1"]}],
            "evidence": [{"source_id": "doc-1", "source_name": "source.pdf", "source_type": "file", "locator": "Page 2", "fact": "Practical security steps are required.", "basis": "source"}],
            "missing_information": ["The record is only an extract."], "uncertainties": [], "warnings": [],
        },
        "reasoning_metadata": {"total_tokens": 10},
    }


def research_output(fetched=True, official=True, warnings=None):
    source = {"source_id": "web-1", "title": "Official regulator publication", "url": "https://regulator.example/guidance", "fetched": fetched, "quality_hint": "official_government_or_regulator" if official else "general_public_web_assess_authority"}
    return {
        "summary": "Official guidance was reviewed.", "findings": [{"statement": "A review is required.", "supporting_source_ids": ["web-1"], "basis": "source_fact", "confidence": "medium"}],
        "evidence": [{"source_id": "web-1", "title": source["title"], "url": source["url"], "locator": None, "fact": "A review is required.", "basis": "source_fact"}],
        "sources": [source], "internal_sources": [], "finding_provenance": [],
        "unresolved_questions": [], "conflicting_information": [], "warnings": list(warnings or []),
    }


def drafting_output(text="Draft body.", draft_type="report"):
    return {"title": "Synthetic draft", "draft_type": draft_type, "audience": "Manager", "draft": text, "key_points": [], "evidence_used": [], "assumptions": [], "unresolved_items": [], "warnings": [], "human_review_required": True, "external_action_taken": False, "metadata": {"total_tokens": 10}}


def record(route, agents, question, orchestration="success", errors=None, warnings=None):
    results = []
    for name, status, value in agents:
        results.append({"agent": name, "status": status, "output": json.dumps(value) if value is not None else None, "error": "Synthetic blocked" if status in {"blocked", "error"} else None, "warnings": []})
    result = {"task_id": "a" * 32, "task_reference": "sha256:" + "b" * 64, "orchestration_status": orchestration, "errors": errors or [], "warnings": warnings or [], "router_version": "router-v0.4", "route": {"agents": route, "router_version": "router-v0.4"}, "agent_results": results, "final_output": results[-1]["output"] if results else None}
    fulfilment = assess(question, result)
    return {"id": "a" * 32, "task_text": question, "review_status": "unreviewed", "result": result, "fulfilment": fulfilment}


def text_of(model):
    return "\n".join(str(block.get("text", "")) for section in sections(model) for block in section["blocks"])


def test_document_only_does_not_claim_a_missing_draft():
    model = normalise(record(["document"], [("document", "success", document_output())], "Explain the supplied document."))
    response = text_of(model)
    assert "No validated final draft" not in response
    assert "no Drafting was requested" in model["notice"]
    assert not any(section["title"] == "Requested deliverable status" for section in model["sections"])


def test_research_only_does_not_claim_a_missing_draft():
    model = normalise(record(["research"], [("research", "success", research_output())], "Find the current official guidance."))
    response = text_of(model)
    assert "No validated final draft" not in response
    assert "Validated findings" in model["notice"]


def test_successful_draft_with_partial_fulfilment_is_not_called_missing():
    model = normalise(record(["document", "drafting"], [("document", "success", document_output()), ("drafting", "success", drafting_output())], "Write a short report."))
    response = text_of(model)
    assert "requested deliverable was not completed" not in response
    assert "the requested draft is present" in response
    assert model["sections"][0]["title"] == "Draft"


def test_blocked_drafting_is_explicitly_missing_with_upstream_reason():
    errors = [{"stage": "research", "code": "research_partial_evidence", "message": "Research retained only a validated subset of its evidence.", "retryable": True, "agent": "research", "diagnostic_id": "research-fixture"}]
    model = normalise(record(["document", "research", "drafting"], [("document", "success", document_output()), ("research", "error", research_output()), ("drafting", "blocked", None)], "Write a management report.", orchestration="error", errors=errors))
    response = text_of(model)
    assert "Requested deliverable status" in [section["title"] for section in model["sections"]]
    assert "requested report was not produced" in response
    assert "Drafting was selected" in response
    assert "research-fixture" in response or "upstream diagnostic reference" in response


def test_stale_no_lookup_and_official_jurisdiction_warnings_are_reconciled():
    research = research_output(fetched=True, official=True, warnings=["No external or live lookup was performed; this response cannot verify currency."])
    model = normalise(record(["document", "research"], [("document", "success", document_output()), ("research", "success", research)], "Check the latest official guidance.", warnings=["Jurisdiction review: no fetched known official publisher matches the requested scope Malaysia; available secondary/foreign material cannot establish the requested authority's requirements.", "MDA pages returned HTTP 403; current status is unverified."]))
    visible = "\n".join(model["review_notes"] + model["coverage"])
    assert "No external or live lookup was performed" not in visible
    assert "no fetched known official publisher matches" not in visible
    assert "MDA pages returned HTTP 403" in visible


def test_incident_email_does_not_recommend_indefinite_delay():
    draft = drafting_output("Subject: Possible exposure\n\nDear Manager,\n\nWe should contain the exposure now. Public summaries mention 72 hours.\n\nUntil scope is verified, I suggest no external communication and no internal circulation of unverified numbers.\n\nKind regards,\n[Your name]", draft_type="email")
    research = research_output(fetched=True, official=True)
    research["unresolved_questions"] = ["Whether 72 hours is the exact operative deadline remains unconfirmed."]
    model = normalise(record(["document", "research", "drafting"], [("document", "success", document_output()), ("research", "success", research), ("drafting", "success", draft)], "Write a short email to my manager about a possible data breach."))
    body = email_content(model)["body"].lower()
    assert "no external communication" not in body
    assert "time-sensitive notification obligations" in body
    assert "72 hours" not in body
    assert "urgent" in body or "promptly" in body


def test_references_do_not_expose_ref_labels_in_ordinary_references():
    model = normalise(record(["document"], [("document", "success", document_output())], "Explain the source."))
    assert model["references"] and all("[ref " not in line for line in model["references"])
    response = text_of(model)
    assert "doc-1" in response
    exported = render_docx(model).decode("latin-1", "ignore")
    assert "[ref " not in exported
    assert "Technical reference IDs" in text_of(model)


def test_unselected_drafting_does_not_produce_a_missing_draft_failure():
    question = "Write a report for my manager."
    result = record(["document"], [("document", "success", document_output())], question)
    query = result["fulfilment"]["query_fulfilment"]
    assert not any("Drafting was selected" in issue for issue in query["issues"])
    assert not any("No final drafted artifact" in issue for issue in query["issues"])


def test_paraphrased_cross_agent_warnings_are_deduplicated():
    result = summarize_warnings([
        "Jurisdiction metadata describes the publisher only; matching an official host does not verify source passage support, currency or legal applicability.",
        "Jurisdiction metadata describes the publisher only; official host does not by itself verify currency or applicability of any passage.",
        "MDA pages returned HTTP 403; current status is unverified.",
        "MDA's website and guidance pages returned HTTP 403; current status against MDA's official list is unverified.",
        "Do not include the number of affected individuals, cause, date or containment status in the email until verified.",
        "Do not include the number of affected individuals, cause, date or containment status until verified.",
    ])
    visible = "\n".join(result["material"] + result["coverage"] + result["technical"])
    assert visible.count("Jurisdiction metadata describes the publisher only") == 1
    assert visible.count("HTTP 403") == 1
    assert visible.count("Do not include the number of affected individuals") == 1


def test_secondary_only_fetch_removes_stale_no_lookup_but_keeps_official_gap():
    research = research_output(fetched=True, official=False, warnings=["No external or live lookup was performed; this response cannot verify currency."])
    model = normalise(record(["document", "research"], [("document", "success", document_output()), ("research", "success", research)], "Check the latest official guidance.", warnings=["No usable official source was retrieved; secondary material remains unverified."]))
    visible = "\n".join(model["review_notes"] + model["coverage"])
    assert "No external or live lookup was performed" not in visible
    assert "No usable official source was retrieved" in visible


def test_no_fetched_evidence_keeps_the_no_lookup_limitation():
    research = research_output(fetched=False, official=False, warnings=["No external or live lookup was performed; this response cannot verify currency."])
    model = normalise(record(["document", "research"], [("document", "success", document_output()), ("research", "success", research)], "Check the latest official guidance."))
    visible = "\n".join(model["review_notes"] + model["coverage"])
    assert "No external or live lookup was performed" in visible


def test_additional_paraphrased_warning_families_are_deduplicated():
    result = summarize_warnings([
        "Document reasoning context was truncated; extracted text is not proof of complete model coverage.",
        "The analysis context omitted source content; full coverage was not established.",
        "Research reasoning context was truncated; bounded excerpts were used.",
        "The research context was truncated for SOURCE; some pages were not examined.",
        "The only fetched source is a 2019 guideline, a different document.",
        "The only retrieved public source is a 2019 guideline, not a guidance catalogue.",
        "The 72-hour / 7-day timelines come from secondary sources.",
        "The 72-hour and 7-day timelines come only from secondary sources.",
        "Research output is partial: one finding retained.",
        "Research returned partial validated evidence; unsupported findings were excluded.",
    ])
    visible = "\n".join(result["material"] + result["coverage"] + result["technical"])
    assert visible.count("Document reasoning context was truncated") == 1
    assert visible.count("Research reasoning context was truncated") == 1
    assert visible.count("only fetched source") + visible.count("only retrieved public source") == 1
    assert visible.count("72-hour") == 1
    assert visible.count("Research output is partial") + visible.count("Research returned partial validated evidence") == 1


def test_fresh_negated_search_or_report_is_not_treated_as_a_report_request():
    from app.services.query_fulfilment import assess_query_fulfilment
    question = "Can you check this PDPA Act and tell me which parts explain how a company should protect customer information? Keep the explanation short, show the relevant sections, and don't search online or write a report."
    assert assess_query_fulfilment(question, None)["requested_format"] == "short_answer"


def test_official_source_variant_does_not_leave_a_stale_no_official_warning():
    research = research_output(fetched=True, official=True)
    model = normalise(record(["document", "research"], [("document", "success", document_output()), ("research", "success", research)], "Check the latest official guidance.", warnings=["Jurisdiction warning from the application: no fetched known official publisher was confirmed as matching the requested Malaysia scope; currency was not independently verified."]))
    visible = "\n".join(model["review_notes"] + model["coverage"])
    assert "no fetched known official publisher" not in visible


def test_email_renderer_does_not_duplicate_a_thanks_closing():
    draft = drafting_output("Subject: Review request\n\nHi [Manager],\n\nPlease review this.\n\nThanks,\n[Your name]", draft_type="email")
    model = normalise(record(["document", "drafting"], [("document", "success", document_output()), ("drafting", "success", draft)], "Write a short email."))
    from app.artifacts.content import email_content
    body = email_content(model)["body"]
    assert body.count("[Your name]") == 1
    assert "Kind regards" not in body
