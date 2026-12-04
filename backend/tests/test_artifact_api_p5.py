import json
import httpx
import pytest
from api_test_support import create_app
from app.api.dependencies import get_execution_service
from app.schemas.task import TaskRequest
from app.schemas.routing import AgentName
from test_api import result_for

@pytest.mark.anyio
async def test_formats_are_downstream_and_downloads_are_owner_authorized(tmp_path,monkeypatch):
    monkeypatch.setenv('WEAVE_TASK_DB',str(tmp_path/'tasks.sqlite3'))
    app=create_app();seen=[]
    class Executor:
        def execute_task(self,request):
            seen.append(request.model_dump())
            result=result_for(request,[AgentName.DOCUMENT]);result.agent_results[0].output='Synthetic verified summary; human review required.'
            return result
    app.dependency_overrides[get_execution_service]=lambda:Executor()
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://localhost') as client:
            response=await client.post('/api/tasks',json={'task_id':'server-assigned','task_text':'Summarise supplied terms','output_format':'pdf'})
            assert response.status_code==200,response.text
            identifier=response.json()['task_id']
            assert 'output_format' not in seen[0]
            listing=await client.get(f'/api/tasks/{identifier}/artifacts')
            assert listing.status_code==200,listing.text
            assert listing.headers.get('x-weave-response')=='application-v1'
            artifact=listing.json()['artifacts'][0]
            downloaded=await client.get(f'/api/tasks/{identifier}/artifacts/{artifact["id"]}/download')
            assert downloaded.status_code==200 and downloaded.content.startswith(b'%PDF-')
            assert downloaded.headers.get('x-weave-response')=='application-v1'
            assert downloaded.headers['content-disposition'].startswith('attachment;')
            assert downloaded.headers['x-content-type-options']=='nosniff'
            again=await client.post(f'/api/tasks/{identifier}/artifacts',json={'format':'docx'})
            assert again.status_code==200
            client.cookies.clear()
            assert (await client.get(f'/api/tasks/{identifier}/artifacts')).status_code==404
            assert (await client.get(f'/api/tasks/{identifier}/artifacts/{artifact["id"]}/download')).status_code==404

from test_authentication_p42 import browser, PASSWORD

@pytest.mark.anyio
async def test_artifact_routes_require_real_session_and_reject_logout(browser):
    client,_=browser
    base='/api/tasks/'+'a'*32+'/artifacts'
    for method,path in [('GET',base),('POST',base),('GET',base+'/'+'b'*32+'/download')]:
        response=await client.request(method,path,headers={'X-Authenticated-User':'researcher','Authorization':'Bearer forged'},json={'format':'pdf'} if method=='POST' else None)
        assert response.status_code==401
    assert (await client.post('/api/auth/login',json={'password':PASSWORD})).status_code==200
    assert (await client.get(base)).status_code==404
    assert (await client.post('/api/auth/logout')).status_code==204
    assert (await client.get(base)).status_code==401

@pytest.mark.anyio
async def test_rendering_failure_does_not_relabel_agent_success(tmp_path,monkeypatch):
    monkeypatch.setenv('WEAVE_TASK_DB',str(tmp_path/'tasks.sqlite3'));app=create_app()
    class Executor:
        def execute_task(self,request):return result_for(request,[AgentName.DOCUMENT])
    app.dependency_overrides[get_execution_service]=lambda:Executor()
    async with app.router.lifespan_context(app):
        monkeypatch.setattr(app.state.artifacts,'generate',lambda *args:(_ for _ in ()).throw(OSError('synthetic interrupted storage')))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://localhost') as client:
            response=await client.post('/api/tasks',json={'task_id':'server-assigned','task_text':'Extract these terms','output_format':'pdf'})
            assert response.status_code==200 and response.json()['orchestration_status']=='success'
            saved=await client.get('/api/tasks/'+response.json()['task_id'])
            assert saved.json()['execution_status']=='success'
