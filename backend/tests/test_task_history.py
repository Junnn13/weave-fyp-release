"""Persistent operational API tests with deterministic execution adapters."""
import asyncio
import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import httpx
import pytest

from api_test_support import create_app
from app.api.dependencies import get_execution_service, get_document_storage
from app.schemas.task import TaskRequest
from app.services.task_storage import TaskStorage, safe_result
from test_api import result_for
from app.schemas.routing import AgentName

SCOPE = 'a'*64

@pytest.fixture
def store(tmp_path):
    storage = TaskStorage(tmp_path/'tasks.sqlite3')
    yield storage
    storage.close()


def test_initialization_restart_recovery_and_permissions(tmp_path):
    path=tmp_path/'tasks.sqlite3'
    store=TaskStorage(path)
    a=store.create(SCOPE,'Synthetic request',[])
    b=store.create(SCOPE,'Queued request',[])
    assert store.get(SCOPE,a)['status']=='pending'
    assert store.running(a)
    assert not store.running(a)
    with pytest.raises(RuntimeError): TaskStorage(path)
    store.close()
    store=TaskStorage(path)
    assert store.get(SCOPE,a)['status']=='failed'
    assert store.get(SCOPE,b)['execution_status']=='interrupted'
    assert store.summary(SCOPE)['failed']==2
    assert os.stat(path).st_mode & 0o077 == 0
    with store.connect() as db: assert db.execute('PRAGMA user_version').fetchone()[0]==1
    store.close()


def complete(store,text='Synthetic draft',review=True):
    identifier=store.create(SCOPE,text,[])
    store.running(identifier)
    result=result_for(TaskRequest(task_id=identifier,task_text=text),[AgentName.DRAFTING] if review else [AgentName.DOCUMENT])
    store.finish(identifier,result)
    return identifier


def test_counts_filters_pagination_and_review(store):
    a=complete(store);complete(store,'Synthetic document',False)
    b=store.create(SCOPE,'Failed input',[]);store.fail(b,'Safe error')
    store.create(SCOPE,'Waiting request',[])
    c=store.create(SCOPE,'Active request',[]);store.running(c)
    assert store.summary(SCOPE)==dict(total=5,in_progress=2,pending=1,running=1,completed=1,failed=1,needs_review=1)
    assert store.list(SCOPE,page_size=2)['total']==5
    assert len(store.list(SCOPE,page=3,page_size=2)['items'])==1
    assert store.list(SCOPE,search='DRAFT')['total']==1
    assert store.list(SCOPE,search='%')['total']==0
    assert store.list(SCOPE,status='failed')['total']==1
    assert store.list(SCOPE,since=0,until=1)['total']==0
    assert store.review(SCOPE,a,'reviewed','Checked synthetic terms')=='ok'
    assert store.get(SCOPE,a)['review_note']=='Checked synthetic terms'
    assert store.get(SCOPE,a)['status']=='completed'
    assert store.review(SCOPE,a,'revision_required','Recheck evidence')=='ok'
    assert store.get(SCOPE,a)['status']=='needs_review'
    assert store.review(SCOPE,b,'reviewed','')=='conflict'
    assert store.get('b'*64,a) is None


def test_concurrent_requests_and_guarded_finish(store):
    with ThreadPoolExecutor(max_workers=8) as workers:
        ids=list(workers.map(lambda i:complete(store,f'Synthetic {i}'),range(40)))
    assert len(set(ids))==40
    assert store.summary(SCOPE)['needs_review']==40
    store.fail(ids[0],'Late failure')
    assert store.get(SCOPE,ids[0])['status']=='needs_review'


def test_sensitive_payload_and_retention(store):
    request=TaskRequest(task_id='sensitive-test',task_text='Synthetic terms',metadata={'api_key':'SECRET'})
    result=result_for(request,[AgentName.DOCUMENT])
    result.agent_results[0].metadata={'api_key':'SECRET','raw_response':'RAW','reason':'output_limit_exceeded','attempts':2,'attempt_diagnostics':[{'attempt':1,'category':'completion_truncated','finish_reason':'length','raw_response':'RAW'}]}
    result.agent_results[0].output=json.dumps({'metadata':{'credentials':'SECRET'},'sources':[{'extracted_text':'FULL TEXT','storage_path':'/private/file','id':'source'}],'evidence':['necessary excerpt']})
    result.final_output=result.agent_results[0].output
    safe=json.dumps(safe_result(result))
    for secret in ('SECRET','RAW','FULL TEXT','/private/file'): assert secret not in safe
    assert 'necessary excerpt' in safe
    assert '"reason": "output_limit_exceeded"' in safe
    assert '"attempts": 2' in safe
    assert 'completion_truncated' in safe
    identifier=complete(store)
    with store.connect() as db: db.execute('UPDATE tasks SET created_at=0 WHERE id=?',(identifier,))
    assert store.get(SCOPE,identifier) is None


@pytest.fixture
def anyio_backend():return 'asyncio'

@pytest.mark.anyio
async def test_api_history_review_restart_and_upload_expiry(tmp_path,monkeypatch):
    monkeypatch.setenv('WEAVE_TASK_DB',str(tmp_path/'history.sqlite3'))
    monkeypatch.setenv('WEAVE_DOCUMENT_ROOT',str(tmp_path))
    get_document_storage.cache_clear()
    class Service:
        def execute_task(self,request):return result_for(request,[AgentName.DRAFTING])
    app=create_app();app.dependency_overrides[get_execution_service]=Service
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://localhost') as client:
            assert (await client.get('/api/tasks/summary')).json()['total']==0
            assert 'HttpOnly' in (await client.get('/api/tasks')).headers.get('set-cookie','') or client.cookies
            uploaded=(await client.post('/api/documents',files={'file':('terms.txt',b'Synthetic terms','text/plain')})).json()
            submitted=await client.post('/api/tasks',json={'task_id':'client-id','task_text':'Read synthetic terms','upload_ids':[uploaded['id']]})
            assert submitted.status_code==200,submitted.text
            identifier=submitted.json()['task_id']
            assert identifier!='client-id' and len(identifier)==32
            record=(await client.get('/api/tasks/'+identifier)).json()
            assert record['status']=='needs_review' and record['attachments'][0]['available']
            assert 'storage_path' not in json.dumps(record)
            assert (await client.patch(f'/api/tasks/{identifier}/review',json={'status':'reviewed','note':'Checked'})).json()['review_status']=='reviewed'
            cookies=dict(client.cookies)
            assert (await client.get('/api/tasks?search=synthetic&status=completed&since=2020-01-01')).json()['total']==1
            for path in ('/api/tasks/not-an-id','/api/tasks/'+'f'*32): assert (await client.get(path)).status_code==404
            for query in ('page=0','page_size=101','status=invalid','since=2026-11-11&until=2026-01-01'):
                assert (await client.get('/api/tasks?'+query)).status_code==422
            assert (await client.patch(f'/api/tasks/{identifier}/review',json={'status':'legal_approval'})).status_code==422
            assert (await client.get('/api/tasks',headers={'origin':'https://evil.example'})).status_code==403
            # Expiry uses the real P1 cleanup, never extends upload retention.
            from app.services.document_storage import DocumentStorage
            storage=DocumentStorage(tmp_path)
            with storage.directory() as fd:
                name=uploaded['id']+'.json'
                meta=storage._read_meta(fd,name);meta['expires_at']=0
                descriptor=os.open(name,os.O_WRONLY|os.O_TRUNC,dir_fd=fd)
                with os.fdopen(descriptor,'w') as stream:json.dump(meta,stream)
            storage.cleanup()
            assert not (await client.get('/api/tasks/'+identifier)).json()['attachments'][0]['available']
    app=create_app()
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://localhost',cookies=cookies) as client:
            record=(await client.get('/api/tasks/'+identifier)).json()
            assert record['review_status']=='reviewed' and record['review_note']=='Checked' and record['result']
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://localhost') as stranger:
            assert (await stranger.get('/api/tasks/'+identifier)).status_code==404
    get_document_storage.cache_clear()

@pytest.mark.anyio
async def test_api_execution_failure_and_concurrency(tmp_path,monkeypatch):
    monkeypatch.setenv('WEAVE_TASK_DB',str(tmp_path/'history.sqlite3'))
    class Service:
        def execute_task(self,request):raise ValueError('SECRET provider debug')
    app=create_app();app.dependency_overrides[get_execution_service]=Service
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://localhost') as client:
            await client.get('/api/tasks/summary')
            responses=await asyncio.gather(*[client.post('/api/tasks',json={'task_id':'ignored','task_text':f'Synthetic {i}'}) for i in range(6)])
            assert all(r.status_code==500 for r in responses)
            data=(await client.get('/api/tasks')).json()
            assert data['total']==6 and all(r['status']=='failed' for r in data['items'])
            assert 'SECRET' not in json.dumps(data)

@pytest.mark.anyio
async def test_returned_execution_error_is_saved(tmp_path,monkeypatch):
    from app.services.execution import WeaveExecutionService
    monkeypatch.setenv('WEAVE_TASK_DB',str(tmp_path/'history.sqlite3'))
    app=create_app()
    app.dependency_overrides[get_execution_service]=lambda:WeaveExecutionService(classifier=None,agents={})
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://localhost') as client:
            await client.get('/api/tasks/summary')
            response=await client.post('/api/tasks',json={'task_id':'ignored','task_text':'Synthetic task'})
            assert response.status_code==200
            identifier=response.json()['task_id']
            record=(await client.get('/api/tasks/'+identifier)).json()
            assert record['status']=='failed' and record['result']['errors'][0]['code']=='classifier_unavailable'
            assert (await client.patch(f'/api/tasks/{identifier}/review',json={'status':'reviewed'})).status_code==409

@pytest.mark.anyio
async def test_cancelled_browser_worker_still_persists(tmp_path,monkeypatch):
    import threading
    monkeypatch.setenv('WEAVE_TASK_DB',str(tmp_path/'history.sqlite3'))
    started=threading.Event();release=threading.Event()
    class Service:
        def execute_task(self,request):
            started.set();assert release.wait(timeout=5)
            return result_for(request,[AgentName.DRAFTING])
    app=create_app();app.dependency_overrides[get_execution_service]=Service
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://localhost') as client:
            await client.get('/api/tasks/summary')
            work=asyncio.create_task(client.post('/api/tasks',json={'task_id':'ignored','task_text':'Synthetic waiting task'}))
            for _ in range(100):
                if started.is_set():break
                await asyncio.sleep(.01)
            assert started.is_set()
            work.cancel()
            with pytest.raises(asyncio.CancelledError):await work
            release.set()
            await app.state.workflow_runtime.wait_for_idle(timeout=5)
            record=(await client.get('/api/tasks')).json()['items'][0]
            assert record['status']=='needs_review'
            assert (await client.get('/api/tasks/'+record['id'])).json()['result']['final_output']


def test_blocked_execution_cannot_be_marked_completed(store):
    identifier=complete(store)
    with store.connect() as db:db.execute("UPDATE tasks SET execution_status='blocked' WHERE id=?",(identifier,))
    assert store.review(SCOPE,identifier,'reviewed','')=='conflict'
    assert store.review(SCOPE,identifier,'revision_required','Need missing input')=='ok'
    assert store.get(SCOPE,identifier)['status']=='needs_review'

@pytest.mark.anyio
async def test_overload_records_failed_admission(tmp_path,monkeypatch):
    import threading
    from app.services.workflow_runtime import WorkflowRuntime
    monkeypatch.setenv('WEAVE_TASK_DB',str(tmp_path/'history.sqlite3'))
    started=threading.Event();release=threading.Event()
    class Service:
        def execute_task(self,request):
            started.set();assert release.wait(timeout=5)
            return result_for(request,[AgentName.DRAFTING])
    runtime=WorkflowRuntime(max_active_workflows=1,max_queued_workflows=0,admission_timeout_seconds=.02)
    app=create_app(workflow_runtime=runtime);app.dependency_overrides[get_execution_service]=Service
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://localhost') as client:
            await client.get('/api/tasks/summary')
            first=asyncio.create_task(client.post('/api/tasks',json={'task_id':'ignored','task_text':'Synthetic admitted task'}))
            for _ in range(100):
                if started.is_set():break
                await asyncio.sleep(.01)
            assert started.is_set()
            second=await client.post('/api/tasks',json={'task_id':'ignored','task_text':'Synthetic overloaded task'})
            assert second.status_code==503 and second.headers['retry-after']=='1'
            release.set();assert (await first).status_code==200
            counts=(await client.get('/api/tasks/summary')).json()
            assert counts['failed']==1 and counts['needs_review']==1 and counts['in_progress']==0


def test_unknown_schema_version_rejected(tmp_path):
    import sqlite3
    path=tmp_path/'history.sqlite3'
    with sqlite3.connect(path) as db:db.execute('PRAGMA user_version=2')
    with pytest.raises(RuntimeError,match='Unsupported'):TaskStorage(path)
    with sqlite3.connect(path) as db:assert db.execute('PRAGMA user_version').fetchone()[0]==2
