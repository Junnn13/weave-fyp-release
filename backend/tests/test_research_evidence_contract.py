"""Explicit origin boundaries; deterministic provider fixtures only."""
import json

import pytest
from pydantic import ValidationError

from app.agents.document import DocumentAgent
from app.agents.drafting import DraftingAgent
from app.agents.drafting_reasoning import (
    DraftingProvenanceError, prepare_drafting_context, validate_drafting_provenance,
)
from app.agents.research_evidence import internal_evidence_catalog, finding_provenance
from app.agents.research_reasoning import (
    ResearchProvenanceError, prepare_research_context, validate_research_provenance,
)
from app.orchestration import Orchestrator
from app.schemas.document import DocumentOutput, DocumentSource, DocumentReasoning
from app.schemas.drafting import DraftingContent
from app.schemas.research import ResearchPlan, ResearchReasoning, ResearchSource
from app.schemas.routing import AgentName
from test_document_reasoning import reasoning_payload as document_payload
from test_drafting_agent import draft_payload, model_response
from test_research_agent import (
    FakeLLM, context, fetched, llm_response, make_agent, plan_payload, reasoning_payload,
)

FACT = "The fictional company has three directors."
RECORD = {"reference":"SYNTHETIC-ORIGINS-01", "directors":3,
          "ownership_register":"draft", "approval_status":"not approved"}


def document(source_id="inline:company"):
    return DocumentOutput(documents_processed=1, sources=[DocumentSource(
        id=source_id, kind="inline", format="json", extracted_text=json.dumps(RECORD),
        structured_records=RECORD,
    )], reasoning=DocumentReasoning(
        summary=FACT,
        relevant_facts=[{"statement":FACT,"basis":"source","source_ids":[source_id]}],
        evidence=[], missing_information=["Official guidance still needs verification."],
        uncertainties=[], warnings=[],
    )).model_dump_json()


def sources(source_id="web-1"):
    return [ResearchSource(source_id=source_id, title="Official Rule",
        url="https://agency.gov/rule", snippet="", rank=1, provider="brave", query="rule",
        quality_hint="official_government_or_regulator", fetched=True)]


def finding(statement=FACT, refs=None, basis="source_fact"):
    return {"statement":statement,"supporting_source_ids":refs or ["document:inline:company"],
            "basis":basis,"confidence":"low"}


def reason(*findings, evidence=None):
    return ResearchReasoning.model_validate(reasoning_payload(
        findings=list(findings), evidence=evidence or [],
        unresolved_questions=["Applicability needs human review."],
    ))


def web_evidence(**overrides):
    return {"source_id":"web-1","title":"Official Rule","url":"https://agency.gov/rule",
            "locator":"Section 1","fact":"The synthetic rule requires review.",
            "basis":"source_fact",**overrides}


def prepared(doc=None, budget=100_000, text="The synthetic rule requires review.", pdf=False):
    web=sources(); body=fetched(text=text)
    if pdf:
        web[0].content_type=body.content_type="application/pdf"
        body.page_count, body.pages_extracted=50,30
        web[0].page_count, web[0].pages_extracted=50,30
    return prepare_research_context("Review the supplied company against official guidance.",
        ResearchPlan.model_validate(plan_payload()), web, {"web-1":body}, [],
        budget, document_output=doc or document())


def test_internal_only_fact_is_exact_and_has_no_web_metadata():
    catalog=internal_evidence_catalog(document(),None)
    model=reason(finding())
    validate_research_provenance(model,sources(),catalog)
    assert finding_provenance(model,catalog)[0].kind=="internal_fact"
    assert catalog[0].source_id=="inline:company"
    assert "url" not in catalog[0].model_dump()


def test_external_only_fact_keeps_exact_web_identity():
    catalog=internal_evidence_catalog(document(),None)
    model=reason(finding("The synthetic rule requires review.",["web-1"]),evidence=[web_evidence()])
    validate_research_provenance(model,sources(),catalog)
    assert finding_provenance(model,catalog)[0].kind=="external_fact"


def test_combined_conclusion_is_typed_inference_with_both_origins():
    catalog=internal_evidence_catalog(document(),None)
    model=reason(finding("Review whether the supplied register meets the retrieved rule.",
        ["document:inline:company","web-1"],"inference"),evidence=[web_evidence()])
    validate_research_provenance(model,sources(),catalog)
    p=finding_provenance(model,catalog)[0]
    assert p.kind=="combined_inference"
    assert p.internal_reference_ids==["document:inline:company"]
    assert p.external_source_ids==["web-1"]


@pytest.mark.parametrize("item,category",[
    (finding("SSM requires all companies to appoint exactly three directors."),"internal_fact_not_in_catalog"),
    (finding(FACT,basis="inference"),"internal_fact_not_in_catalog"),
    (finding(FACT,["document:inline:company","web-1"]),"mixed_references_require_inference"),
    (finding(FACT,["web-1"]),"internal_fact_attributed_to_web"),
    (finding(FACT,["document:inline:invented"]),"source_id_mismatch"),
    (finding(FACT,["inline:company"]),"source_id_mismatch"),
    (finding("Unknown public claim",["web-99"]),"source_id_mismatch"),
])
def test_invalid_attribution_is_rejected_without_mapping(item,category):
    with pytest.raises(ResearchProvenanceError) as exc:
        validate_research_provenance(reason(item),sources(),internal_evidence_catalog(document(),None))
    assert exc.value.category==category


def test_similar_internal_original_and_external_ids_remain_distinct():
    catalog=internal_evidence_catalog(document("web-1"),None)
    model=reason(finding("Compare the record to the rule.",["document:web-1","web-1"],"inference"))
    validate_research_provenance(model,sources(),catalog)
    assert catalog[0].reference_id=="document:web-1"
    with pytest.raises(ResearchProvenanceError,match="sources"):
        validate_research_provenance(model,sources("document:web-1"),catalog)


@pytest.mark.parametrize("metadata,category",[
    ({"source_id":"document:inline:company"},"internal_reference_in_web_evidence"),
    ({"title":"Plausible wrong title"},"title_mismatch"),
    ({"url":"https://agency.gov/other"},"url_mismatch"),
])
def test_web_objects_remain_strict_even_with_internal_catalog(metadata,category):
    with pytest.raises(ResearchProvenanceError) as exc:
        validate_research_provenance(reason(evidence=[web_evidence(**metadata)]),sources(),internal_evidence_catalog(document(),None))
    assert exc.value.category==category


def test_missing_web_url_and_model_provenance_metadata_are_not_invented():
    item=web_evidence();del item['url']
    with pytest.raises(ValidationError):reason(evidence=[item])
    with pytest.raises(ValidationError):
        ResearchReasoning.model_validate(reasoning_payload(finding_provenance=[]))


def test_internal_ids_are_not_valid_conflicting_web_source_refs():
    model=ResearchReasoning.model_validate(reasoning_payload(conflicting_information=[
        {"description":"conflict","source_ids":["document:inline:company","web-1"]}
    ]))
    with pytest.raises(ResearchProvenanceError) as exc:
        validate_research_provenance(model,sources(),internal_evidence_catalog(document(),None))
    assert exc.value.category=="conflicting_source_reference"


def test_catalog_excludes_document_inferences_and_rejects_duplicate_ids():
    doc=DocumentOutput.model_validate_json(document())
    doc.reasoning.relevant_facts[0].basis="inference"
    assert internal_evidence_catalog(doc.model_dump_json(),None)[0].facts==[]
    doc.sources.append(doc.sources[0])
    with pytest.raises(ValueError,match="duplicate"):
        internal_evidence_catalog(doc.model_dump_json(),None)


def test_catalog_and_complete_records_survive_long_pdf_bounding():
    text="\n".join(f"[Page {i}] official rule review "+"x"*1500 for i in range(1,31))
    p=prepared(budget=8000,text=text,pdf=True)
    sent=json.loads(p.user_prompt.split('\n',1)[1])
    assert len(p.user_prompt)<=8000
    assert sent['document_output']==document()
    assert sent['internal_evidence_catalog'][0]['facts']==[FACT]
    assert sent['internal_evidence_catalog'][0]['source_id']=='document:inline:company'
    assert sent['internal_evidence_catalog'][0]['original_source_id']=='inline:company'
    assert 'reference_id' not in sent['internal_evidence_catalog'][0]
    assert sent['reference_contract']['finding_source_ids']==['web-1','document:inline:company']
    assert sent['sources'][0]['text_complete_in_context'] is False
    assert sent['sources'][0]['pages_in_context']
    assert sent['sources'][0]['pages_extracted']==30
    assert p.internal_sources[0].source_id=="inline:company"


def test_real_agent_flow_keeps_origins_into_drafting(tmp_path):
    ctx=context(route=(AgentName.DOCUMENT,AgentName.RESEARCH,AgentName.DRAFTING))
    ctx.provided_inputs={"company":RECORD}
    doc_llm=FakeLLM(llm_response(document_payload(relevant_facts=[{
        "statement":FACT,"basis":"source","source_ids":["inline:company"]}])))
    model=reason(finding(),finding("Check the draft register against official requirements.",
        ["document:inline:company","web-1"],"inference"),evidence=[web_evidence()])
    research_llm=FakeLLM(llm_response(plan_payload()),llm_response(model.model_dump()))
    draft_llm=FakeLLM(model_response(draft_payload(evidence_used=[
        {"origin":"document","source_id":"inline:company","claim":FACT},
        {"origin":"research","source_id":"web-1","claim":"The synthetic rule requires review."}])))
    result=Orchestrator({AgentName.DOCUMENT:DocumentAgent(tmp_path,doc_llm),
        AgentName.RESEARCH:make_agent(research_llm),AgentName.DRAFTING:DraftingAgent(draft_llm)}).execute(ctx)
    assert result.status.value=="success"
    out=json.loads(ctx.agent_outputs[AgentName.RESEARCH])
    assert [p['kind'] for p in out['finding_provenance']]==['internal_fact','combined_inference']
    draft_context=prepare_drafting_context(ctx)
    assert ('document','inline:company') in draft_context.evidence_catalog
    assert ('research','web-1') in draft_context.evidence_catalog
    assert ('research','document:inline:company') not in draft_context.evidence_catalog
    assert 'combined_inference' in draft_llm.calls[0][1]
    forged=DraftingContent.model_validate(draft_payload(evidence_used=[{
        "origin":"research","source_id":"document:inline:company","claim":FACT}]))
    with pytest.raises(DraftingProvenanceError):
        validate_drafting_provenance(forged,draft_context.evidence_catalog)


def test_bounded_retry_explains_categories_and_does_not_remap_first_output():
    bad=reason(finding("Compare dates.",["inline:company","web-1"],"inference"))
    good=reason(finding("Compare dates.",["document:inline:company","web-1"],"inference"))
    llm=FakeLLM(llm_response(plan_payload()),llm_response(bad.model_dump()),llm_response(good.model_dump()))
    agent=make_agent(llm);agent._model.max_attempts=2
    ctx=context();ctx.agent_outputs[AgentName.DOCUMENT]=document()
    result=agent.execute(ctx)
    assert result.status.value=="success"
    assert json.loads(result.output)['metadata']['reasoning_attempts']==2
    assert 'Internal references are allowed only in findings.supporting_source_ids' in llm.calls[-1][1]
    assert bad.findings[0].supporting_source_ids==['inline:company','web-1']


def test_invalid_hybrid_research_blocks_drafting():
    bad=reason(finding("The record proves a new statutory obligation."))
    llm=FakeLLM(llm_response(plan_payload()),llm_response(bad.model_dump()))
    draft=FakeLLM()
    ctx=context(route=(AgentName.RESEARCH,AgentName.DRAFTING))
    ctx.agent_outputs[AgentName.DOCUMENT]=document()
    result=Orchestrator({AgentName.RESEARCH:make_agent(llm),AgentName.DRAFTING:DraftingAgent(draft)}).execute(ctx)
    assert result.status.value=='error'
    assert result.agent_results[-1].status.value=='blocked'
    assert not draft.calls
