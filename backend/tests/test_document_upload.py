"""Synthetic upload/security and real-agent integration with deterministic providers.

These tests are NOT live DeepSeek/Brave evidence.
"""
import io
import json
import os
import subprocess
import time
import zipfile

import httpx
import pytest
from docx import Document
from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject, NumberObject

from api_test_support import create_app
from app.api.dependencies import get_document_storage, get_execution_service
from app.agents.document import DocumentAgent
from app.agents.document_binary import extract_binary
from app.agents.document_extraction import LocalFileExtractor, ExtractionFailure
from app.agents.drafting import DraftingAgent
from app.agents.research import ResearchAgent
from app.llm.base import LLMResponse, LLMUsage
from app.schemas.document import DocumentOutput, ProvidedFile
from app.schemas.execution import ExecutionContext, ExecutionMode
from app.schemas.routing import AgentName, RouteDecision
from app.schemas.classification import ClassificationResult
from app.schemas.research import SearchResult, FetchedSource
from app.services.document_storage import DocumentStorage, UploadError, MAX_UPLOAD_BYTES
from app.services.execution import WeaveExecutionService


def pdf_bytes(text="SYNTHETIC CONTRACT. Payment is due within 30 days.", *, pages=1, encrypted=False, image_only=False):
    writer = PdfWriter()
    for _ in range(pages):
        page = writer.add_blank_page(width=612, height=792)
        if text:
            font = DictionaryObject({NameObject('/Type'):NameObject('/Font'), NameObject('/Subtype'):NameObject('/Type1'), NameObject('/BaseFont'):NameObject('/Helvetica')})
            page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'):DictionaryObject({NameObject('/F1'):writer._add_object(font)})})
            stream = DecodedStreamObject()
            safe = text.replace('\\','\\\\').replace('(','\\(').replace(')','\\)')
            stream.set_data(f'BT /F1 12 Tf 40 700 Td ({safe}) Tj ET'.encode())
            page[NameObject('/Contents')] = writer._add_object(stream)
        if image_only:
            image = DecodedStreamObject()
            image.set_data(b'\xff\xff\xff')
            image.update({NameObject('/Type'):NameObject('/XObject'),NameObject('/Subtype'):NameObject('/Image'),
                          NameObject('/Width'):NumberObject(1),NameObject('/Height'):NumberObject(1),
                          NameObject('/ColorSpace'):NameObject('/DeviceRGB'),NameObject('/BitsPerComponent'):NumberObject(8)})
            page[NameObject('/Resources')] = DictionaryObject({NameObject('/XObject'):DictionaryObject({NameObject('/Image1'):writer._add_object(image)})})
            stream=DecodedStreamObject();stream.set_data(b'q 50 0 0 50 40 700 cm /Image1 Do Q')
            page[NameObject('/Contents')] = writer._add_object(stream)
    if encrypted: writer.encrypt('synthetic-password')
    output=io.BytesIO(); writer.write(output); return output.getvalue()


def docx_bytes():
    document=Document(); document.add_paragraph('SYNTHETIC contract terms')
    table=document.add_table(rows=1, cols=2)
    table.cell(0,0).text='Payment'; table.cell(0,1).text='30 days'
    document.add_paragraph('End of synthetic terms')
    output=io.BytesIO(); document.save(output); return output.getvalue()


@pytest.fixture
def store(tmp_path): return DocumentStorage(tmp_path)


@pytest.fixture
def scope(): return 'a'*64


@pytest.fixture
def anyio_backend(): return 'asyncio'


@pytest.fixture
async def client(tmp_path, monkeypatch):
    monkeypatch.setenv('WEAVE_DOCUMENT_ROOT',str(tmp_path))
    get_document_storage.cache_clear()
    app=create_app()
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://localhost') as c:
            yield c,app,tmp_path
    get_document_storage.cache_clear()


@pytest.mark.anyio
@pytest.mark.parametrize('filename,content,mime',[
    ('terms.txt',b'Payment within 30 days','text/plain'),
    ('terms.md',b'# Contract\nPayment within 30 days','text/markdown'),
    ('terms.csv',b'clause,value\npayment,30 days','text/csv'),
    ('terms.json',b'{"payment":"30 days"}','application/json'),
], ids=['txt','md','csv','json'])
async def test_text_upload_and_reuse(client,filename,content,mime):
    c,app,root=client
    response=await c.post('/api/documents',files={'file':(filename,content,mime)})
    assert response.status_code==201,response.text
    meta=response.json()
    assert set(meta)=={'id','filename','size_bytes','media_type','created_at','expires_at'}
    assert meta['size_bytes']==len(content)
    assert 'HttpOnly' in response.headers['set-cookie'] and 'SameSite=strict' in response.headers['set-cookie']
    assert (await c.get('/api/documents')).json()['documents']==[meta]
    store=get_document_storage()
    file=store.resolve(c.cookies.get('weave_upload_scope'),[meta['id']])[0]
    extracted=LocalFileExtractor(root).extract(file)
    assert extracted.source.id==meta['id'] and extracted.source.filename==filename
    assert '30 days' in extracted.source.extracted_text
    assert str(root) not in response.text
    assert (await c.delete('/api/documents/'+meta['id'])).status_code==204
    assert (await c.get('/api/documents')).json()=={'documents':[]}
    assert list((root/'.weave-uploads').iterdir())==[]


@pytest.mark.parametrize('extension,raw,expected',[
    ('.pdf',pdf_bytes(),'30 days'),('.docx',docx_bytes(),'30 days')], ids=['pdf','docx'])
def test_binary_text_source_and_readable_order(tmp_path,extension,raw,expected):
    (tmp_path/('terms'+extension)).write_bytes(raw)
    extracted=LocalFileExtractor(tmp_path).extract(ProvidedFile(id='source',filename='terms'+extension,storage_path='terms'+extension))
    assert expected in extracted.source.extracted_text
    assert extracted.source.id=='source' and not extracted.source.truncated
    if extension=='.docx':
        assert extracted.source.extracted_text.index('SYNTHETIC') < extracted.source.extracted_text.index('Payment') < extracted.source.extracted_text.index('End')
        assert any('headers' in w for w in extracted.warnings)


@pytest.mark.anyio
@pytest.mark.parametrize('name,raw,mime,code,status',[
    ('empty.txt',b'','text/plain','empty_file',422),
    ('program.exe',b'payload','application/octet-stream','unsupported_format',422),
    ('large.txt',b'x'*(MAX_UPLOAD_BYTES+1),'text/plain','file_too_large',413),
    ('terms.txt',b'text','application/pdf','media_mismatch',422),
    ('terms.txt',b'%PDF-fake','text/plain','media_mismatch',422),
    ('broken.pdf',b'%PDF-1.4\nbroken','application/pdf','corrupted_pdf',422),
    ('broken.docx',b'PK\x03\x04broken','application/vnd.openxmlformats-officedocument.wordprocessingml.document','corrupted_docx',422),
    ('wrong.pdf',b'not a pdf','application/pdf','invalid_pdf',422),
    ('image-only.pdf',pdf_bytes(text=None,image_only=True),'application/pdf','ocr_required',422),
    ('encrypted.pdf',pdf_bytes(encrypted=True),'application/pdf','encrypted_pdf',422),
], ids=['empty','extension','oversize','declared-mime','disguised-binary','corrupt-pdf','corrupt-docx','not-pdf','ocr','encrypted'])
async def test_invalid_upload_controlled(client,name,raw,mime,code,status):
    c,app,root=client
    result=await c.post('/api/documents',files={'file':(name,raw,mime)})
    assert result.status_code==status,result.text
    assert result.json()['detail']['code']==code
    assert str(root) not in result.text
    assert not (root/'.weave-uploads').exists() or not list((root/'.weave-uploads').iterdir())


@pytest.mark.parametrize('name',['../terms.txt','/etc/passwd.txt','folder/terms.txt',r'..\terms.txt','C:terms.txt','bad\n.txt','.hidden.txt'])
def test_filename_traversal_rejected(store,scope,name):
    with pytest.raises(UploadError,match='plain filename'): store.save(scope,name,'text/plain',b'text')


def test_escape_symlink_directory_and_payload(store,scope,tmp_path):
    outside=tmp_path.parent/(tmp_path.name+'-outside'); outside.mkdir()
    private=tmp_path/'.weave-uploads'; private.symlink_to(outside,target_is_directory=True)
    with pytest.raises(UploadError): store.save(scope,'terms.txt','text/plain',b'text')
    assert not list(outside.iterdir())
    private.unlink()
    meta=store.save(scope,'terms.txt','text/plain',b'text')
    secret=outside/'secret'; secret.write_text('synthetic-secret-not-to-read')
    payload=private/(meta['id']+'.bin'); payload.unlink(); payload.symlink_to(secret)
    with pytest.raises(UploadError): store.resolve(scope,[meta['id']])
    with pytest.raises(ExtractionFailure):
        LocalFileExtractor(tmp_path).extract(ProvidedFile(id='test',filename='terms.txt',storage_path=f'.weave-uploads/{meta["id"]}.bin'))


def test_intermediate_symlink_rejected(tmp_path):
    (tmp_path/'real').mkdir(); (tmp_path/'real'/'terms.txt').write_text('text')
    (tmp_path/'link').symlink_to(tmp_path/'real',target_is_directory=True)
    with pytest.raises(ExtractionFailure): LocalFileExtractor(tmp_path).extract(ProvidedFile(id='x',filename='terms.txt',storage_path='link/terms.txt'))


def test_expiry_orphans_quota_and_no_overwrite(store,scope,tmp_path,monkeypatch):
    meta=store.save(scope,'same.txt','text/plain',b'first')
    other=store.save(scope,'same.txt','text/plain',b'second')
    assert meta['id'] != other['id']
    root=tmp_path/'.weave-uploads'
    assert (root/(meta['id']+'.bin')).read_bytes()==b'first'
    orphan=root/('b'*32+'.bin'); orphan.write_bytes(b'interrupted')
    store.cleanup(); assert not orphan.exists()
    monkeypatch.setattr('app.services.document_storage.MAX_STORED_FILES',2)
    with pytest.raises(UploadError,match='capacity'): store.save(scope,'more.txt','text/plain',b'third')
    monkeypatch.setattr('app.services.document_storage.time.time',lambda: meta['expires_at']+1)
    store.cleanup(); assert store.list(scope)==[]
    assert not list(root.iterdir())


def test_missing_file_scope_and_metadata_symlink(store,scope,tmp_path):
    meta=store.save(scope,'terms.txt','text/plain',b'text')
    with pytest.raises(UploadError): store.resolve('b'*64,[meta['id']])
    (tmp_path/'.weave-uploads'/(meta['id']+'.bin')).unlink()
    with pytest.raises(UploadError): store.resolve(scope,[meta['id']])
    sidecar=tmp_path/'.weave-uploads'/(meta['id']+'.json')
    sidecar.unlink(); sidecar.symlink_to(tmp_path/'missing')
    with pytest.raises(UploadError): store.list(scope)


def test_collision_never_overwrites_and_failed_write_cleans_up(store,scope,tmp_path,monkeypatch):
    first=store.save(scope,'terms.txt','text/plain',b'first version')
    monkeypatch.setattr('app.services.document_storage.secrets.token_hex',lambda _:first['id'])
    with pytest.raises(UploadError): store.save(scope,'terms.txt','text/plain',b'second version')
    assert (tmp_path/'.weave-uploads'/(first['id']+'.bin')).read_bytes()==b'first version'
    monkeypatch.setattr('app.services.document_storage.secrets.token_hex',lambda _:'c'*32)
    original=os.fsync
    monkeypatch.setattr(os,'fsync',lambda _:(_ for _ in ()).throw(OSError('synthetic write failure')))
    with pytest.raises(UploadError): store.save(scope,'failed.txt','text/plain',b'never committed')
    assert not (tmp_path/'.weave-uploads'/('c'*32+'.bin')).exists()
    monkeypatch.setattr(os,'fsync',original)


@pytest.mark.anyio
async def test_invalid_multipart_has_controlled_error(client):
    c,app,root=client
    response=await c.post('/api/documents',content=b'not a multipart boundary',headers={'Content-Type':'multipart/form-data; boundary=expected'})
    assert response.status_code==422
    assert str(root) not in response.text


@pytest.mark.anyio
async def test_request_limits_origin_and_wrong_multipart(client):
    c,app,root=client
    assert (await c.post('/api/documents',content=b'x'*(20_000_000+65_536+1))).status_code==413
    async def chunks():
        for _ in range(21): yield b'x'*(1024*1024)
    assert (await c.post('/api/documents',content=chunks())).status_code==413
    assert (await c.post('/api/documents',files={'file':('x.txt',b'x')},headers={'Origin':'https://untrusted.example'})).status_code==403
    assert (await c.post('/api/documents',files=[('file',('x.txt',b'x')),('file',('y.txt',b'y'))])).status_code==422


class DocumentProvider:
    def __init__(self,fail=False,bad_provenance=False): self.calls=[]; self.fail=fail; self.bad_provenance=bad_provenance
    def complete_json(self,*,system_prompt,user_prompt):
        self.calls.append(user_prompt)
        if self.fail: raise RuntimeError('sk-synthetic-secret /private/server/path')
        source=json.loads(user_prompt.split('\n',1)[1])['sources'][0]
        identifier='invented' if self.bad_provenance else source['source_id']
        payload=dict(summary='Payment is due in 30 days.',
            relevant_facts=[dict(statement='Payment is due in 30 days.',basis='source',source_ids=[identifier])],
            evidence=[dict(source_id=identifier,source_name=source['source_name'],source_type=source['source_type'],locator=(source.get('coverage',{}).get('selected_locations') or [{'location':'payment clause'}])[0]['location'],fact='Payment in 30 days.',basis='source')],
            missing_information=[],uncertainties=[],warnings=[])
        return LLMResponse(json.dumps(payload),'synthetic',LLMUsage(),request_id='synthetic',finish_reason='stop')


class DraftProvider:
    def __init__(self,source_id): self.calls=[]; self.source_id=source_id
    def complete_json(self,*,system_prompt,user_prompt):
        self.calls.append(user_prompt)
        assert '30 days' in user_prompt and self.source_id in user_prompt
        payload=dict(title='Synthetic contract note',draft_type='memo',audience='Reviewer',draft='Payment is due within 30 days.',key_points=['30 days'],
            evidence_used=[dict(origin='document',source_id=self.source_id,claim='Payment is due within 30 days.')],assumptions=[],unresolved_items=[],warnings=[],human_review_required=True,external_action_taken=False)
        return LLMResponse(json.dumps(payload),'synthetic',LLMUsage(),finish_reason='stop')


class Classifier:
    def predict(self,text):
        return ClassificationResult(trigger='internal',recurrence='one_time',information_dependency='internal_only',beneficiary='internal',execution_complexity='sequential')


class Search:
    def search(self,query,limit):
        return [SearchResult(title='Synthetic rule',url='https://example.gov/rule',snippet='Synthetic retention rule',rank=1,provider='synthetic',query=query)]


class Fetch:
    def fetch(self,url):
        return FetchedSource(url=url,title='Synthetic rule',content_type='text/html',text='Synthetic retention period is five years.',status_code=200,body_bytes=45,truncated=False)


class ResearchProvider:
    def __init__(self): self.calls=[]
    def complete_json(self,*,system_prompt,user_prompt):
        self.calls.append(user_prompt)
        assert '30 days' in user_prompt
        payload=(dict(research_needed=True,questions_to_answer=['What is the synthetic retention rule?'],search_queries=['synthetic retention rule'],reason='Synthetic test retrieval')
            if len(self.calls)==1 else dict(summary='Synthetic research with supplied contract context.',findings=[],evidence=[],unresolved_questions=[],conflicting_information=[],warnings=[]))
        return LLMResponse(json.dumps(payload),'synthetic',LLMUsage(),finish_reason='stop')


@pytest.mark.anyio
@pytest.mark.parametrize('include_research',[False,True])
async def test_uploaded_document_real_agents_and_downstream_provenance(client,include_research):
    c,app,root=client
    meta=(await c.post('/api/documents',files={'file':('terms.pdf',pdf_bytes(),'application/pdf')})).json()
    doc=DocumentProvider(); draft=DraftProvider(meta['id']); research=ResearchProvider()
    agents={AgentName.DOCUMENT:DocumentAgent(root,doc,max_reasoning_attempts=1),AgentName.DRAFTING:DraftingAgent(draft,max_model_attempts=1)}
    selected=['document','drafting']
    if include_research:
        agents[AgentName.RESEARCH]=ResearchAgent(research,Search(),Fetch())
        selected=['document','research','drafting']
    service=WeaveExecutionService(classifier=Classifier(),agents=agents,router=lambda *_:RouteDecision(agents=selected,reasoning='Explicit synthetic integration route',router_version='router-v0.4'))
    app.dependency_overrides[get_execution_service]=lambda:service
    result=await c.post('/api/tasks/execute',json={'task_id':'upload-integration','task_text':'Review the attached contract and draft a memo.','upload_ids':[meta['id']]})
    assert result.status_code==200,result.text
    data=result.json()
    assert data['orchestration_status']=='success',data
    assert [r['agent'] for r in data['agent_results']]==selected
    output=DocumentOutput.model_validate_json(data['agent_results'][0]['output'])
    assert output.sources[0].id==meta['id'] and output.reasoning.evidence[0].source_id==meta['id']
    assert draft.calls and (not include_research or len(research.calls)==2)
    assert str(root) not in result.text and 'storage_path' not in result.text


@pytest.mark.anyio
async def test_http_association_denies_paths_missing_ids_cross_scope(client):
    c,app,root=client
    app.dependency_overrides[get_execution_service]=lambda:WeaveExecutionService(classifier=None,agents={})
    base={'task_id':'safe','task_text':'Read attached text'}
    path=await c.post('/api/tasks/execute',json={**base,'provided_files':[dict(id='x',filename='secret.txt',storage_path='/etc/secret')]})
    assert path.status_code==422 and '/etc/secret' not in path.text
    missing=await c.post('/api/tasks/execute',json={**base,'upload_ids':['f'*32]})
    assert missing.status_code==404
    meta=(await c.post('/api/documents',files={'file':('terms.txt',b'terms','text/plain')})).json()
    c.cookies.clear()
    denied=await c.post('/api/tasks/execute',json={**base,'upload_ids':[meta['id']]})
    assert denied.status_code==404


@pytest.mark.anyio
async def test_inline_regression_and_route_mismatch(client):
    c,app,root=client
    provider=DocumentProvider()
    service=WeaveExecutionService(classifier=Classifier(),agents={AgentName.DOCUMENT:DocumentAgent(root,provider,max_reasoning_attempts=1)},
        router=lambda *_:RouteDecision(agents=['document'],reasoning='synthetic',router_version='router-v0.4'))
    app.dependency_overrides[get_execution_service]=lambda:service
    inline=await c.post('/api/tasks/execute',json={'task_id':'inline','task_text':'Review supplied terms','provided_inputs':{'terms':'Payment is due within 30 days.'}})
    assert inline.json()['orchestration_status']=='success'
    meta=(await c.post('/api/documents',files={'file':('terms.txt',b'terms','text/plain')})).json()
    draft=DraftProvider(meta['id'])
    # A controlled provider failure is fine here: the attachment warning must still be visible.
    omitted=WeaveExecutionService(classifier=Classifier(),agents={AgentName.DRAFTING:DraftingAgent(None)},
        router=lambda *_:RouteDecision(agents=['drafting'],reasoning='synthetic omission',router_version='router-v0.4'))
    app.dependency_overrides[get_execution_service]=lambda:omitted
    result=(await c.post('/api/tasks/execute',json={'task_id':'mismatch','task_text':'Review attachment','upload_ids':[meta['id']]})).json()
    assert result['route']['agents']==['drafting']
    assert any('were not analysed' in w for w in result['warnings'])


@pytest.mark.parametrize('bad_provenance',[False,True])
def test_reasoning_provider_failure_or_invalid_provenance_is_safe(store,scope,tmp_path,bad_provenance):
    meta=store.save(scope,'terms.txt','text/plain',b'Payment within 30 days')
    provider=DocumentProvider(fail=not bad_provenance,bad_provenance=bad_provenance)
    context=ExecutionContext(task_id='synthetic',task_text='Review terms',route=RouteDecision(agents=['document'],reasoning='synthetic'),execution_mode=ExecutionMode.EXECUTABLE_NOW,provided_files=store.resolve(scope,[meta['id']]))
    result=DocumentAgent(tmp_path,provider,max_reasoning_attempts=1).execute(context)
    assert result.status=='error'
    assert 'sk-synthetic-secret' not in result.model_dump_json() and '/private/server' not in result.model_dump_json()
    assert DocumentOutput.model_validate_json(result.output).reasoning is None


def test_pdf_pages_docx_zipbomb_and_parser_timeout(monkeypatch):
    with pytest.raises(ExtractionFailure,match='300 pages'): extract_binary(pdf_bytes(text=None,pages=301),'.pdf')
    buffer=io.BytesIO()
    with zipfile.ZipFile(buffer,'w',compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr('[Content_Types].xml','<a/>'); z.writestr('word/document.xml','a'*(6*1024*1024))
    with pytest.raises(ExtractionFailure,match='limits'): extract_binary(buffer.getvalue(),'.docx')
    def timeout(*args,**kwargs): raise subprocess.TimeoutExpired('synthetic',8)
    monkeypatch.setattr(subprocess,'run',timeout)
    with pytest.raises(ExtractionFailure,match='8-second'): extract_binary(b'%PDF-synthetic','.pdf')


def test_pdf_300_page_boundary_and_301_rejection():
    accepted = extract_binary(pdf_bytes(pages=300), '.pdf')
    assert accepted['coverage']['page_count'] == 300
    assert accepted['coverage']['total_chunks'] == 300
    with pytest.raises(ExtractionFailure) as rejected:
        extract_binary(pdf_bytes(pages=301), '.pdf')
    assert rejected.value.code == 'page_limit_exceeded'
    assert '301 pages' in str(rejected.value)
    assert '300' in str(rejected.value)
    assert rejected.value.details == {'page_count': 301, 'page_limit': 300}


@pytest.mark.anyio
async def test_pdf_301_upload_returns_structured_page_limit_details(client):
    c, _app, _root = client
    response = await c.post(
        "/api/documents",
        files={"file": ("too-long.pdf", pdf_bytes(pages=301), "application/pdf")},
    )
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["code"] == "page_limit_exceeded"
    assert detail["page_count"] == 301
    assert detail["page_limit"] == 300
    assert "301 pages" in detail["message"]
