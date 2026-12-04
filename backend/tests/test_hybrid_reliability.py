"""Targeted H1 defect regressions; established H01–H16 contracts also run unchanged."""
import json
from dataclasses import replace

import pytest

from app.agents.research_reasoning import ResearchModel, ResearchModelError
from test_research_agent import FakeLLM, llm_response, reasoning_payload
from test_research_evidence_contract import prepared, sources, finding, reason, web_evidence


def internal_web_object():
    return web_evidence(source_id='document:inline:company', title='Internal record', url=None)


def test_h1_schema_diagnostic_identifies_internal_object_category_without_repair():
    payload=reasoning_payload(evidence=[internal_web_object()])
    llm=FakeLLM(llm_response(payload))
    with pytest.raises(ResearchModelError) as caught:
        ResearchModel(llm,max_attempts=1).reason(prepared(),sources())
    diag=caught.value.attempt_diagnostics[0]
    assert diag['category']=='schema_validation_failure'
    assert diag['issues']==[{'field':'evidence.0.url','type':'string_type'}]
    assert diag['evidence_category_errors']==[{'field':'evidence.0.source_id','category':'internal_reference_in_web_evidence'}]
    assert payload['evidence'][0]['url'] is None
    assert len(llm.calls)==1  # no drop/remap or fabricated URL


def test_h1_retry_requires_regeneration_and_preserves_internal_exact_fact_contract():
    invalid=reasoning_payload(evidence=[internal_web_object()])
    valid=reason(finding()).model_dump()
    llm=FakeLLM(llm_response(invalid),llm_response(valid))
    result=ResearchModel(llm).reason(prepared(),sources())
    assert result.attempts==2
    feedback=llm.calls[1][1]
    assert 'Omit internal objects from evidence; evidence may be []' in feedback
    assert 'do not combine or paraphrase catalog facts' in feedback
    assert result.value.findings[0].statement==valid['findings'][0]['statement']
    assert result.value.evidence==[]


def test_h13_truncation_feedback_retains_evidence_namespace_contract():
    truncated=replace(llm_response('{"findings":['),finish_reason='length')
    llm=FakeLLM(truncated,llm_response(reason(finding()).model_dump()))
    call=ResearchModel(llm).reason(prepared(),sources())
    assert call.attempts==2
    assert 'output limit' in llm.calls[1][1]
    assert 'Evidence objects and conflict references remain fetched-web-only' in llm.calls[1][1]
    assert 'quote a catalog fact exactly' in llm.calls[1][1]


def test_missing_basis_is_not_invented_even_with_valid_metadata():
    evidence=web_evidence();del evidence['basis']
    llm=FakeLLM(llm_response(reasoning_payload(evidence=[evidence])))
    with pytest.raises(ResearchModelError) as caught:
        ResearchModel(llm,max_attempts=1).reason(prepared(),sources())
    assert caught.value.attempt_diagnostics[0]['issues']==[{'field':'evidence.0.basis','type':'missing'}]
    assert 'basis' not in evidence


def test_schema_diagnostic_does_not_crash_on_nonstring_internal_identifier():
    evidence=internal_web_object();evidence['source_id']=['document:inline:company']
    llm=FakeLLM(llm_response(reasoning_payload(evidence=[evidence])))
    with pytest.raises(ResearchModelError) as caught:
        ResearchModel(llm,max_attempts=1).reason(prepared(),sources())
    assert caught.value.attempt_diagnostics[0]['category']=='schema_validation_failure'


def test_repeated_category_error_exhausts_original_two_attempt_limit():
    invalid=llm_response(reasoning_payload(evidence=[internal_web_object()]))
    llm=FakeLLM(invalid,invalid)
    with pytest.raises(ResearchModelError) as caught:
        ResearchModel(llm).reason(prepared(),sources())
    assert caught.value.attempts==2 and len(llm.calls)==2
    assert all(d['evidence_category_errors'] for d in caught.value.attempt_diagnostics)


def test_context_makes_internal_evidence_prohibition_explicit_and_keeps_all_facts():
    p=prepared()
    value=json.loads(p.user_prompt.split('\n',1)[1])
    assert 'url=null' in value['reference_contract']['internal_evidence_prohibition']
    assert 'without concatenation' in value['reference_contract']['internal_evidence_prohibition']
    assert value['internal_evidence_catalog'][0]['facts']==list(p.internal_sources[0].facts)
