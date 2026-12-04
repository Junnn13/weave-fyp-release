"""Conservative verifiable fulfilment, independent of orchestration success."""
import json
import re

def _assess(task,result,*,artifact_error=None):
    if not result:return dict(status='unverified',issues=['This historical record lacks verifiable fulfilment metadata.'],next_steps=['Review the retained findings and original sources before relying on the result.'])
    if result.get('orchestration_status')=='error' or result.get('errors'):
        first=(result.get('errors') or [{}])[0]
        issues=[first.get('message') or 'Execution failed. Review the available findings and issues.']
        next_steps=[first.get('next_step') or 'Resolve the reported issue before submitting a new task.']
        if first.get('diagnostic_id'):issues.append(f"Diagnostic reference: {first['diagnostic_id']}")
        validated_upstream=False
        for item in result.get('agent_results',[]):
            if item.get('status') not in ('success','error') or not item.get('output'):continue
            try:data=json.loads(item.get('output') or '{}')
            except (ValueError,TypeError):continue
            if not isinstance(data,dict):continue
            if item.get('agent')=='document':
                reasoning=data.get('reasoning') or {}
                if reasoning.get('relevant_facts') and reasoning.get('evidence'):validated_upstream=True
            elif item.get('agent')=='research':
                if data.get('findings') and data.get('evidence'):validated_upstream=True
            elif item.get('agent')=='drafting':
                if data.get('draft'):validated_upstream=True
        if validated_upstream:
            failed_stages={item.get('stage') for item in result.get('errors',[])}
            if 'research' in failed_stages:
                issues.append('Current external information could not be fully verified; validated uploaded-document findings are retained.')
            if 'drafting' in failed_stages:
                issues.append('The requested drafted artifact was not completed; validated upstream findings are retained.')
            if 'document' in failed_stages:
                issues.append('Document analysis did not complete; any earlier validated evidence is retained only as partial work.')
            issues.append('This is a partial result, not the requested final deliverable.')
            next_steps.append('Review the validated partial findings, original sources and unresolved items before relying on them.')
            return dict(status='partial',issues=list(dict.fromkeys(issues)),next_steps=list(dict.fromkeys(next_steps)))
        if any(item.get('status')=='error' and item.get('agent')=='document' for item in result.get('agent_results',[])):issues.append('Extracted document evidence is preserved below; it is not a validated final analysis.')
        return dict(status='failed',issues=issues,next_steps=next_steps)
    issues=[];next_steps=[];unavailable=False;has_content=False;uncertain=False
    filenames=set()
    for agent in result.get('agent_results',[]):
        if agent.get('status')!='success':uncertain=True;continue
        try:data=json.loads(agent.get('output') or '{}')
        except (ValueError,TypeError):uncertain=True;continue
        if not isinstance(data,dict):uncertain=True;continue
        if agent['agent']=='document':
            reasoning=data.get('reasoning') or {};has_content|=bool(reasoning.get('relevant_facts') and reasoning.get('evidence'))
            if (data.get('reasoning_metadata') or {}).get('context_truncated'):uncertain=True;issues.append('The analysis context omitted source content; full coverage was not established.')
            if data.get('extraction_errors'):
                issues.append('Some required source documents could not be processed.');uncertain=True
                if any(item.get('code')=='task_index_limit' for item in data['extraction_errors']):next_steps.append('Split the attachments into smaller tasks to examine the files omitted by the source-index limit.')
            if not data.get('sources'):unavailable=True;issues.append('No source document was available for verification.')
            for source in data.get('sources',[]):
                if source.get('filename'):filenames.add(source['filename'].lower())
                coverage=source.get('coverage',{});state=coverage.get('request_status')
                issues.extend(coverage.get('limitations',[])[:5])
                if coverage.get('pages_with_unsupported_content') and not coverage.get('requested_scope_complete'):uncertain=True;issues.append('PDF images or annotations were not examined; available text does not prove complete page coverage.')
                if state=='unsupported_pagination':unavailable=True;issues.append('The requested Word physical page cannot be verified without rendering.');next_steps.append('Upload a PDF to preserve physical page numbers, then repeat the page-specific request.')
                elif state in ('page_unavailable','section_not_found'):unavailable=True;issues.append('The requested page or section was not available as readable text.');next_steps.append('Supply a readable PDF page or a clearly identified source section.')
                if (source.get('truncated') or coverage.get('omitted_ids')) and not coverage.get('requested_scope_complete'):uncertain=True;issues.append('Only selected source sections were examined; omitted sections may affect the answer.')
                if coverage.get('scope')=='document_wide' and (not coverage.get('fully_examined') or not coverage.get('supported_content_examined')):uncertain=True;issues.append('Full-document coverage was not established.')
            for key in ['missing_information','uncertainties']:
                if reasoning.get(key):uncertain=True;issues.extend(reasoning[key][:10])
            if not has_content:unavailable=True;issues.append('No source-grounded answer was established.')
        elif agent['agent']=='research':
            if not data.get('findings') or not data.get('evidence'):unavailable=True;issues.append('Research did not establish the required source-grounded findings.')
            has_content|=bool(data.get('findings') and data.get('evidence'))
            if data.get('unresolved_questions') or data.get('conflicting_information') or data.get('warnings'):uncertain=True;issues.append('Research has unresolved questions or evidence limitations; verify the cited sources.')
        elif agent['agent']=='drafting':
            has_content|=bool(data.get('draft'))
            if data.get('assumptions') or data.get('unresolved_items'):uncertain=True;issues.append('The draft contains assumptions or unresolved items requiring review.')
    requested_names=re.findall(r'\b([a-zA-Z0-9_-]+\.(?:pdf|docx|txt|csv|md|json))\b',task,re.I)
    if any(name.lower() not in filenames for name in requested_names):unavailable=True;issues.append('An explicitly requested source filename was not processed.');next_steps.append('Attach the requested file or correct its filename before repeating the task.')
    if artifact_error:uncertain=True;issues.append('The requested deliverable was not produced.');next_steps.append('Retry generation from the saved task; the findings are preserved.')
    if result.get('orchestration_status')!='success':unavailable=True
    status='unable_to_answer' if unavailable or not has_content else 'partial' if uncertain else 'completed'
    if not next_steps:next_steps=['Check findings, source locations and any missing information before using this result.']
    return dict(status=status,issues=list(dict.fromkeys(issues)),next_steps=list(dict.fromkeys(next_steps)),verification_basis='Recorded source availability, retrieval coverage, evidence presence and deliverable state; not a correctness score.')


def assess(task,result,*,artifact_error=None):
    """Return the existing fulfilment outcome plus deterministic request checks."""
    outcome = _assess(task, result, artifact_error=artifact_error)
    try:
        from app.services.query_fulfilment import assess_query_fulfilment
        outcome['query_fulfilment'] = assess_query_fulfilment(task, result, outcome)
    except Exception:
        outcome['query_fulfilment'] = {
            'requested_format': 'general', 'delivered_format': 'unknown',
            'status': 'unmet', 'checks': [], 'issues': ['Request fulfilment could not be checked safely.'],
            'official_sources_retrieved': 0, 'legal_specifics': [],
            'copy_ready_email_safe': False, 'contradictions': [], 'stage_summary': {},
        }
    return outcome
