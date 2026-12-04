"""Real render/parser regressions for downstream artifacts; no provider calls."""
import importlib.util
import io
import json
from pathlib import Path
import zipfile
import pytest

ROOT=Path(__file__).resolve().parents[1]


def implementation():
    assert (ROOT/'app/artifacts/service.py').is_file(), 'A downstream artifact generation service must exist'
    from app.artifacts.service import ArtifactService, ArtifactError, infer_format, normalise
    return ArtifactService,ArtifactError,infer_format,normalise


def record():
    doc={'reasoning':{'summary':'Synthetic payment assessment.\n\n## Findings\nPayment remains unverified.\n\n| Item | Amount | Date |\n| --- | --- | --- |\n| Fee | 120.5 | 2026-11-11 |\n| =HYPERLINK("https://evil.invalid") | 20 | 2026-11-12 |','relevant_facts':[{'statement':'Payment is due in 30 days','source_ids':['doc-1'],'basis':'source'}],'evidence':[{'source_id':'doc-1','source_name':'synthetic.docx','locator':'Paragraph 1','fact':'Payment within 30 days','basis':'source'}],'missing_information':['Approval date unknown'],'uncertainties':['Full source completeness not established'],'warnings':[]},'sources':[{'id':'doc-1','format':'docx','filename':'synthetic.docx','truncated':True}],'warnings':[],'extraction_errors':[]}
    return {'id':'a'*32,'task_text':'Review the supplied synthetic payment record.','review_status':'unreviewed','result':{'task_id':'a'*32,'task_reference':'sha256:'+'b'*64,'orchestration_status':'success','errors':[],'warnings':['Synthetic output; verify before use'],'router_version':'router-v0.4','agent_results':[{'agent':'document','status':'success','output':json.dumps(doc),'warnings':[]}],'final_output':json.dumps(doc)}}


def email_record():
    value=record()
    draft={'title':'Synthetic payment email','draft_type':'email','audience':'Reviewer','draft':'Subject: Synthetic payment review\n\nDear Reviewer,\n\nPayment is due in 30 days. Please confirm the approval date.\n\nKind regards,\n[Your name]','key_points':['Payment is due in 30 days'],'evidence_used':[{'origin':'document','source_id':'doc-1','claim':'Payment within 30 days'}],'assumptions':[],'unresolved_items':['Approval date unknown'],'warnings':['Verify the payment date before sending.'],'human_review_required':True,'external_action_taken':False}
    document=json.loads(value['result']['agent_results'][0]['output'])
    value['result']['agent_results']=[
        {'agent':'document','status':'success','output':json.dumps(document),'warnings':[]},
        {'agent':'drafting','status':'success','output':json.dumps(draft),'warnings':[]},
    ]
    value['result']['final_output']=json.dumps(draft)
    value['result']['warnings']=['Verify the payment date before sending.']
    return value


def text_from(kind,raw):
    if kind=='docx':
        from docx import Document
        document=Document(io.BytesIO(raw));return '\n'.join([p.text for p in document.paragraphs]+[c.text for t in document.tables for row in t.rows for c in row.cells])
    if kind=='xlsx':
        from openpyxl import load_workbook
        book=load_workbook(io.BytesIO(raw),data_only=False)
        return '\n'.join(str(cell.value) for sheet in book for row in sheet for cell in row if cell.value is not None)
    if kind=='pptx':
        from pptx import Presentation
        deck=Presentation(io.BytesIO(raw));return '\n'.join(shape.text for slide in deck.slides for shape in slide.shapes if shape.has_text_frame)+'\n'+'\n'.join(slide.notes_slide.notes_text_frame.text for slide in deck.slides)
    if kind=='pdf':
        from pypdf import PdfReader
        return '\n'.join(page.extract_text() for page in PdfReader(io.BytesIO(raw)).pages)
    from email.parser import BytesParser
    from email import policy
    message=BytesParser(policy=policy.default).parsebytes(raw);assert message['X-Unsent']=='1' and message['To'] is None
    return message.get_content()


@pytest.mark.parametrize('kind',['docx','xlsx','pptx','pdf'])
def test_genuine_formats_preserve_evidence_and_uncertainty(tmp_path,kind):
    Service,_,_,_=implementation();service=Service(tmp_path/'artifacts.sqlite3')
    artifact=service.generate('c'*64,record(),kind)
    raw=service.download('c'*64,'a'*32,artifact['id'])[1]
    assert artifact['size_bytes']==len(raw) and artifact['sha256']
    text=text_from(kind,raw)
    for required in ['30 days','doc-1','Approval date unknown','200,000','page numbers','human review']:
        assert required.lower() in text.lower(),(kind,required)
    if kind!='email':assert raw.startswith(b'%PDF-') if kind=='pdf' else zipfile.is_zipfile(io.BytesIO(raw))
    assert service.generate('c'*64,record(),kind)['id']==artifact['id']


def test_workbook_types_and_formula_injection(tmp_path):
    Service,_,_,_=implementation();service=Service(tmp_path/'artifacts.sqlite3');artifact=service.generate('c'*64,record(),'xlsx')
    from openpyxl import load_workbook
    book=load_workbook(io.BytesIO(service.download('c'*64,'a'*32,artifact['id'])[1]),data_only=False)
    malicious=[cell for sheet in book for row in sheet for cell in row if isinstance(cell.value,str) and 'HYPERLINK' in cell.value]
    assert malicious and all(cell.data_type=='s' and cell.hyperlink is None for cell in malicious)
    assert any(isinstance(cell.value,float) for sheet in book for row in sheet for cell in row)
    formulas=[cell.value for sheet in book for row in sheet for cell in row if cell.data_type=='f']
    assert formulas and all(formula.startswith('=COUNTA(') for formula in formulas)
    with zipfile.ZipFile(io.BytesIO(service.download('c'*64,'a'*32,artifact['id'])[1])) as archive:
        assert not any('externalLink' in name or 'vbaProject' in name for name in archive.namelist())


def test_owner_expiry_invalid_filename_and_unsupported(tmp_path):
    Service,Error,_,_=implementation();service=Service(tmp_path/'artifacts.sqlite3');artifact=service.generate('c'*64,record(),'pdf')
    with pytest.raises(Error):service.download('d'*64,'a'*32,artifact['id'])
    for filename in ['../secret.pdf','C:\\secret.pdf','unsafe\r\nheader.pdf','wrong.exe']:
        with pytest.raises(Error):service.generate('c'*64,record(),'pdf',filename=filename)
    with pytest.raises(Error):service.generate('c'*64,record(),'exe')
    with service.connect() as db:db.execute('UPDATE artifacts SET expires_at=0')
    with pytest.raises(Error):service.download('c'*64,'a'*32,artifact['id'])


def test_auto_is_presentation_only_and_does_not_infer_from_input_filename():
    _,Error,infer,_=implementation()
    assert infer('Review the attached policy.pdf','auto')=='docx'
    for request,kind in [('Export as Excel','xlsx'),('Create a PowerPoint presentation','pptx'),('Export as PDF','pdf'),('Draft an email to reviewer@example.test','email')]:assert infer(request,'auto')==kind
    with pytest.raises(Error):infer('Export as an executable .exe','auto')


def test_email_export_is_send_ready_and_keeps_verification_notes_separate(tmp_path):
    Service,Error,_,_=implementation();service=Service(tmp_path/'artifacts.sqlite3')
    item=service.generate('c'*64,email_record(),'email',email_to='reviewer@example.test')
    from email import policy
    from email.parser import BytesParser
    message=BytesParser(policy=policy.default).parsebytes(service.download('c'*64,'a'*32,item['id'])[1])
    body=message.get_content()
    assert message['X-Unsent']=='1' and message['To']=='reviewer@example.test'
    assert 'Payment is due in 30 days' in body and 'Approval date unknown' not in body
    assert 'Review notes' not in body and 'References and provenance' not in body
    preview=service.list('c'*64,'a'*32)['artifacts'][0]['email_draft']
    assert preview['sent'] is False and 'Approval date unknown' in preview['verification_notes']


def test_email_export_requires_a_validated_draft(tmp_path):
    Service,Error,_,_=implementation();service=Service(tmp_path/'artifacts.sqlite3')
    with pytest.raises(Error,match='no compatible completed output'):
        service.generate('c'*64,record(),'email')


def test_malformed_failed_and_excessive_content_are_rejected(tmp_path):
    Service,Error,_,_=implementation();service=Service(tmp_path/'artifacts.sqlite3')
    failed=record();failed['result']['orchestration_status']='error';failed['result']['agent_results']=[]
    with pytest.raises(Error):service.generate('c'*64,failed,'pdf')
    malformed=record();malformed['result']['agent_results'][0]['output']='{"reasoning": []}'
    with pytest.raises(Error):service.generate('c'*64,malformed,'docx')
    long=record();long['result']['agent_results'][0]['output']='x'*120_001
    with pytest.raises(Error):service.generate('c'*64,long,'docx')


def test_interrupted_render_creates_no_downloadable_claim(tmp_path,monkeypatch):
    Service,Error,_,_=implementation();service=Service(tmp_path/'artifacts.sqlite3')
    monkeypatch.setattr(service,'render',lambda *args:(_ for _ in ()).throw(Error('render_interrupted')))
    with pytest.raises(Error):service.generate('c'*64,record(),'docx')
    assert service.list('c'*64,'a'*32)['artifacts']==[]


def test_research_provenance_and_literal_workbook_cell_limits(tmp_path):
    Service,Error,_,normalise=implementation();value=record()
    research={'summary':'Guidance is provisional','findings':[{'statement':'An internal fact was compared with public guidance','supporting_source_ids':['document:doc-1','web-1'],'confidence':'low'}],'internal_sources':[{'reference_id':'document:doc-1','origin':'document','source_id':'doc-1','facts':['Synthetic company record']}],'finding_provenance':[{'finding_index':0,'kind':'combined_inference','internal_reference_ids':['document:doc-1'],'external_source_ids':['web-1']}],'metadata':{'reasoning_context_truncated':True},'warnings':[]}
    value['result']['agent_results'].append({'agent':'research','status':'success','output':json.dumps(research),'warnings':[]})
    model=normalise(value);flat=json.dumps(model)
    for term in ['combined_inference','Synthetic company record','reasoning context was truncated']:assert term in flat
    service=Service(tmp_path/'artifacts.sqlite3')
    value['result']['agent_results']=[{'agent':'document','status':'success','output':'x'*40000,'warnings':[]}]
    with pytest.raises(Error):service.generate('c'*64,value,'xlsx')


def test_structured_email_preview_is_decoded_and_unsent(tmp_path):
    Service,_,_,_=implementation();service=Service(tmp_path/'artifacts.sqlite3');value=record()
    value['result']['agent_results']=[{'agent':'drafting','status':'success','output':json.dumps({'title':'Décision – synthetic','draft':'Subject: Décision – review\n\nDear reviewer,\n\nCheck the café record.\n\nKind regards,\nResearcher','evidence_used':[],'assumptions':['Approval unknown'],'unresolved_items':[],'warnings':[]}), 'warnings':[]}]
    service.generate('c'*64,value,'email')
    preview=service.list('c'*64,'a'*32)['artifacts'][0]['email_draft']
    assert preview['subject']=='Décision – review' and 'café record' in preview['body'] and preview['to'] is None and preview['sent'] is False


def test_parent_rejects_oversized_bytes_and_worker_timeout(tmp_path,monkeypatch):
    Service,Error,_,_=implementation();service=Service(tmp_path/'artifacts.sqlite3')
    monkeypatch.setattr(service,'render',lambda *args:b'x'*5_000_001)
    with pytest.raises(Error):service.generate('c'*64,record(),'pdf')
    assert not service.list('c'*64,'a'*32)['artifacts']
    monkeypatch.undo()
    import subprocess
    monkeypatch.setattr(subprocess,'run',lambda *args,**kwargs:(_ for _ in ()).throw(subprocess.TimeoutExpired('worker',15)))
    with pytest.raises(Error,match='too long'):service.generate('c'*64,record(),'pdf')


def test_long_pdf_paginates_and_office_links_are_not_active(tmp_path):
    Service,_,_,_=implementation();service=Service(tmp_path/'artifacts.sqlite3');value=record()
    value['result']['agent_results']=[{'agent':'document','status':'success','output':('Synthetic evidence paragraph. '+('https://example.invalid <script> & uncertainty '))*150,'warnings':[]}]
    item=service.generate('c'*64,value,'pdf')
    from pypdf import PdfReader
    reader=PdfReader(io.BytesIO(service.download('c'*64,'a'*32,item['id'])[1]))
    assert len(reader.pages)>1 and not any(page.get('/Annots') for page in reader.pages)


def test_unsupported_original_conversion_and_auto_formats_are_explicit():
    _,Error,infer,_=implementation()
    for request in ['Export as CSV','Create a PNG image','Convert the uploaded PDF to Word','Convert the original file into PowerPoint']:
        with pytest.raises(Error):infer(request)
    assert infer('Export this saved analysis as PDF')=='pdf'


def test_parallel_retries_publish_one_verified_file(tmp_path,monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    import threading
    Service,_,_,_=implementation();service=Service(tmp_path/'artifacts.sqlite3');raw=service.render(implementation()[3](record()),'docx',None)
    barrier=threading.Barrier(2)
    def rendered(*args):barrier.wait(timeout=5);return raw
    monkeypatch.setattr(service,'render',rendered)
    with ThreadPoolExecutor(max_workers=2) as pool:items=list(pool.map(lambda _:service.generate('c'*64,record(),'docx'),range(2)))
    assert items[0]['id']==items[1]['id']
    assert len(service.list('c'*64,'a'*32)['artifacts'])==1


def test_broken_structured_output_is_not_exported_as_json_text(tmp_path):
    Service,Error,_,_=implementation();service=Service(tmp_path/'artifacts.sqlite3')
    for raw in ['{broken output','null',json.dumps({'reasoning':{'summary':''}})]:
        value=record();value['result']['agent_results'][0]['output']=raw
        with pytest.raises(Error):service.generate('c'*64,value,'docx')


def test_recipient_header_injection_is_rejected(tmp_path):
    Service,Error,_,_=implementation();service=Service(tmp_path/'artifacts.sqlite3')
    with pytest.raises(Error):service.generate('c'*64,record(),'email',email_to='a@example.test\r\nBcc: victim@example.test')
    item=service.generate('c'*64,email_record(),'email',email_to='reviewer@example.test')
    from email import policy
    from email.parser import BytesParser
    message=BytesParser(policy=policy.default).parsebytes(service.download('c'*64,'a'*32,item['id'])[1])
    assert message['To']=='reviewer@example.test' and message['Bcc'] is None and message['From'] is None


def test_restart_turns_unfinished_render_intent_into_recoverable_failure(tmp_path):
    Service,_,_,_=implementation();path=tmp_path/'artifacts.sqlite3';service=Service(path)
    with service.connect() as db:db.execute('INSERT INTO artifact_deliveries VALUES(?,?,?,?)',('a'*32,service.owner('c'*64),'pdf','rendering'))
    assert service.list('c'*64,'a'*32)['delivery']['error']=='rendering'
    restarted=Service(path)
    assert restarted.list('c'*64,'a'*32)['delivery']['error']=='render_interrupted'
    assert not restarted.list('c'*64,'a'*32)['artifacts']
