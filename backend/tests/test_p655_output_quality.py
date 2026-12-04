"""P6.5.5 reader-first exports, warning consolidation and request checks."""
import io
import json
import re

from app.artifacts.content import email_content, normalise
from app.artifacts.rendering import render_docx, render_pdf
from app.services.query_fulfilment import assess_query_fulfilment


def _document(summary, facts=None, evidence=None, sources=None):
    return {
        'documents_processed': len(sources or []),
        'sources': sources or [{'id': 'doc-1', 'kind': 'file', 'format': 'pdf', 'filename': 'source.pdf', 'truncated': False}],
        'warnings': [],
        'extraction_errors': [],
        'reasoning': {
            'summary': summary,
            'relevant_facts': facts or [{'statement': 'Payment is due in 30 days.', 'basis': 'source', 'source_ids': ['doc-1']}],
            'evidence': evidence or [{'source_id': 'doc-1', 'source_name': 'source.pdf', 'source_type': 'file', 'locator': 'Page 2', 'fact': 'Payment is due in 30 days.', 'basis': 'source'}],
            'missing_information': ['Approval date unknown.'],
            'uncertainties': [],
            'warnings': [],
        },
        'reasoning_metadata': {'total_tokens': 10},
    }


def _research(summary='Public guidance reviewed.', sources=None):
    return {
        'summary': summary,
        'findings': [{'statement': 'The regulator requires periodic review.', 'supporting_source_ids': ['web-1'], 'basis': 'source_fact', 'confidence': 'medium'}],
        'evidence': [{'source_id': 'web-1', 'title': 'Regulator guidance', 'url': 'https://regulator.example/guidance', 'locator': None, 'fact': 'Periodic review is required.', 'basis': 'source_fact'}],
        'sources': sources if sources is not None else [{'source_id': 'web-1', 'title': 'Regulator guidance', 'url': 'https://regulator.example/guidance', 'fetched': True, 'quality_hint': 'official_government_or_regulator'}],
        'internal_sources': [], 'finding_provenance': [], 'unresolved_questions': [], 'conflicting_information': [], 'warnings': [],
    }


def _record(document=None, research=None, drafting=None, task='Review the supplied synthetic record.'):
    agents = []
    if document is not None:
        agents.append({'agent': 'document', 'status': 'success', 'output': json.dumps(document), 'warnings': []})
    if research is not None:
        agents.append({'agent': 'research', 'status': 'success', 'output': json.dumps(research), 'warnings': []})
    if drafting is not None:
        agents.append({'agent': 'drafting', 'status': 'success', 'output': json.dumps(drafting), 'warnings': []})
    result = {'task_id': 'a' * 32, 'task_reference': 'sha256:' + 'b' * 64, 'orchestration_status': 'success', 'errors': [],
              'warnings': [], 'router_version': 'router-v0.4', 'agent_results': agents, 'final_output': agents[-1]['output'] if agents else None}
    return {'id': 'a' * 32, 'task_text': task, 'review_status': 'unreviewed', 'result': result}


def _docx_text(raw):
    from docx import Document
    document = Document(io.BytesIO(raw))
    return '\n'.join([p.text for p in document.paragraphs] + [c.text for t in document.tables for row in t.rows for c in row.cells]), document


def test_draft_is_the_primary_section_and_upstream_reports_are_not_duplicated():
    document = _document('DOCUMENT-ONLY-MARKER. Detailed document narrative that should not be repeated in full.')
    research = _research('RESEARCH-ONLY-MARKER. Detailed research narrative that should not be repeated in full.')
    draft = {'title': 'Manager briefing', 'draft_type': 'report', 'audience': 'Manager', 'draft': 'Executive summary\n\nThe answer is ready for review.', 'key_points': [], 'evidence_used': [], 'assumptions': [], 'unresolved_items': [], 'warnings': [], 'human_review_required': True, 'external_action_taken': False}
    model = normalise(_record(document, research, draft, task='Write a short report for my manager.'))
    assert model['sections'][0]['title'] == 'Draft'
    assert not any(section['title'] in {'Document analysis', 'Research findings'} for section in model['sections'])
    raw = render_docx(model)
    text, _ = _docx_text(raw)
    assert 'The answer is ready for review' in text
    assert 'DOCUMENT-ONLY-MARKER' not in text and 'RESEARCH-ONLY-MARKER' not in text


def test_wide_checklist_table_becomes_readable_five_columns_and_fits_docx():
    rows = '\n'.join(f'| {i} | Item {i} | Regulation | Reg {i}(1) | para 4.{i} | Regs p.{i} | Tick item {i} |' for i in range(1, 25))
    summary = 'Checklist summary.\n\n| # | Check item | Type | Regulations 2005 | Guidelines 2014 | Evidence / location | Recommended action |\n| --- | --- | --- | --- | --- | --- | --- |\n' + rows
    model = normalise(_record(_document(summary), task='Make a checklist for the storage area.'))
    table = next(block for section in model['sections'] for block in section['blocks'] if block['kind'] == 'table')
    assert len(table['headers']) == 5
    assert table['headers'] == ['Inspection item', 'Type', 'Source and evidence', 'Status', 'Recommended action']
    raw = render_docx(model)
    _, document = _docx_text(raw)
    assert len(document.tables) == 1 and len(document.tables[0].columns) == 5
    widths = [column.width.inches for column in document.tables[0].columns]
    assert all(width >= 0.6 for width in widths)
    from docx.oxml.ns import qn
    assert document.tables[0].rows[0]._tr.find(qn('w:trPr')).find(qn('w:tblHeader')) is not None
    assert document.tables[0]._tbl.tblPr.find(qn('w:tblLayout')) is not None


def test_warning_consolidation_groups_pages_and_preserves_material_failure():
    document = _document('Summary.\n\n| Item | Value |\n| --- | --- |\n| A | B |')
    warnings = [f'PDF page {page} contains image/embedded graphical or annotation content; only extractable text is available. OCR is not implemented.' for page in range(1, 61)]
    document['warnings'] = warnings
    document['reasoning']['warnings'] = ['The primary official source could not be retrieved; current official wording remains unverified.']
    model = normalise(_record(document))
    assert len(model['review_notes']) <= 9
    assert any('official source could not be retrieved' in item.lower() for item in model['review_notes'])
    assert any('PDF pages' in item for item in model['coverage'])
    assert model['warning_count'] >= 61


def test_query_fulfilment_email_removes_unverified_legal_specifics_from_send_ready_body():
    document = _document('The internal standard requires practical security steps.')
    research = _research('Public summaries mention a 72-hour notification period.')
    research['unresolved_questions'] = ['The exact operative deadline and whether 72 hours is a firm requirement remain unconfirmed.']
    draft = {'title': 'Breach email', 'draft_type': 'email', 'audience': 'Manager', 'draft': 'Subject: Possible breach\n\nDear Manager,\n\nWe should contain the exposure now. A public summary mentions 72 hours for notification.\n\nKind regards,\n[Your name]', 'key_points': [], 'evidence_used': [], 'assumptions': [], 'unresolved_items': [], 'warnings': [], 'human_review_required': True, 'external_action_taken': False}
    model = normalise(_record(document, research, draft, task='Write a short email to my manager about a possible data breach.'))
    assert model['query_fulfilment']['copy_ready_email_safe'] is False
    email = email_content(model)
    assert '72 hours' not in email['body'].lower()
    assert '72 hours' in email['verification_notes'].lower()


def test_email_export_without_a_draft_is_rejected():
    model = normalise(_record(_document('Summary.'), task='Write an email to my manager.'))
    try:
        email_content(model)
    except Exception as exc:
        assert 'no compatible completed output' in str(exc).lower()
    else:
        raise AssertionError('Email export must not fabricate a missing Drafting output')


def test_query_fulfilment_flags_missing_official_current_guidance_and_stage_contradiction():
    document = _document('I cannot browse the web. The internal record says only this.')
    research = _research('Public guidance reviewed.', sources=[{'source_id': 'web-1', 'title': 'Secondary summary', 'url': 'https://example.test/summary', 'fetched': True, 'quality_hint': 'general_public_web_assess_authority'}])
    model = normalise(_record(document, research, task='Check the latest official guidance online and summarise it.'))
    query = model['query_fulfilment']
    assert query['status'] == 'partial'
    assert query['official_sources_retrieved'] == 0
    assert any('official' in issue.lower() for issue in query['issues'])


def test_pdf_export_is_bounded_for_a_long_no_draft_report():
    summary = '\n\n'.join(['Detailed finding paragraph with readable words and no artificial splitting.'] * 220)
    model = normalise(_record(_document(summary, facts=[]), task='Explain the supplied record.'))
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(render_pdf(model)))
    assert 1 <= len(reader.pages) <= 20


def test_stage_local_browse_limitation_is_not_contradictory_when_research_succeeded():
    document = _document('I cannot access the web. The internal record says only this.')
    research = _research('Research retrieved official guidance.', sources=[{'source_id': 'web-1', 'title': 'Official guidance', 'url': 'https://regulator.example/guidance', 'fetched': True, 'quality_hint': 'official_government_or_regulator'}])
    model = normalise(_record(document, research, task='Check the latest official guidance online and summarise it.'))
    text, _ = _docx_text(render_docx(model))
    assert 'I cannot access the web' not in text
    assert 'Document stage had no public-web access' in text
    assert 'Research retrieved 1 of 1 selected source' in text
