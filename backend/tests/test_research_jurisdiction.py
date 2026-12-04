"""J01–J15: deterministic scope checks and explicit non-entailment controls."""
import json
import pytest

from app.agents.research_jurisdiction import (
    ResearchJurisdictionError, publisher_scope, requested_scope,
    source_scope_warnings, validate_plan_scope, validate_claim_jurisdiction,
)
from app.agents.research import _select_candidates
from app.agents.research_reasoning import ResearchModel, ResearchModelError, prepare_research_context
from app.schemas.research import ResearchSource, ResearchPlan, ResearchReasoning
from test_research_agent import (
    FakeLLM, FakeSearch, FakeFetch, context, fetched, llm_response,
    make_agent, plan_payload, reasoning_payload, search_result,
)

NPRA = 'What does Malaysian NPRA guidance require for supplement claims?'


def source(url='https://npra.gov.my/guideline', identity='web-1', fetched=True):
    return ResearchSource(source_id=identity, url=url, title='Synthetic guideline', snippet='',
        rank=1, provider='brave', query='guideline', quality_hint='official_government_or_regulator', fetched=fetched)


def reasoning(statement, refs=('web-1',)):
    return ResearchReasoning.model_validate(reasoning_payload(findings=[{
        'statement':statement,'supporting_source_ids':list(refs),'basis':'source_fact','confidence':'low'}]))


def declared_foreign_evidence(value, web):
    from app.schemas.research import ResearchEvidence
    value.evidence=[ResearchEvidence(source_id=web.source_id,title=web.title,url=web.url,
        fact='Ghana FDA requires a registration dossier.',basis='source_fact')]
    return value


def test_j01_npra_request_and_known_official_publisher():
    scope = requested_scope(NPRA)
    assert scope.mode == 'single' and scope.countries == ['Malaysia'] and scope.regulators == ['NPRA']
    p = prepare_research_context(NPRA, ResearchPlan.model_validate(plan_payload()), [source()],
        {'web-1':fetched(url=source().url)}, [])
    data = json.loads(p.user_prompt.split('\n',1)[1])
    assert data['sources'][0]['publisher_jurisdiction'] == 'Malaysia'
    assert not any('no fetched known official' in w for w in p.warnings)


def test_j02_foreign_only_is_retained_with_missing_primary_warning():
    web = [source('https://fdaghana.gov.gh/guideline')]
    warnings = source_scope_warnings(requested_scope(NPRA), web)
    assert any('no fetched known official publisher matches' in w for w in warnings)
    assert any('selected foreign-publisher sources (web-1)' in w for w in warnings)
    assert web[0].url == 'https://fdaghana.gov.gh/guideline'


def test_j03_mixed_sources_prefer_requested_regulator_without_removing_foreign():
    candidates = [search_result('https://fdaghana.gov.gh/a'), search_result('https://npra.gov.my/a')]
    selected = _select_candidates([candidates], requested_scope(NPRA))
    assert [s.url for s in selected] == [candidates[1].url,candidates[0].url]
    warnings = source_scope_warnings(requested_scope(NPRA), [source(),source(candidates[0].url,'web-2')])
    assert any('web-2' in w for w in warnings)
    assert not any('no fetched known official' in w for w in warnings)


def test_j04_explicit_ghana_question_accepts_ghana_plan_and_evidence():
    scope=requested_scope('What does Ghana FDA guidance require for supplement claims?')
    assert scope.countries == ['Ghana'] and scope.mode == 'single'
    validate_plan_scope(ResearchPlan.model_validate(plan_payload(search_queries=['Ghana FDA supplement guidance'])),scope)
    validate_claim_jurisdiction(reasoning('Ghana FDA requires a dossier.'),[source('https://fdaghana.gov.gh/g')])
    assert not any('foreign-publisher' in w for w in source_scope_warnings(scope,[source('https://fdaghana.gov.gh/g')]))


def test_j05_cross_border_comparison_preserves_both_jurisdictions():
    scope=requested_scope('Compare Malaysia NPRA and Ghana FDA supplement requirements.')
    assert scope.mode=='comparative' and scope.countries==['Ghana','Malaysia']
    validate_plan_scope(ResearchPlan.model_validate(plan_payload(search_queries=['Ghana FDA claims'])),scope)
    candidates=[search_result('https://fdaghana.gov.gh/g'),search_result('https://npra.gov.my/g')]
    assert _select_candidates([candidates],scope)==candidates


def test_j06_ambiguous_or_unspecified_jurisdiction_is_not_invented():
    scope=requested_scope('What supplement registration guidance applies?')
    assert scope.mode=='unspecified' and scope.countries==[]
    assert any('unresolved' in w for w in source_scope_warnings(scope,[source()]))
    assert requested_scope('What does Ghana NPRA guidance require?').mode=='ambiguous'


@pytest.mark.parametrize('task,regulator,host',[
    ('What does Malaysian SSM annual-return guidance require?','SSM','ssm.com.my'),
    ('What does Bank Negara guidance require?','BNM','bnm.gov.my'),
],ids=['J07-SSM','J08-BNM'])
def test_named_malaysian_regulators(task,regulator,host):
    assert requested_scope(task).regulators==[regulator]
    assert publisher_scope('https://'+host+'/g')['publisher_regulator']==regulator


def test_j09_nonregulatory_task_and_us_pronoun_control():
    scope=requested_scope('Please remind us about the stationery meeting.')
    assert scope.mode=='non_regulatory' and scope.countries==[]
    assert source_scope_warnings(scope,[source()])==[]


def test_j10_foreign_evidence_cannot_prove_explicit_malaysian_requirement():
    web=source('https://fdaghana.gov.gh/g');web.title='Ghana FDA supplement registration guidance'
    with pytest.raises(ResearchJurisdictionError) as caught:
        validate_claim_jurisdiction(declared_foreign_evidence(reasoning('NPRA requires registration within three years.'),web),[web])
    assert caught.value.category=='foreign_only_support_for_malaysian_attribution'


def test_j11_explicitly_labelled_foreign_comparison_is_allowed():
    validate_claim_jurisdiction(reasoning('Ghana FDA requires a dossier; comparison only, not Malaysian law.'),[source('https://fdaghana.gov.gh/g')])


def test_j12_secondary_npra_name_is_not_primary_and_failed_primary_is_not_available():
    sources=[source('https://consultancy.example/npra-malaysia'),source(fetched=False)]
    warnings=source_scope_warnings(requested_scope(NPRA),sources)
    assert any('missing evidence, not absence of requirements' in w for w in warnings)


def test_j13_official_identity_is_not_claim_entailment():
    # Intentionally unsupported fixture: identity guard does not claim to detect it.
    validate_claim_jurisdiction(reasoning('NPRA requires all tablets to be purple.'),[source()])
    assert any('does not verify source passage support' in w for w in source_scope_warnings(requested_scope(NPRA),[source()]))


def test_j14_misleading_titles_and_host_suffixes_do_not_grant_publisher_identity():
    for url in ['https://npra.gov.my.evil.example/a','https://example.gov.my/a','https://consultancy.example/NPRA']:
        s=source(url);s.title='Official Malaysian NPRA guidelines'
        assert publisher_scope(s.url)['publisher_jurisdiction'] is None


def test_j15_international_guidance_is_retained_without_domestic_equivalence():
    s=source('https://www.who.int/g')
    assert publisher_scope(s.url)['publisher_jurisdiction']=='international'
    assert not any('selected foreign-publisher' in w for w in source_scope_warnings(requested_scope(NPRA),[source(),s]))
    validate_claim_jurisdiction(reasoning('NPRA requires a stability study.'),[s])  # no deterministic contradiction; not verified truth


def test_prior_j1_plan_is_rejected_before_search_and_bounded_retry_regenerates():
    bad=plan_payload(search_queries=['NPRA Ghana claims','Ghana FDA quality','NPRA Ghana registration'])
    good=plan_payload(search_queries=['NPRA Malaysia health supplements'])
    llm=FakeLLM(llm_response(bad),llm_response(good))
    call=ResearchModel(llm).plan('What does NPRA guidance require?',None)
    assert call.attempts==2 and call.value.search_queries==good['search_queries']
    assert 'jurisdiction_plan_contradiction' in llm.calls[1][1]
    assert 'Malaysia' in llm.calls[0][1]
    assert bad['search_queries'][0]=='NPRA Ghana claims'  # no query rewriting


def test_exhausted_wrong_plan_does_not_spend_search_calls():
    llm=FakeLLM(llm_response(plan_payload(search_queries=['NPRA Ghana claims'])))
    search=FakeSearch({})
    agent=make_agent(llm,search=search)
    execution=context();execution.task_text=NPRA
    result=agent.execute(execution)
    assert result.status.value=='error' and not search.calls
    assert result.metadata['attempt_diagnostics'][0]['jurisdiction_category']=='jurisdiction_plan_contradiction'


def test_explicit_malaysian_attribution_retries_without_rewriting_foreign_fact():
    from app.agents.research_reasoning import PreparedResearchContext
    web=source('https://fdaghana.gov.gh/g');web.title='Ghana FDA supplement registration guidance'
    bad=declared_foreign_evidence(reasoning('Under Malaysian law, every supplement must use Ghana registration.'),web).model_dump()
    good=reasoning('Ghana guidance is a foreign comparison, not Malaysian law.').model_dump()
    llm=FakeLLM(llm_response(bad),llm_response(good))
    call=ResearchModel(llm).reason(PreparedResearchContext('Supplied evidence',[],False),[web])
    assert call.attempts==2
    assert 'foreign_only_support_for_malaysian_attribution' in llm.calls[1][1]


def test_publisher_country_alone_does_not_establish_a_claim_contradiction():
    web=source('https://fdaghana.gov.gh/g')
    validate_claim_jurisdiction(reasoning('NPRA requires registration.'),[web])
    web.title='Ghana FDA comparison of Malaysian NPRA and Ghana requirements'
    validate_claim_jurisdiction(declared_foreign_evidence(reasoning('NPRA requires registration.'),web),[web])
    web.title='Ghana FDA supplement guidance'
    reported=declared_foreign_evidence(reasoning('NPRA requires registration.'),web)
    reported.evidence[0].fact='Ghana FDA reports Malaysian NPRA registration requirements.'
    validate_claim_jurisdiction(reported,[web])


def test_comparative_publisher_labels_and_scope_survive_drafting_projection():
    from test_drafting_agent import context as draft_context, research_output
    from app.agents.drafting_reasoning import prepare_drafting_context
    from app.schemas.routing import AgentName
    execution=draft_context(route=(AgentName.RESEARCH,AgentName.DRAFTING))
    upstream=json.loads(research_output())
    upstream['jurisdiction_scope']=requested_scope('Compare Malaysia NPRA and Ghana FDA guidance.').model_dump()
    upstream['sources'][0].update(publisher_scope('https://fdaghana.gov.gh/g'))
    execution.agent_outputs[AgentName.RESEARCH]=json.dumps(upstream)
    payload=json.loads(prepare_drafting_context(execution).user_prompt.split('\n',1)[1])
    projection=json.loads(payload['sections']['research_output']['serialized_data'])
    assert projection['jurisdiction_scope']['mode']=='comparative'
    assert projection['sources'][0]['publisher_jurisdiction']=='Ghana'
    assert projection['sources'][0]['publisher_regulator']=='Ghana FDA'
