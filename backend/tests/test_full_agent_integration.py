"""P3 deterministic fault injection. These tests are NOT live-provider evidence."""
from __future__ import annotations
import json
import os
from pathlib import Path
import subprocess
import sys

import httpx
import pytest

from api_test_support import create_app
from app.api.dependencies import get_execution_service,get_document_storage
from app.agents.document import DocumentAgent
from app.agents.drafting import DraftingAgent
from app.agents.research import ResearchAgent
from app.llm.base import LLMResponse,LLMUsage
from app.research.search import BraveSearchConfig,BraveSearchProvider
from app.research.fetch import SafeHttpFetcher
from app.schemas.routing import AgentName,RouteDecision
from app.services.execution import WeaveExecutionService
from test_document_upload import Classifier,DocumentProvider,DraftProvider,pdf_bytes
from test_research_agent import FakeLLM,llm_response,plan_payload,reasoning_payload

@pytest.fixture
def anyio_backend():return 'asyncio'


@pytest.mark.skip(reason="The development evidence observer is excluded from the release.")
def test_evidence_observer_preserves_real_adapter_contracts(tmp_path):
    root=Path(__file__).resolve().parents[2]
    code=r'''
import json,os
from pathlib import Path
import httpx
from app.llm.deepseek import DeepSeekConfig,DeepSeekProvider
from app.research.search import BraveSearchConfig,BraveSearchProvider
from app.research.fetch import SafeHttpFetcher
from app.services.execution import WeaveExecutionService
from app.schemas.task import TaskRequest
import scripts.full_agent_integration_backend

def handler(request):
    if request.url.path=='/chat/completions':
        return httpx.Response(200,json={'id':'synthetic-id','model':'synthetic','choices':[{'message':{'content':'{"ok":true}'},'finish_reason':'stop'}]})
    if request.url.host=='search.test':
        return httpx.Response(200,json={'web':{'results':[{'title':'Synthetic rule','url':'https://public.test/rule','description':'Synthetic snippet'}]}})
    return httpx.Response(200,headers={'Content-Type':'text/html'},text='<html><title>Synthetic</title><p>Synthetic rule evidence.</p></html>')
client=httpx.Client(transport=httpx.MockTransport(handler))
llm=DeepSeekProvider(DeepSeekConfig(api_key=os.environ['DEEPSEEK_API_KEY']),client)
response=llm.complete_json(system_prompt='Synthetic prompt',user_prompt='Synthetic task')
assert response.content=='{"ok":true}' and response.request_id=='synthetic-id'
search=BraveSearchProvider(BraveSearchConfig(api_key='synthetic',endpoint='https://search.test/search'),client)
assert search.search('synthetic rule',5)[0].provider=='brave'
fetch=SafeHttpFetcher(client,resolver=lambda host:['93.184.216.34'])
assert fetch.fetch('https://public.test/rule').text=='Synthetic Synthetic rule evidence.'
result=WeaveExecutionService(classifier=None,agents={}).execute_task(TaskRequest(task_id='observer-task',task_text='Synthetic'))
assert result.errors[0].code=='classifier_unavailable'
events=[json.loads(line) for line in (Path(os.environ['WEAVE_P3_EVIDENCE'])/'provider_events.jsonl').read_text().splitlines()]
for kind in ('llm_completed','search_completed','fetch_completed','execution_finished'):assert any(e['kind']==kind for e in events),kind
assert 'observer-secret-sentinel' not in json.dumps(events)
assert 'Synthetic rule evidence.' not in json.dumps(events) # full fetched text is outside ordinary logs
'''
    evidence=tmp_path/'evidence';evidence.mkdir()
    env={**os.environ,'PYTHONPATH':str(root/'backend')+':'+str(root),'WEAVE_P3_EVIDENCE':str(evidence),'WEAVE_P3_SOURCE_CACHE':str(tmp_path/'source-cache'),'DEEPSEEK_API_KEY':'observer-secret-sentinel'}
    result=subprocess.run([sys.executable,'-c',code],cwd=root,env=env,text=True,capture_output=True)
    assert result.returncode==0,result.stderr


@pytest.mark.anyio
@pytest.mark.parametrize('scenario',['search_timeout','search_429','search_empty','fetch_timeout','fetch_soft_404','research_llm_failure','drafting_llm_failure','missing_document','document_failure'])
async def test_multistage_failures_are_honest_and_persistent(tmp_path,monkeypatch,scenario):
    monkeypatch.setenv('WEAVE_TASK_DB',str(tmp_path/'history.sqlite3'))
    monkeypatch.setenv('WEAVE_DOCUMENT_ROOT',str(tmp_path));get_document_storage.cache_clear()
    class DraftFailure:
        def complete_json(self,**kwargs):raise RuntimeError('SECRET raw provider error /private/file')
    def search_handler(request):
        if scenario=='search_timeout':raise httpx.ReadTimeout('SECRET timeout',request=request)
        if scenario=='search_429':return httpx.Response(429,json={'error':'SECRET quota detail'})
        if scenario=='search_empty':return httpx.Response(200,json={'web':{'results':[]}})
        return httpx.Response(200,json={'web':{'results':[{'title':'Synthetic rule','url':'https://agency.gov/rule','description':'Synthetic rule'}]}})
    def fetch_handler(request):
        if scenario=='fetch_timeout':raise httpx.ReadTimeout('SECRET fetch detail',request=request)
        if scenario=='fetch_soft_404':return httpx.Response(200,headers={'Content-Type':'text/html'},text='<title>Error</title><p>Sorry, something went wrong. File Not Found. Technical Details SharePoint.</p>')
        return httpx.Response(200,headers={'Content-Type':'text/html'},text='<p>Retain records for five years.</p>')
    search=BraveSearchProvider(BraveSearchConfig(api_key='synthetic'),httpx.Client(transport=httpx.MockTransport(search_handler)))
    fetch=SafeHttpFetcher(httpx.Client(transport=httpx.MockTransport(fetch_handler)),resolver=lambda host:['93.184.216.34'])
    model=FakeLLM(llm_response(plan_payload()),llm_response(reasoning_payload()))
    if scenario=='research_llm_failure':model=FakeLLM(RuntimeError('SECRET private model error'))
    research=ResearchAgent(model,search,fetch,max_model_attempts=1)
    app=create_app()
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://localhost') as client:
            await client.get('/api/tasks/summary')
            upload=(await client.post('/api/documents',files={'file':('synthetic.pdf',pdf_bytes(),'application/pdf')})).json()
            selected=['document','research','drafting']
            doc=DocumentProvider(fail=scenario=='document_failure')
            draft=DraftFailure() if scenario=='drafting_llm_failure' else DraftProvider(upload['id'])
            agents={AgentName.DOCUMENT:DocumentAgent(tmp_path,doc,max_reasoning_attempts=1),AgentName.RESEARCH:research,AgentName.DRAFTING:DraftingAgent(draft,max_model_attempts=1)}
            service=WeaveExecutionService(classifier=Classifier(),agents=agents,router=lambda *_:RouteDecision(agents=selected,reasoning='Explicit deterministic fault-test route; not live routing evidence',router_version='router-v0.4'))
            app.dependency_overrides[get_execution_service]=lambda:service
            data={'task_id':'ignored','task_text':'Read synthetic contract, research current retention rule and draft an internal note.'}
            if scenario!='missing_document':data['upload_ids']=[upload['id']]
            response=await client.post('/api/tasks',json=data);assert response.status_code==200
            result=response.json()
            assert result['orchestration_status'] in ('error','blocked')
            assert result['final_output'] is None
            assert result['errors'] and all(secret not in json.dumps(result) for secret in ('SECRET','/private/file'))
            stored=(await client.get('/api/tasks/'+result['task_id'])).json()
            assert stored['status']=='failed' and stored['result']['errors']
            assert (await client.patch('/api/tasks/'+result['task_id']+'/review',json={'status':'reviewed'})).status_code==409
            if scenario in ('search_timeout','search_429','search_empty','fetch_timeout','fetch_soft_404','research_llm_failure'):
                assert result['agent_results'][0]['status']=='success'
                assert result['agent_results'][1]['status'] in ('blocked','error')
                assert result['agent_results'][2]['status']=='blocked'
                assert not getattr(draft,'calls',[])
            if scenario=='drafting_llm_failure':assert [a['status'] for a in result['agent_results']]==['success','success','error']
    get_document_storage.cache_clear()

@pytest.mark.anyio
async def test_real_llm_http_failure_is_persisted_without_body_or_credentials(tmp_path,monkeypatch,caplog):
    import logging
    from app.classifiers.deepseek import DeepSeekClassifier
    from app.llm.deepseek import DeepSeekConfig,DeepSeekProvider
    monkeypatch.setenv('WEAVE_TASK_DB',str(tmp_path/'history.sqlite3'))
    def handler(request):return httpx.Response(503,json={'error':'PRIVATE_PROVIDER_BODY_SENTINEL'})
    provider=DeepSeekProvider(DeepSeekConfig(api_key='PRIVATE_API_KEY_SENTINEL'),httpx.Client(transport=httpx.MockTransport(handler)))
    service=WeaveExecutionService(classifier=DeepSeekClassifier(provider),agents={})
    app=create_app();app.dependency_overrides[get_execution_service]=lambda:service
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://localhost') as client:
            with caplog.at_level(logging.INFO):
                response=await client.post('/api/tasks',json={'task_id':'ignored','task_text':'SYNTHETIC_TASK_DESCRIPTION_SENTINEL'})
            assert response.status_code==200
            result=response.json();assert result['errors'][0]['code']=='classification_failed'
            record=(await client.get('/api/tasks/'+result['task_id'])).json()
            assert record['status']=='failed' and record['result']['classification'] is None
            for secret in ('PRIVATE_PROVIDER_BODY_SENTINEL','PRIVATE_API_KEY_SENTINEL'):
                assert secret not in response.text and secret not in json.dumps(record) and secret not in caplog.text
            assert 'SYNTHETIC_TASK_DESCRIPTION_SENTINEL' not in caplog.text

@pytest.mark.parametrize('title,body,rejected',[
    ('Error','Sorry, something went wrong. File Not Found. Technical Details SharePoint.',True),
    ('Page not found','Page not found.',True),
    ('Access denied','Access denied.',True),
    ('Error-handling guidance','This guideline explains how to handle file not found errors.',False),
    ('Annual submission','Annual returns must be lodged within thirty days.',False),
])
def test_soft_error_pages_are_not_successful_retrievals(title,body,rejected):
    from app.research.fetch import FetchError
    client=httpx.Client(transport=httpx.MockTransport(lambda request:httpx.Response(200,headers={'Content-Type':'text/html'},text=f'<title>{title}</title><p>{body}</p>')))
    fetch=SafeHttpFetcher(client,resolver=lambda host:['93.184.216.34'])
    if rejected:
        with pytest.raises(FetchError,match='instead of source content') as exc:fetch.fetch('https://ssm.com.my/guide')
        assert exc.value.code=='unusable_error_page'
    else:assert fetch.fetch('https://ssm.com.my/guide').text
