"""Demonstrated reliability defects and conservative negative controls."""
import json
from dataclasses import replace

import pytest

from app.agents.grounding_warnings import introduced_gender_warning, unknown_narrative_reference_warning
from app.agents.research_reasoning import ResearchModel, ResearchModelError, prepare_research_context
from app.agents.drafting import DraftingAgent
from app.agents.drafting_reasoning import prepare_drafting_context
from app.schemas.routing import AgentName
from app.schemas.research import ResearchPlan
from test_research_agent import FakeLLM, llm_response, reasoning_payload, plan_payload, make_agent, fetched
from test_research_evidence_contract import sources, prepared, document
from test_drafting_agent import (
    FakeProvider, context, research_output, draft_payload, model_response, parsed,
)


@pytest.mark.parametrize("output", ["She must confirm the appointment.", "Mr Secretary C confirmed it.", "Ask him for the receipt."])
def test_new_gender_terms_warn_without_rewriting(output):
    assert introduced_gender_warning(output, "Fictional Secretary C; gender not supplied", has_records=True)


@pytest.mark.parametrize("output,upstream,records", [
    ("They must confirm it.", "Secretary C", True),
    ("She must confirm it.", "She is the appointed secretary.", True),
    ("The sheriff sent the sheet.", "Secretary C", True),
    ("She must confirm it.", "No records", False),
    ("He must confirm it.", "The official excerpt says he must confirm it.", True),
    ("MR tablets require review.", "A supplied supplement record.", True),
])
def test_gender_controls(output, upstream, records):
    assert not introduced_gender_warning(output, upstream, has_records=records)


def test_research_caveats_survive_model_omission_and_bounded_projection():
    execution = context(route=(AgentName.RESEARCH, AgentName.DRAFTING))
    research = json.loads(research_output())
    caveat = "Selected official guidance unavailable; no absence of requirements established."
    research["warnings"] = [caveat]
    research["summary"] = "Long upstream summary. " * 200
    execution.agent_outputs[AgentName.RESEARCH] = json.dumps(research)
    bounded = prepare_drafting_context(execution, character_budget=8000)
    assert caveat in bounded.warnings
    provider = FakeProvider(model_response(draft_payload(warnings=[])))
    result = DraftingAgent(provider).execute(execution)
    assert caveat in result.warnings
    assert caveat in parsed(result).warnings


def test_drafting_new_gender_signal_and_upstream_warning_both_survive():
    execution = context(provided_inputs={"secretary": "Fictional Secretary C"})
    provider = FakeProvider(model_response(draft_payload(draft="She must check the receipt.")))
    result = DraftingAgent(provider).execute(execution)
    assert any("gendered terms" in w for w in result.warnings)
    assert parsed(result).draft == "She must check the receipt."


def test_research_gender_signal_is_in_output_and_result():
    from test_research_agent import context as research_context
    execution = research_context()
    execution.agent_outputs[AgentName.DOCUMENT] = document()
    provider = FakeLLM(llm_response(plan_payload()), llm_response(reasoning_payload(
        summary="She must confirm the appointment.",
    )))
    result = make_agent(provider).execute(execution)
    assert any("gendered terms" in w for w in result.warnings)
    assert json.loads(result.output)["warnings"] == result.warnings


def test_unknown_narrative_reference_warns_even_when_structured_refs_are_valid():
    from test_research_agent import context as research_context
    provider = FakeLLM(llm_response(plan_payload()), llm_response(reasoning_payload(
        warnings=["A LinkedIn post (web-7) was unavailable."],
    )))
    result = make_agent(provider).execute(research_context())
    assert any("absent from the selected source catalog (web-7)" in w for w in result.warnings)
    assert "web-7" in json.loads(result.output)["warnings"][0]


@pytest.mark.parametrize("text,known", [
    ("Source web-7 could not be fetched.", {"web-7"}),
    ("Source web-1 was reviewed.", {"web-1"}),
    ("Internal document:web-7 is a supplied reference.", set()),
    ("Web-based research needs review.", set()),
])
def test_narrative_reference_controls(text, known):
    assert not unknown_narrative_reference_warning(text, known)


def test_duplicate_web_identity_fails_before_provider_call():
    provider = FakeLLM()
    web = sources()
    with pytest.raises(ResearchModelError) as caught:
        ResearchModel(provider).reason(prepared(), [*web, *web])
    assert caught.value.code == "invalid_evidence_catalog"
    assert caught.value.attempts == 0
    assert not provider.calls


@pytest.mark.parametrize("finish", ["length", "content_filter"])
def test_incomplete_response_rejected_even_when_json_valid(finish):
    response = replace(llm_response(reasoning_payload()), finish_reason=finish)
    with pytest.raises(ResearchModelError) as caught:
        ResearchModel(FakeLLM(response), max_attempts=1).reason(prepared(), sources())
    diag = caught.value.attempt_diagnostics[0]
    assert diag["category"] == ("completion_truncated" if finish == "length" else "incomplete_provider_response")
    assert diag["completion_tokens"] == 10
    assert diag["finish_reason"] == finish


def test_pdf_omissions_distinguish_extraction_from_context_selection():
    p = prepared(pdf=True, text="\n".join(f"[Page {i}] " + "boilerplate " * 1000 for i in range(1, 7)))
    data = json.loads(p.user_prompt.split("\n", 1)[1])
    source = data["sources"][0]
    assert source["pages_extracted"] == 30
    assert source["page_count"] == 50
    assert source["fetched_page_labels"] == list(range(1, 7))
    assert source["omitted_page_labels"]
    assert source["omitted_text_characters"] > 0
    assert source["fetched_text_characters"] == source["context_text_characters"] + source["omitted_text_characters"]
    assert any("PDF extraction is partial" in w for w in p.warnings)


def test_complete_pdf_does_not_receive_partial_extraction_warning():
    web = sources()
    body = fetched(text="[Page 1] Complete text.")
    web[0].content_type = body.content_type = "application/pdf"
    web[0].page_count = body.page_count = 1
    web[0].pages_extracted = body.pages_extracted = 1
    p = prepare_research_context("Check the rule.", ResearchPlan.model_validate(plan_payload()),
                                 web, {"web-1": body}, [])
    assert not any("PDF extraction is partial" in w for w in p.warnings)
