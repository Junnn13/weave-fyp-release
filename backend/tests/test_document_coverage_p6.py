"""Tests for late document sections and accurate page references using synthetic inputs."""
from io import BytesIO
import json
from pathlib import Path
import pytest
from app.agents.document_binary import extract_binary
from app.schemas.document import DocumentSource


def long_docx():
    from docx import Document
    document=Document();document.add_heading('Opening controls',1);document.add_paragraph('BEGIN_FACT: approval is pending.')
    for number in range(400):document.add_paragraph(f'Routine section {number}. '+('Neutral synthetic operational background. '*20))
    document.add_heading('Middle controls',1);document.add_paragraph('MIDDLE_FACT: dual review is required.')
    for number in range(400):document.add_paragraph('Additional neutral synthetic operational background. '*20)
    document.add_heading('Omega late controls',1);document.add_paragraph('OMEGA_FACT: retention is seven years.')
    table=document.add_table(rows=1,cols=2);table.cell(0,0).text='Control';table.cell(0,1).text='Requirement'
    for number in range(30):row=table.add_row();row.cells[0].text=f'Control {number}';row.cells[1].text=f'Approval {number}'
    stream=BytesIO();document.save(stream);return stream.getvalue()


def test_late_docx_content_and_table_rows_are_extracted():
    parsed=extract_binary(long_docx(),'.docx')
    assert 'OMEGA_FACT' in parsed['text']
    assert all(term in parsed['text'] for term in ['BEGIN_FACT','MIDDLE_FACT','Approval 29'])
    assert parsed['chunks'] and any('Omega late controls' in c['section'] for c in parsed['chunks'])
    assert any('row 31' in c['location'].lower() for c in parsed['chunks'])
    assert not parsed['truncated']


def test_pdf_page_34_is_not_lost_after_a_text_prefix_limit():
    from reportlab.pdfgen.canvas import Canvas
    output=BytesIO();canvas=Canvas(output)
    for number in range(1,36):
        for line in range(85):canvas.drawString(20,820-line*9,f'Page {number} routine '+('synthetic text '*9))
        if number==34:canvas.drawString(20,20,'PAGE34_FACT: escalation deadline is Friday.')
        canvas.showPage()
    canvas.save();parsed=extract_binary(output.getvalue(),'.pdf')
    assert 'PAGE34_FACT' in parsed['text']
    assert any(c['page']==34 and 'PAGE34_FACT' in c['text'] for c in parsed['chunks'])


def retrieval():
    path=Path(__file__).resolve().parents[1]/'app/agents/document_retrieval.py'
    assert path.exists(),'A bounded section retrieval layer is required'
    from app.agents.document_retrieval import retrieve
    return retrieve


def source(parsed,kind='docx'):
    return DocumentSource(id='source-1',kind='file',format=kind,filename='synthetic.'+kind,extracted_text=parsed['text'],truncated=parsed['truncated'],chunks=parsed['chunks'],coverage=parsed['coverage'])


def test_targeted_late_retrieval_is_bounded_and_tracks_omissions():
    retrieve=retrieval();value=source(extract_binary(long_docx(),'.docx'))
    selected=retrieve('Identify the retention requirement in section Omega late controls',[value])
    assert 'OMEGA_FACT' in selected[0].extracted_text
    assert len(selected[0].extracted_text)<45000
    assert selected[0].coverage['selected_ids'] and selected[0].coverage['omitted_ids']
    assert selected[0].coverage['request_status']=='located'


def test_docx_page_request_does_not_invent_pagination():
    retrieve=retrieval();value=source(extract_binary(long_docx(),'.docx'))
    selected=retrieve('Tell me what is on page 34 of this DOCX and identify issues',[value])
    assert selected[0].coverage['request_status']=='unsupported_pagination'
    assert selected[0].coverage['selected_ids']==[]
    assert 'PDF' in selected[0].coverage['limitations'][0]


def test_full_document_retrieval_reports_actual_coverage_not_full_claim():
    retrieve=retrieval();value=source(extract_binary(long_docx(),'.docx'))
    selected=retrieve('Review the entire document for missing approvals',[value])
    assert selected[0].coverage['scope']=='document_wide'
    assert selected[0].coverage['omitted_ids']
    assert not selected[0].coverage['fully_examined']


def test_targeted_pdf_page_scope_does_not_require_unrelated_pages():
    retrieve=retrieval()
    chunks=[dict(id=f's{i:04}',section=f'Page {i}',location=f'Page {i}',page=i,text=f'Page {i} text') for i in range(1,36)]
    value=DocumentSource(id='p',kind='file',format='pdf',filename='synthetic.pdf',extracted_text='x',chunks=chunks,coverage={'page_count':35,'extraction_complete':True})
    selected=retrieve('Extract what is on page 34',[value])[0]
    assert selected.coverage.get('requested_scope_complete') is True
    assert selected.coverage['selected_ids']==['s0034']


def test_full_document_uses_bounded_analysis_passes_and_docx_page_uses_no_provider(tmp_path):
    from test_document_reasoning import FakeProvider,response,reasoning_payload,context,provided
    from app.agents.document import DocumentAgent
    file=tmp_path/'synthetic.docx';file.write_bytes(long_docx())
    provider=FakeProvider(*[response(reasoning_payload()) for _ in range(3)])
    outcome=DocumentAgent(tmp_path,provider,max_reasoning_attempts=1).execute(context(task='Review the entire document',files=[provided(file,'x')]))
    assert outcome.status.value=='success' and len(provider.calls)==3
    assert all(len(prompt)<=60000 for _,prompt in provider.calls)
    assert 'OMEGA_FACT' in ''.join(prompt for _,prompt in provider.calls)
    provider=FakeProvider()
    outcome=DocumentAgent(tmp_path,provider).execute(context(task='Tell me what is on page 34 of this DOCX',files=[provided(file,'x')]))
    assert not provider.calls and 'PDF' in outcome.output


def test_evidence_cannot_claim_an_unretrieved_pdf_page():
    from app.agents.document_reasoning import _validate_provenance,DocumentProvenanceError
    from app.schemas.document import DocumentReasoning
    value=DocumentSource(id='p',kind='file',format='pdf',filename='synthetic.pdf',extracted_text='Page 34 fact',chunks=[{'id':'s0034','location':'Page 34','section':'Page 34','page':34,'text':'Page 34 fact'}])
    reasoning=DocumentReasoning(summary='A fact',relevant_facts=[],evidence=[{'source_id':'p','source_name':'synthetic.pdf','source_type':'file','locator':'Page 1','fact':'A fact','basis':'source'}],missing_information=[],uncertainties=[],warnings=[])
    with pytest.raises(DocumentProvenanceError):_validate_provenance(reasoning,[value])


def test_word_extraction_omissions_remain_visible_with_selected_sections():
    retrieve=retrieval();value=source(extract_binary(long_docx(),'.docx'))
    selected=retrieve('Extract retention from section Omega late controls',[value])[0]
    assert any('headers' in item.lower() and 'images' in item.lower() for item in selected.coverage['limitations'])


def test_prompt_distinguishes_source_citations_from_section_locations():
    from app.agents.document_reasoning import prepare_reasoning_context
    from app.schemas.document import DocumentOutput
    value=source(extract_binary(long_docx(),'.docx'));selected=retrieval()('Extract retention from section Omega late controls',[value])
    prompt=prepare_reasoning_context('Extract retention',DocumentOutput(documents_processed=1,sources=selected)).user_prompt
    data=json.loads(prompt.split('\n',1)[1])
    assert data.get('allowed_source_ids')==['source-1']
    assert 'section identifiers are not source IDs' in prompt
    assert '[s' not in data['sources'][0]['content']


def test_complete_requested_pdf_page_is_distinct_from_omitting_unrequested_pages():
    from app.agents.document_reasoning import prepare_reasoning_context
    from app.schemas.document import DocumentOutput
    chunks=[{'id':f's{i:04}','location':f'Page {i}','section':f'Page {i}','page':i,'text':f'Page {i} fact'} for i in range(1,36)]
    value=DocumentSource(id='p',kind='file',format='pdf',filename='synthetic.pdf',extracted_text='x',chunks=chunks,coverage={'page_count':35})
    selected=retrieval()('Extract page 34',[value]);prepared=prepare_reasoning_context('Extract page 34',DocumentOutput(documents_processed=1,sources=selected))
    assert not prepared.truncated


def test_many_large_sources_have_a_task_level_index_budget(tmp_path):
    from app.agents.document import DocumentAgent
    from test_document_reasoning import context,provided
    file=tmp_path/'synthetic.docx';file.write_bytes(long_docx())
    result=DocumentAgent(tmp_path).execute(context(files=[provided(file,f'x{i}') for i in range(8)]))
    value=json.loads(result.output)
    assert any(error['code']=='task_index_limit' for error in value['extraction_errors'])
    assert sum(len(source['extracted_text']) for source in value['sources'])<=6_100_000


def test_safe_index_limit_reports_unindexed_content_explicitly():
    from docx import Document
    document=Document()
    for number in range(900):document.add_paragraph(f'Synthetic block {number}: '+('bounded content '*200))
    buffer=BytesIO();document.save(buffer);parsed=extract_binary(buffer.getvalue(),'.docx')
    assert parsed['truncated'] and not parsed['coverage']['extraction_complete']
    assert len(parsed['chunks'])<=1024 and parsed['coverage']['indexed_characters']<=2_000_000
    assert any('limit' in warning for warning in parsed['warnings'])


def test_pdf_with_text_and_an_image_cannot_claim_complete_page_coverage():
    from PIL import Image
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.lib.utils import ImageReader
    image=Image.new('RGB',(10,10),'white');stream=BytesIO();canvas=Canvas(stream);canvas.drawString(20,800,'Synthetic page header; body is an image');canvas.drawImage(ImageReader(image),20,100,width=200,height=200);canvas.save()
    parsed=extract_binary(stream.getvalue(),'.pdf')
    assert parsed['coverage'].get('unsupported_content') is True
    selected=retrieval()('Review the entire document',[source(parsed,'pdf')])[0]
    assert not selected.coverage['fully_examined']
    assert any('image' in value.lower() for value in parsed['warnings'])


def test_word_evidence_cannot_invent_physical_pages_or_unselected_paragraphs():
    from app.agents.document_reasoning import _validate_provenance,DocumentProvenanceError
    from app.schemas.document import DocumentReasoning
    value=DocumentSource(id='w',kind='file',format='docx',filename='synthetic.docx',extracted_text='A retained fact',chunks=[{'id':'s1','location':'Paragraph 2','section':'Terms','page':None,'text':'A retained fact'}])
    for locator in ['Page 34','Paragraph 999']:
        reasoning=DocumentReasoning(summary='A fact',relevant_facts=[],evidence=[{'source_id':'w','source_name':'synthetic.docx','source_type':'file','locator':locator,'fact':'A fact','basis':'source'}],missing_information=[],uncertainties=[],warnings=[])
        with pytest.raises(DocumentProvenanceError):_validate_provenance(reasoning,[value])
