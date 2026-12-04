"""Deterministic contract tests; no live providers or protected data."""
import json
from types import SimpleNamespace

import pytest

from app.agents.document import DocumentAgent
from app.agents.drafting import DraftingAgent
from app.agents.research_reasoning import ResearchContextError, prepare_research_context
from app.orchestration import Orchestrator
from app.schemas.agent import AgentStatus
from app.schemas.execution import OrchestrationStatus
from app.schemas.research import ResearchPlan, ResearchSource
from app.schemas.routing import AgentName
from test_document_reasoning import reasoning_payload as document_payload
from test_drafting_agent import draft_payload, model_response
from test_research_agent import (
    FakeLLM, FakeFetch, FakeSearch, context, fetched, llm_response, make_agent,
    plan_payload, reasoning_payload, search_result,
)


PRODUCT = {
    "reference": "SYNTHETIC-HANDOFF-01", "name": "Cedar Review Tablet",
    "form": "tablet", "origin": "New Zealand",
    "ingredients": ["magnesium citrate 150 mg", "valerian root extract 80 mg"],
    "proposed_claims": ["supports restful sleep", "treats chronic insomnia"],
    "available_documents": ["draft ingredient list", "draft carton"],
    "missing_documents": ["certificate of analysis", "stability report"],
    "launch_decision": "not approved",
}


def payload(prompt):
    return json.loads(prompt.split("\n", 1)[1])


def test_t01_t02_t03_t06_real_agents_transfer_records_and_findings(tmp_path):
    doc_llm = FakeLLM(llm_response(document_payload(
        summary="Cedar Review Tablet is not approved; stability report is missing.",
        relevant_facts=[{"statement": "Cedar Review Tablet is not approved.",
                         "basis": "source", "source_ids": ["inline:product"]}],
        missing_information=["Official requirements need external verification."],
    )))
    research_llm = FakeLLM(llm_response(plan_payload()), llm_response(reasoning_payload(
        unresolved_questions=["The formulation's regulatory status remains unconfirmed."],
        warnings=["Synthetic record facts are not regulatory findings."],
    )))
    draft_llm = FakeLLM(model_response(draft_payload()))
    ctx = context(route=(AgentName.DOCUMENT, AgentName.RESEARCH, AgentName.DRAFTING))
    ctx.provided_inputs = {"product": PRODUCT}
    result = Orchestrator({
        AgentName.DOCUMENT: DocumentAgent(tmp_path, doc_llm),
        AgentName.RESEARCH: make_agent(research_llm),
        AgentName.DRAFTING: DraftingAgent(draft_llm),
    }).execute(ctx)
    assert result.status == OrchestrationStatus.SUCCESS
    stored = ctx.agent_outputs[AgentName.DOCUMENT]
    planned = json.loads(research_llm.calls[0][1])
    synthesized = payload(research_llm.calls[1][1])
    planned_doc = json.loads(planned["document_output"])
    synthesized_doc = json.loads(synthesized["document_output"])
    stored_doc = json.loads(stored)
    assert planned_doc == synthesized_doc
    assert planned_doc["sources"][0]["id"] == stored_doc["sources"][0]["id"]
    assert planned_doc["sources"][0]["structured_records"] == PRODUCT
    assert planned_doc["sources"][0]["extracted_text"] == ""
    assert planned_doc["sources"][0]["chunks"] == []
    assert planned_doc["reasoning"] == stored_doc["reasoning"]
    assert "provided_inputs" not in synthesized  # no duplicate raw record
    doc = synthesized_doc
    assert doc["reasoning"]["missing_information"]
    for field, value in PRODUCT.items():
        assert doc["sources"][0]["structured_records"][field] == value
    drafted = payload(draft_llm.calls[0][1])["sections"]
    assert "Cedar Review Tablet" in drafted["document_output"]["serialized_data"]
    assert "regulatory status remains unconfirmed" in drafted["research_output"]["serialized_data"]
    assert "stability report" in drafted["provided_inputs"]["serialized_data"]
    research = json.loads(ctx.agent_outputs[AgentName.RESEARCH])
    assert research["metadata"]["document_context_supplied"] is True
    assert research["metadata"]["provided_inputs_supplied"] is False
    # These assertions prove transmission, never semantic model use.


@pytest.mark.parametrize("budget", [8_000, 16_000])
def test_t04_t11_complete_upstream_reserved_before_long_pdf_excerpts(budget):
    source = ResearchSource(
        source_id="web-1", title="Official Rule", url="https://agency.gov/rule",
        snippet="", rank=1, provider="brave", query="labels",
        quality_hint="official_government_or_regulator", fetched=True,
        content_type="application/pdf", page_count=50, pages_extracted=30,
    )
    pdf = fetched(text="\n".join(f"[Page {i}] label requirements " + "x"*1800 for i in range(1,31)))
    pdf.content_type = "application/pdf"
    pdf.page_count, pdf.pages_extracted = 50, 30
    document = json.dumps({"sources": [{"structured_records": PRODUCT}], "tail": "MANDATORY-END"})
    prepared = prepare_research_context(
        "Review supplement labels", ResearchPlan.model_validate(plan_payload()),
        [source], {source.source_id: pdf}, [], budget, document_output=document,
    )
    sent = payload(prepared.user_prompt)
    assert len(prepared.user_prompt) <= budget
    assert sent["document_output"] == document
    assert sent["sources"][0]["pages_in_context"]
    assert sent["sources"][0]["pages_extracted"] == 30
    assert sent["sources"][0]["text_complete_in_context"] is False
    assert any("other fetched text was omitted" in w for w in prepared.warnings)
    assert prepared.document_context_supplied


def test_t04_t05_oversize_upstream_is_visible_failure_not_silent_field_loss():
    llm = FakeLLM(llm_response(plan_payload()))
    agent = make_agent(llm, reasoning_context_characters=8_000)
    ctx = context()
    ctx.agent_outputs[AgentName.DOCUMENT] = json.dumps({"mandatory": "z"*9000})
    result = agent.execute(ctx)
    assert result.status == AgentStatus.ERROR
    assert result.metadata["reason"] == "upstream_context_exceeds_budget"
    assert "no fields were silently omitted" in " ".join(result.warnings)
    assert len(llm.calls) == 1  # no synthesis paid call on impossible context


def test_t05_model_missing_information_is_preserved_without_inventing_findings():
    llm = FakeLLM(llm_response(plan_payload()), llm_response(reasoning_payload(
        unresolved_questions=["Product ingredient limit not established."],
        warnings=["Only excerpts were available."],
    )))
    result = make_agent(llm).execute(context())
    parsed = json.loads(result.output)
    assert parsed["unresolved_questions"] == ["Product ingredient limit not established."]
    assert parsed["findings"] == []
    assert "Only excerpts were available." in result.warnings


def test_direct_supplied_inputs_reach_planning_and_synthesis_without_document():
    llm = FakeLLM(llm_response(plan_payload()), llm_response(reasoning_payload()))
    ctx = context()
    ctx.provided_inputs = {"product": PRODUCT}
    result = make_agent(llm).execute(ctx)
    assert result.status == AgentStatus.SUCCESS
    assert json.loads(llm.calls[0][1])["provided_inputs"] == ctx.provided_inputs
    assert payload(llm.calls[1][1])["provided_inputs"] == ctx.provided_inputs
    assert json.loads(result.output)["metadata"]["provided_inputs_supplied"]


def test_supplied_input_change_invalidates_task_scoped_research_cache():
    llm = FakeLLM(*[llm_response(x) for x in [plan_payload(), reasoning_payload(), plan_payload(), reasoning_payload()]])
    ctx = context()
    agent = make_agent(llm)
    ctx.provided_inputs = {"batch": "A"}
    assert agent.execute(ctx).status == AgentStatus.SUCCESS
    ctx.provided_inputs = {"batch": "B"}
    assert agent.execute(ctx).status == AgentStatus.SUCCESS
    assert len(llm.calls) == 4
    assert payload(llm.calls[-1][1])["provided_inputs"] == {"batch": "B"}


def test_oversize_direct_inputs_block_before_planner():
    llm = FakeLLM()
    ctx = context()
    ctx.provided_inputs = {"record": "z"*31_000}
    result = make_agent(llm).execute(ctx)
    assert result.metadata["reason"] == "planner_upstream_context_exceeds_budget"
    assert not llm.calls


def test_official_retrieval_failure_disclosure_is_deterministic():
    from app.research.fetch import FetchError
    official = search_result()
    secondary = search_result("https://example.com/rule", title="Secondary", rank=2)
    llm = FakeLLM(llm_response(plan_payload()), llm_response(reasoning_payload()))
    agent = make_agent(llm,
        FakeSearch({official.query: [official, secondary]}),
        FakeFetch({official.url: FetchError("http_error", "not accessible"),
                   secondary.url: fetched(secondary.url)}))
    result = agent.execute(context())
    assert result.status == AgentStatus.SUCCESS
    assert any("cannot verify the authority's own wording" in w for w in result.warnings)
    assert "cannot verify the authority's own wording" in llm.calls[1][1]


def test_protected_marker_is_deselected_even_for_explicit_selection():
    from conftest import pytest_collection_modifyitems
    class Item:
        def __init__(self, protected): self.protected = protected
        def get_closest_marker(self, name): return self.protected and name == "protected_benchmark"
    protected, safe = Item(True), Item(False)
    events = []
    config = SimpleNamespace(hook=SimpleNamespace(pytest_deselected=lambda **kw: events.extend(kw['items'])))
    items = [protected, safe]
    pytest_collection_modifyitems(config, items)
    assert items == [safe]
    assert events == [protected]
