import copy,json
from pathlib import Path

def module():
    assert (Path(__file__).resolve().parents[1]/'app/services/fulfilment.py').exists(),'Execution status needs a separate fulfilment layer'
    from app.services.fulfilment import assess
    return assess

def result(status='success'):
    return {'orchestration_status':status,'errors':[],'warnings':[],'agent_results':[{'agent':'document','status':'success','output':json.dumps({'sources':[{'id':'x','coverage':{'request_status':'unsupported_pagination','selected_ids':[],'omitted_ids':['s1']},'format':'docx'}],'reasoning':{'summary':'Word pagination cannot be verified','relevant_facts':[],'evidence':[],'missing_information':['Upload PDF'],'uncertainties':[]}})}]}

def test_successful_execution_cannot_claim_docx_page_fulfilment():
    value=module()('Tell me what is on page 34 of this DOCX',result())
    assert value['status']=='unable_to_answer' and any('PDF' in s for s in value['next_steps'])

def test_partial_extraction_and_missing_evidence_are_honest():
    assess=module();r=result();doc=json.loads(r['agent_results'][0]['output']);doc['sources'][0]['coverage']['request_status']='located';doc['sources'][0]['coverage']['selected_ids']=['s2'];doc['reasoning']['relevant_facts']=[{'statement':'A retained fact'}];doc['reasoning']['evidence']=[{'source_id':'x'}];r['agent_results'][0]['output']=json.dumps(doc)
    assert assess('Review the entire document',r)['status']=='partial'
    doc['sources'][0]['coverage']['omitted_ids']=[];doc['sources'][0]['coverage']['supported_content_examined']=True;doc['reasoning']['missing_information']=[];r['agent_results'][0]['output']=json.dumps(doc)
    assert assess('Extract the facts',r)['status']=='completed'
    assert assess('Request',result('error'))['status']=='failed'
    assert assess('Request',{'orchestration_status':'success','agent_results':[]})['status']!='completed'

def test_missing_artifact_and_old_records_do_not_claim_verified_completion():
    assess=module()
    assert assess('Write a report',{'orchestration_status':'success','agent_results':[]},artifact_error='render_timeout')['status']!='completed'
    assert assess('Historical request',None)['status']=='unverified'


def test_an_explicit_missing_source_cannot_be_completed():
    value=result();document=json.loads(value['agent_results'][0]['output']);document['sources']=[{'filename':'present.pdf','id':'x','coverage':{'request_status':'located','requested_scope_complete':True}}];document['reasoning'].update(relevant_facts=[{'statement':'A fact'}],evidence=[{'source_id':'x'}],missing_information=[]);value['agent_results'][0]['output']=json.dumps(document)
    assert module()('Review missing.pdf',value)['status']=='unable_to_answer'


def test_recovered_export_does_not_keep_a_stale_file_failure_in_its_bytes(tmp_path):
    from app.artifacts.service import ArtifactService
    from test_artifacts_p5 import record,text_from
    value=record();value['fulfilment']={'status':'partial','issues':['The requested deliverable was not produced.'],'next_steps':['Retry']}
    service=ArtifactService(tmp_path/'artifacts.sqlite3');item=service.generate('c'*64,value,'docx');raw=service.download('c'*64,value['id'],item['id'])[1]
    assert 'The requested deliverable was not produced.' not in text_from('docx',raw)
    assert 'Approval date unknown' in text_from('docx',raw)


def test_available_text_does_not_prove_a_mixed_pdf_page_was_fully_examined():
    value=result();document=json.loads(value['agent_results'][0]['output']);document['sources']=[{'id':'x','format':'pdf','coverage':{'request_status':'located','scope':'page','selected_ids':['s1'],'omitted_ids':[],'requested_scope_complete':False,'pages_with_unsupported_content':[1]}}];document['reasoning'].update(relevant_facts=[{'statement':'Page header is visible'}],evidence=[{'source_id':'x'}],missing_information=[],uncertainties=[]);value['agent_results'][0]['output']=json.dumps(document)
    assert module()('Describe page 1',value)['status']=='partial'
