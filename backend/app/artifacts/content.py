"""Bounded, reader-first presentation model from retained agent results."""
from __future__ import annotations
import json
import re
from urllib.parse import urlsplit

from app.services.warning_summary import summarize_warnings

_BROWSE_CLAIM=re.compile(r"\b(?:cannot|can\'t|could not|unable to|no)\b[^.!?]{0,120}\b(?:browse|access\s+the\s+(?:web|internet)|check\s+online|search\s+online)\b[^.!?]*[.!?]?",re.I)

FORMATS={'docx':('docx','application/vnd.openxmlformats-officedocument.wordprocessingml.document'), 'xlsx':('xlsx','application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'), 'pptx':('pptx','application/vnd.openxmlformats-officedocument.presentationml.presentation'), 'pdf':('pdf','application/pdf'), 'email':('eml','message/rfc822')}
MAX_CONTENT=80_000
MESSAGES={
 'unsupported_conversion':'Full conversion of original files is not supported. Request an analysis or draft, then choose its export format.',
 'unsupported_format':'That output format is not supported. Choose Word, Excel, PowerPoint, PDF or Email draft.',
 'no_content':'This task has no compatible completed output to export. Complete or retry the task first.',
 'invalid_content':'The saved output could not be rendered safely. Review the result or choose another format.',
 'content_limit':'This output exceeds safe rendering limits. Request a shorter deliverable or export a smaller task.',
 'invalid_filename':'Use a plain filename with the matching output extension and no paths or control characters.',
 'render_timeout':'File generation took too long. Retry or choose a simpler output format.',
 'render_failed':'The file could not be generated safely. Retry or choose another format; the task result is preserved.',
 'render_interrupted':'File generation was interrupted. Retry; the saved task result is preserved.',
 'render_busy':'File generation is busy. Wait a moment and retry.',
 'output_limit':'The generated file exceeds the 5 MB output limit. Request a shorter deliverable.',
 'storage_full':'Generated-file storage is full. Wait for old files to expire, then retry.',
 'not_found':'This generated file is unavailable or expired. Reopen the task and generate it again.',
 'font_unsupported':'The installed PDF font cannot display some characters. Choose Word or ask the researcher to install a suitable font.',
 'invalid_recipient':'Enter one plain email address without header fields, line breaks or display-name syntax.',
}
class ArtifactError(Exception):
    def __init__(self,code):
        self.code=code if code in MESSAGES else 'render_failed'
        super().__init__(MESSAGES[self.code])


def text(value):
    if not isinstance(value,str) or re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]',value):raise ArtifactError('invalid_content')
    try:value.encode('utf-8')
    except UnicodeError:raise ArtifactError('invalid_content') from None
    return value


def infer_format(request,selected='auto'):
    if re.search(r'\bconvert\b.{0,60}\b(?:uploaded|attached|original|file)\b.{0,60}\b(?:to|into|as)\b',text(request).lower()):raise ArtifactError('unsupported_conversion')
    if selected!='auto':
        if selected not in FORMATS:raise ArtifactError('unsupported_format')
        return selected
    value=text(request).lower()
    if re.search(r'\b(?:export|download|deliver|output|convert)\b.{0,55}\.(exe|zip|html|csv|odt|xls|ppt)\b',value):raise ArtifactError('unsupported_format')
    if re.search(r'\b(?:export|download|deliver|output|convert|create|generate|produce)\b.{0,55}\b(?:exe|executable|zip|html|csv|odt|xls|ppt|png|jpeg|jpg|svg|gif|video)\b',value):raise ArtifactError('unsupported_format')
    choices=[]
    for kind,words in [('xlsx',r'excel|xlsx|spreadsheet|workbook'),('pptx',r'powerpoint|pptx|presentation|slides'),('pdf',r'pdf'),('docx',r'word|docx'),('email',r'email|e-mail')]:
        if re.search(r'\b(?:as|in|into|to)\s+(?:an?\s+)?(?:'+words+r')\b',value) or re.search(r'\b(?:create|generate|prepare|produce|make|draft|export|deliver)\s+(?:an?\s+)?(?:[\w-]+\s+){0,3}(?:'+words+r')\b',value):choices.append(kind)
    if len(choices)>1:raise ArtifactError('unsupported_format')
    return choices[0] if choices else 'docx'


def recipient(value):
    if value is None or value=='':return None
    if not isinstance(value,str) or len(value)>254 or not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?\.[A-Za-z]{2,63}",value):raise ArtifactError('invalid_recipient')
    return value


def blocks(value):
    lines=text(value).splitlines();result=[];paragraph=[];index=0
    def flush():
        if paragraph:result.append({'kind':'paragraph','text':_inline_plain('\n'.join(paragraph))});paragraph.clear()
    while index<len(lines):
        line=lines[index].strip()
        if '|' in line and index+1<len(lines) and re.fullmatch(r'[\s|:\-]+',lines[index+1]) and '-' in lines[index+1]:
            flush();headers=[c.strip() for c in line.strip('|').split('|')];rows=[];index+=2
            while index<len(lines) and '|' in lines[index] and lines[index].strip():
                row=[c.strip() for c in lines[index].strip().strip('|').split('|')]
                if len(row)!=len(headers):raise ArtifactError('invalid_content')
                rows.append(row);index+=1
            if not rows or len(headers)>12 or len(rows)>500:raise ArtifactError('content_limit')
            result.append({'kind':'table','headers':headers,'rows':rows});continue
        if re.match(r'^#{1,6}\s+',line):flush();result.append({'kind':'heading','text':_inline_plain(re.sub(r'^#{1,6}\s+','',line))})
        elif re.match(r'^(?:[-*+]\s+|\d+[.)]\s+)',line):flush();result.append({'kind':'bullet','text':_inline_plain(re.sub(r'^(?:[-*+]\s+|\d+[.)]\s+)','',line))})
        elif not line:flush()
        else:paragraph.append(line)
        index+=1
    flush();return result


def _inline_plain(value):
    text=str(value)
    text=re.sub(r'\[([^\]]+)\]\([^)]+\)',r'\1',text)
    text=re.sub(r'\*\*(.+?)\*\*',r'\1',text)
    text=re.sub(r'(?<!\w)__(.+?)__(?!\w)',r'\1',text)
    text=re.sub(r'`(.+?)`',r'\1',text)
    text=re.sub(r'\*(.+?)\*',r'\1',text)
    return text


def _cell(value):
    value=_inline_plain(value)
    value=re.sub(r'\s+',' ',str(value)).strip()
    return value if len(value)<=800 else value[:790].rstrip()+'… [shortened; see source]'


def _reader_table(headers, rows, *, checklist=False):
    width=max((len(row) for row in rows), default=0)
    if len(headers)!=width or not headers:raise ArtifactError('invalid_content')
    keep=[index for index in range(width) if any(row[index].strip() for row in rows) or headers[index].strip()]
    headers=[headers[index] for index in keep];rows=[[row[index] for index in keep] for row in rows]
    rows=[[_cell(value) for value in row] for row in rows]
    if not headers:raise ArtifactError('invalid_content')
    if len(headers)>5:
        first=0
        merged_hash=False
        if headers[0].strip() in {'#','no.','no','item'} and len(headers)>1:
            headers[0]='Inspection item' if checklist or any('check' in h.lower() for h in headers) else headers[0]
            headers=[headers[0]]+headers[2:]
            rows=[[f"{row[0]}. {row[1]}" if row[0].strip() else row[1]]+row[2:] for row in rows]
            first=0;merged_hash=True
        action_index=None
        for index in range(len(headers)-1,0,-1):
            if re.search(r'action|recommend|next|status|notes?|follow',headers[index],re.I):
                action_index=index;break
        middle_end=action_index if action_index is not None else len(headers)
        start=first+1
        type_index=None
        if checklist:
            for index in range(start,middle_end):
                if re.search(r'\btype\b|requirement type|category',headers[index],re.I):
                    type_index=index;break
        middle=[index for index in range(start,middle_end) if index!=type_index]
        if middle or type_index is not None:
            combined=[]
            for row in rows:
                parts=[]
                for index in middle:
                    label=headers[index].strip()
                    value=row[index].strip()
                    if value and value not in {'—','-','–','n/a','N/A'}:
                        parts.append(f"{label}: {value}" if label else value)
                combined.append(['; '.join(parts)])
            combined_header='Source and evidence' if any(re.search(r'source|regulation|guideline|standard|act|evidence|document',h,re.I) for h in [headers[i] for i in middle]) else 'Details'
            new_headers=[headers[first]]+([headers[type_index]] if type_index is not None else [])+[combined_header]+([headers[action_index]] if action_index is not None else [])
            new_rows=[[row[first]]+([row[type_index]] if type_index is not None else [])+row_combined+([row[action_index]] if action_index is not None else []) for row,row_combined in zip(rows,combined)]
            headers,rows=new_headers,new_rows
    if checklist and len(headers)<5 and not any(h.lower().strip()=='status' for h in headers):
        insert=len(headers)-1 if len(headers)>1 else len(headers)
        headers=headers[:insert]+['Status']+headers[insert:]
        rows=[row[:insert]+['Verify']+row[insert:] for row in rows]
    return {'kind':'table','headers':headers,'rows':rows}


def _normalise_blocks(items, *, checklist=False):
    output=[]
    for block in items:
        if block.get('kind')=='table':
            output.append(_reader_table(list(block['headers']), [list(row) for row in block['rows']], checklist=checklist))
        else:
            output.append(block)
    return output


def _normal(value):
    return re.sub(r'[^a-z0-9]+',' ',str(value).lower()).strip()


def _unique_bullets(blocks_list, statements, summary, limit=8):
    parts=[str(block.get('text','')) for block in blocks_list]
    for block in blocks_list:
        if block.get('kind')=='table':
            parts.extend(str(value) for row in block.get('rows',[]) for value in row)
            parts.extend(str(value) for value in block.get('headers',[]))
    existing=_normal(' '.join(parts))
    seen=set()
    added=0
    for statement in statements:
        value=re.sub(r'\s+',' ',str(statement)).strip()
        if not value:continue
        key=_normal(value)[:140]
        if not key or key in seen or key in existing:continue
        seen.add(key);blocks_list.append({'kind':'bullet','text':value});added+=1
        if added>=limit:break
    return blocks_list


def _agent_outputs(result):
    found={}
    for item in result.get('agent_results') or []:
        if not isinstance(item,dict):continue
        name=item.get('agent');raw=item.get('output')
        if not isinstance(name,str):continue
        data=None
        if isinstance(raw,str) and raw:
            try:data=json.loads(raw)
            except ValueError:data=None
        found[name]={'agent':item,'data':data if isinstance(data,dict) else None,'raw':raw if isinstance(raw,str) else ''}
    return found


def _reference_kind(source):
    if not source.get('fetched'):return 'inaccessible'
    if source.get('quality_hint')=='official_government_or_regulator':return 'official'
    return 'secondary'


def _collect_evidence(document,research):
    evidence=[]
    def add(item):
        key=(item.get('id'),item.get('title'),item.get('locator'),item.get('url'))
        if key not in {(i.get('id'),i.get('title'),i.get('locator'),i.get('url')) for i in evidence}:evidence.append(item)
    reasoning=(document or {}).get('reasoning') or {}
    for item in reasoning.get('evidence') or []:
        if not isinstance(item,dict):continue
        add({'id':text(item.get('source_id','')),'title':text(item.get('source_name','')),'locator':text(item.get('locator','')),'fact':text(item.get('fact','')),'url':'','kind':'uploaded_document'})
    catalog={str(item.get('source_id')):item for item in (research or {}).get('sources') or [] if isinstance(item,dict) and item.get('source_id')}
    for item in (research or {}).get('evidence') or []:
        if not isinstance(item,dict):continue
        source=catalog.get(str(item.get('source_id'))) or {}
        add({'id':text(item.get('source_id','')),'title':text(item.get('title','')),'locator':text(item.get('locator') or ''),'fact':text(item.get('fact','')),'url':text(item.get('url','')),'kind':_reference_kind(source)})
    for source in (research or {}).get('sources') or []:
        if not isinstance(source,dict):continue
        add({'id':text(source.get('source_id','')),'title':text(source.get('title','')),'locator':'Public source','fact':'Source retrieved' if source.get('fetched') else 'Source not retrieved; do not treat as verified evidence','url':text(source.get('url','')),'kind':_reference_kind(source),'fetch_error':text(source.get('fetch_error') or '')})
    for item in (research or {}).get('internal_sources') or []:
        if not isinstance(item,dict):continue
        add({'id':text(item.get('reference_id','')),'title':'Internal record: '+text(item.get('origin','')),'locator':text(item.get('source_id','')),'fact':'; '.join(text(v) for v in item.get('facts',[])),'url':'','kind':'internal'})
    return evidence


def _reference_line(item):
    kind=item.get('kind');title=item.get('title') or ('Uploaded document' if kind=='uploaded_document' else 'Official publication' if kind=='official' else 'Public source' if kind=='secondary' else 'Inaccessible source' if kind=='inaccessible' else 'Internal record')
    if kind=='uploaded_document':
        locator=f", {item['locator']}" if item.get('locator') else ''
        return f"Uploaded document: {title}{locator}"
    if kind=='official':return f"Official source: {title} — {item.get('url','')} (retrieved)"
    if kind=='secondary':return f"Secondary source: {title} — {item.get('url','')} (retrieved; not authoritative wording)"
    if kind=='inaccessible':return f"Inaccessible source: {title} — {item.get('url','')} ({item.get('fetch_error') or 'not retrieved'}); not treated as verified"
    if kind=='internal':return f"Internal record: {title} — {item.get('locator','')}"
    return f"Source: {title}"


def _stage_name(name):
    return {'document':'Document','research':'Research','drafting':'Drafting'}.get(name,name.title())


def _clean_draft(value,title):
    lines=[line.rstrip() for line in str(value).strip().splitlines()]
    while lines and not lines[0].strip():lines.pop(0)
    if lines:
        first=re.sub(r'^#{1,6}\s*','',lines[0]).strip().strip('*_').strip()
        duplicate=(
            _normal(first)==_normal(title)
            or _normal(first)==_normal(title.replace(' (Draft)',''))
            or first.upper()==title.upper()
            or (len(first)<=150 and first.isupper() and not first.endswith(('.', '?', '!')) and len(first.split())>=3)
        )
        if duplicate:
            lines=lines[1:]
            while lines and not lines[0].strip():lines.pop(0)
    return '\n'.join(lines).strip()


def _display_title(task_text):
    raw=re.sub(r'\s+',' ',str(task_text)).strip()
    first=re.split(r'(?<=[.?!])\s+',raw)[0] if raw else 'Weave deliverable'
    if len(first)<=120:return first
    cut=first[:117].rsplit(' ',1)[0]
    return cut.rstrip(' ,;:-')+'…'


def _humanize_source_ids(value,document,research):
    text=str(value)
    web={str(item.get('source_id')):str(item.get('title') or '') for item in (research or {}).get('sources') or [] if isinstance(item,dict)}
    files={str(item.get('id')):str(item.get('filename') or '') for item in (document or {}).get('sources') or [] if isinstance(item,dict)}
    def replace(match):
        token=match.group(0)
        if token in web and web[token]:return web[token][:120]
        if token.startswith('document:'):
            key=token.split(':',1)[1]
            if files.get(key):return files[key]
        if files.get(token):return files[token]
        return 'public source' if token.startswith('web-') else 'uploaded document'
    return re.sub(r'\bweb-\d+\b|document:[a-f0-9]{16,}|[a-f0-9]{32}\b',replace,text)


def _reconcile_warnings(warnings,research):
    fetched=any(isinstance(source,dict) and source.get('fetched') for source in (research or {}).get('sources') or [])
    official=any(isinstance(source,dict) and source.get('fetched') and source.get('quality_hint')=='official_government_or_regulator' for source in (research or {}).get('sources') or [])
    output=[]
    for warning in warnings:
        low=str(warning).lower()
        if fetched and re.search(r'no (?:external|live|online)\b[^.]{0,60}(?:lookup|research|search|check)|no external or live lookup',low):continue
        if official and 'no fetched known official publisher' in low:continue
        output.append(warning)
    return output


def _rewrite_incident_communication(text):
    value=str(text)
    replaced=False
    safe='Escalate promptly so legal/compliance and the incident lead can assess any time-sensitive notification obligations using the facts available, and coordinate external communications through them while the assessment continues.'
    patterns=[
        r'(?im)^\s*until scope is verified,?\s*i suggest no external communication and no internal circulation of unverified numbers\.?\s*$',
        r'(?i)until scope is verified,?\s*i suggest no external communication and no internal circulation of unverified numbers\.?',
        r'(?i)before any notification or external communication',
        r'(?i)until facts are confirmed',
    ]
    for pattern in patterns:
        if re.search(pattern,value):
            if 'before any notification' in pattern or 'until facts are confirmed' in pattern:
                value=re.sub(pattern,'while facts are being confirmed',value) if 'until facts are confirmed' in pattern else re.sub(pattern,'while time-sensitive notification obligations are assessed urgently',value)
            else:
                value=re.sub(pattern,safe,value)
            replaced=True
    if replaced and safe.lower() not in value.lower():
        value=value.rstrip()+'\n\n'+safe
    return value,replaced


def _material_extra(fulfilment,query,drafting,document,research):
    extra=[]
    extra.extend(str(v) for v in (fulfilment or {}).get('issues',[]))
    extra.extend(str(v) for v in (query or {}).get('issues',[]))
    extra.extend(str(v) for v in (drafting or {}).get('unresolved_items',[]))
    extra.extend(str(v) for v in (drafting or {}).get('assumptions',[]))
    reasoning=(document or {}).get('reasoning') or {}
    extra.extend(str(v) for v in reasoning.get('missing_information',[]))
    extra.extend(str(v) for v in reasoning.get('uncertainties',[]))
    extra.extend(str(v) for v in (research or {}).get('unresolved_questions',[]))
    extra.extend('Conflicting evidence: '+str(v.get('description','')) for v in (research or {}).get('conflicting_information',[]) if isinstance(v,dict))
    return extra


def normalise(record):
    try:
        if len(json.dumps(record,ensure_ascii=False,allow_nan=False).encode())>2_000_000:raise ArtifactError('content_limit')
        result=record['result']
        from app.services.fulfilment import assess
        fulfilment=record.get('fulfilment') or assess(record.get('task_text',''),result)
        query=(fulfilment or {}).get('query_fulfilment') or {}
        if not query:
            from app.services.query_fulfilment import assess_query_fulfilment
            query=assess_query_fulfilment(record.get('task_text',''),result,fulfilment)
        agents=_agent_outputs(result)
        document=(agents.get('document') or {}).get('data') or {}
        research=(agents.get('research') or {}).get('data') or {}
        drafting=(agents.get('drafting') or {}).get('data') or {}
        reasoning=document.get('reasoning') or {}
        draft=str(drafting.get('draft') or '').strip()
        checklist=query.get('requested_format')=='checklist'
        raw_sections=[]
        for name,item in agents.items():
            raw=item.get('raw') or '';data=item.get('data')
            if data is not None or not raw.strip():continue
            if raw.lstrip().startswith(('{','[')) or raw.strip()=='null':raise ArtifactError('invalid_content')
            raw_sections.append({'title':_stage_name(name)+' output','blocks':blocks(raw)})
        validated=bool(
            (reasoning.get('relevant_facts') and reasoning.get('evidence'))
            or (research.get('findings') and research.get('evidence'))
            or draft or raw_sections
        )
        partial=bool(result.get('orchestration_status')!='success' or result.get('errors') or (fulfilment or {}).get('status') in {'partial','unable_to_answer'})
        if not validated:raise ArtifactError('no_content')
        title=text(drafting.get('title') or _display_title(record.get('task_text','Weave deliverable')))
        model={'title':title,'sections':[],'evidence':[],'review_notes':[],'coverage':[],'technical':[],
               'task_id':record['id'],'task_reference':text(result.get('task_reference','')),'router_version':text(result.get('router_version','router-v0.4')),
               'review_state':text(record.get('review_status','unreviewed')),'query_fulfilment':query,'partial':partial,
               'has_draft':bool(draft),'warning_count':0,'references':[],'stage_summary':query.get('stage_summary') or {},
               'email_verification_notes':[]}
        warnings=list(result.get('warnings') or [])
        for name,item in agents.items():
            agent=item.get('agent') or {};data=item.get('data') or {}
            warnings.extend(agent.get('warnings') or [])
            warnings.extend(data.get('warnings') or [])
            if name=='document':
                warnings.extend((data.get('reasoning') or {}).get('warnings') or [])
                for source in data.get('sources') or []:
                    coverage=source.get('coverage') or {}
                    warnings.extend(coverage.get('limitations') or [])
                    if source.get('truncated'):warnings.append('Source '+str(source.get('id') or '')+': extraction was truncated. Later source content was not reviewed.')
                    if source.get('format')=='docx' and not coverage:warnings.append('DOCX extraction is limited to 200,000 characters. Rendered page numbers are unavailable; reported source locators are not verified physical page numbers. This export does not reproduce the complete original document.')
                if (data.get('reasoning_metadata') or {}).get('context_truncated'):warnings.append('Document reasoning context was truncated; extracted text is not proof of complete model coverage.')
            elif name=='research':
                warnings.extend('Unresolved question: '+str(v) for v in data.get('unresolved_questions') or [])
                warnings.extend('Conflicting evidence: '+str(v.get('description','')) for v in data.get('conflicting_information') or [] if isinstance(v,dict))
                if (data.get('metadata') or {}).get('reasoning_context_truncated'):warnings.append('Research reasoning context was truncated; findings may not cover all retrieved evidence.')
                for source in data.get('sources') or []:
                    if source.get('content_truncated'):warnings.append('Public source '+str(source.get('source_id') or '')+' was only partially extracted.')
        warnings=_reconcile_warnings(warnings,research)
        summary=summarize_warnings(warnings,material_extra=_material_extra(fulfilment,query,drafting,document,research))
        model['review_notes']=summary['material'];model['coverage']=summary['coverage'];model['technical']=summary['technical'];model['warning_count']=summary['total']
        # Stage-local provenance retained without repeating full upstream reports.
        provenance_lines=[]
        for provenance in research.get('finding_provenance') or []:
            if not isinstance(provenance,dict):continue
            provenance_lines.append('Finding '+str(int(provenance.get('finding_index',0))+1)+' provenance: '+str(provenance.get('kind') or 'recorded')+'; internal: '+', '.join(str(v) for v in provenance.get('internal_reference_ids',[]))+'; external: '+', '.join(str(v) for v in provenance.get('external_source_ids',[])))
        model['technical'].extend(provenance_lines[:4])
        if len(provenance_lines)>4:model['technical'].append(f'{len(provenance_lines)-4} further provenance record(s) remain in the saved task result.')
        if len(model['technical'])>6:
            extra=len(model['technical'])-6
            model['technical']=model['technical'][:6]+[f'{extra} further technical notice(s) remain in the saved task record.']
        for key in ('review_notes','coverage','technical'):
            model[key]=[_humanize_source_ids(value,document,research) for value in model[key]]
        document_summary=_humanize_source_ids(reasoning.get('summary') or '',document,research)
        research_fetched=any(isinstance(source,dict) and source.get('fetched') for source in research.get('sources') or [])
        if document_summary and research_fetched and _BROWSE_CLAIM.search(document_summary):
            document_summary=_BROWSE_CLAIM.sub('',document_summary).strip()
            model['review_notes'].append('The Document stage had no public-web access; Research subsequently retrieved public sources. Any browsing limitation above applies only to the Document stage.')
        if document_summary:
            document_blocks=_normalise_blocks(blocks(document_summary),checklist=checklist)
        else:document_blocks=[]
        research_summary=_humanize_source_ids(research.get('summary',''),document,research)
        research_blocks=_normalise_blocks(blocks(research_summary),checklist=checklist) if research_summary else []
        if draft:
            draft_body=_clean_draft(draft,title)
            if drafting.get('draft_type')=='email':
                draft_body,incident_rewritten=_rewrite_incident_communication(draft_body)
                if incident_rewritten:model['email_verification_notes'].append('Incident-response wording was adjusted to require prompt assessment of time-sensitive notification obligations; no exact deadline is asserted.')
                unsafe=[str(item.get('text','')) for item in query.get('legal_specifics',[]) if isinstance(item,dict) and item.get('verification') in {'unresolved','secondary','unsupported'}]
                draft_body,removed=_split_email_body(draft_body,unsafe)
                if removed:
                    model['email_verification_notes'].append('Removed from the send-ready email pending verification: '+'; '.join(s[:300] for s in removed)[:1200])
                if query.get('copy_ready_email_safe') is False:
                    model['email_verification_notes'].extend(str(item) for item in query.get('issues',[]) if 'email' in str(item).lower() or 'legal' in str(item).lower())
            draft_blocks=_normalise_blocks(blocks(draft_body),checklist=checklist)
            model['sections'].append({'title':'Draft','blocks':draft_blocks})
            stage=[]
            for name in ('document','research','drafting'):
                if model['stage_summary'].get(name):stage.append({'kind':'bullet','text':model['stage_summary'][name]})
            if stage:model['sections'].append({'title':'What was checked','blocks':stage})
            if model['email_verification_notes']:
                model['sections'].append({'title':'Email verification notes — not part of the send-ready email','blocks':[{'kind':'paragraph','text':'These notes are kept separate from the email body. Verify or remove the listed items before sending.'}]+[{'kind':'bullet','text':v} for v in model['email_verification_notes']]})
        else:
            if document_blocks:
                heading='Direct answer' if query.get('requested_format')=='short_answer' else 'Checklist and source classification' if checklist else 'Comparison' if query.get('requested_format')=='comparison' else 'Findings from uploaded documents'
                facts=[_humanize_source_ids(item.get('statement'),document,research) for item in reasoning.get('relevant_facts') or [] if isinstance(item,dict)]
                blocks_list=_normalise_blocks(document_blocks,checklist=checklist)
                blocks_list=_unique_bullets(blocks_list,facts,document_summary,limit=6)
                model['sections'].append({'title':heading,'blocks':blocks_list})
            if research_blocks:
                heading='Current official information' if query.get('current_official_requested') else 'Findings from public sources'
                facts=[_humanize_source_ids(item.get('statement'),document,research) for item in research.get('findings') or [] if isinstance(item,dict)]
                blocks_list=_normalise_blocks(research_blocks,checklist=checklist)
                blocks_list=_unique_bullets(blocks_list,facts,research_summary,limit=8)
                model['sections'].append({'title':heading,'blocks':blocks_list})
            stage=[{'kind':'bullet','text':model['stage_summary'][name]} for name in ('document','research','drafting') if model['stage_summary'].get(name)]
            if stage:model['sections'].append({'title':'What was checked','blocks':stage})
        model['sections'].extend(raw_sections)
        if not model['sections']:raise ArtifactError('no_content')
        evidence=_collect_evidence(document,research)
        for item in evidence:
            if item['url']:
                parsed=urlsplit(item['url'])
                if parsed.scheme not in ('http','https') or not parsed.hostname or parsed.username or parsed.password:
                    item['url']='';model['technical'].append('An unsafe source address was omitted; review source '+item['id']+'.')
        model['evidence']=list({json.dumps(v,sort_keys=True):v for v in evidence}.values())
        lines=[]
        for item in model['evidence']:
            line=_reference_line(item)
            if len(line)>500:line=line[:499]+'…'
            if line not in lines:lines.append(line)
        if len(lines)>14:
            model['references']=lines[:14]+[f"{len(lines)-14} further reference(s) remain in the saved task record and Excel evidence sheet."]
        else:model['references']=lines
        model['reference_ids']=list(dict.fromkeys(f"{item.get('id')} — {item.get('title') or 'source'}" for item in model['evidence'][:14]))
        route_agents=list((result.get('route') or {}).get('agents') or [])
        drafting_selected='drafting' in route_agents
        drafting_item=agents.get('drafting') or {}
        drafting_status=str((drafting_item.get('agent') or {}).get('status') or '')
        drafting_error=str((drafting_item.get('agent') or {}).get('error') or '')
        drafting_failed=drafting_selected and not draft and drafting_status in {'blocked','error'}
        if draft and partial:
            model['review_notes'].insert(0,'Fulfilment is Partial because evidence coverage or verification is incomplete; the requested draft is present below and is not a missing deliverable.')
        elif drafting_failed:
            requested_name={'report':'management report','email':'email','checklist':'checklist','comparison':'comparison'}.get(query.get('requested_format'),'requested deliverable')
            upstream_errors=result.get('errors') or []
            upstream_reason=str((upstream_errors[0].get('message') if upstream_errors else '') or drafting_error or 'Drafting was selected but did not complete.')
            if not upstream_reason.endswith(('.', '?', '!')):upstream_reason += '.'
            diagnostic=next((str(item.get('diagnostic_id')) for item in upstream_errors if item.get('diagnostic_id')),None)
            model['review_notes'].insert(0,f'The requested {requested_name} was not produced because Drafting was selected but blocked or failed after an upstream stage: {upstream_reason} Validated earlier-stage findings are presented as partial work, not as the finished deliverable.')
            status_blocks=[{'kind':'paragraph','text':f'The requested {requested_name} was not produced. Drafting was selected but {drafting_status or 'did not complete'} after an upstream stage did not complete successfully. {upstream_reason}'}]
            if diagnostic:status_blocks.append({'kind':'paragraph','text':f'Upstream diagnostic reference: {diagnostic}'})
            status_blocks.extend([{'kind':'paragraph','text':'The validated Document and Research findings shown above are partial work. They are not the requested finished document.'},{'kind':'paragraph','text':'Next: review the upstream diagnostic reference, verify the unresolved official sources, and retry the requested deliverable when the upstream stage can complete.'}])
            model['sections'].append({'title':'Requested deliverable status','blocks':status_blocks})
        if draft:
            model['notice']=('Draft returned — Partial fulfilment because evidence coverage or verification is incomplete. Human review required. ' if partial else 'Generated working output — human review required. ')+'Verify evidence, material limitations and source coverage before use. This is not legal approval. No email was sent and no external action was taken.'
        elif drafting_failed:
            model['notice']='Requested deliverable not produced — Partial findings retained. Human review required. Verify evidence, material limitations and source coverage before use. This is not legal approval.'
        else:
            model['notice']=('Validated findings — Partial fulfilment because evidence coverage is incomplete; no Drafting was requested. Human review required. ' if partial else 'Validated findings — human review required. ')+'Verify evidence and source coverage before use. This is not legal approval. No external action was taken.'
        if len(json.dumps(model,ensure_ascii=False).encode())>MAX_CONTENT or sum(len(s['blocks']) for s in model['sections'])>600:raise ArtifactError('content_limit')
        return model
    except ArtifactError:raise
    except (TypeError,ValueError,KeyError,AttributeError,UnicodeError,RecursionError):raise ArtifactError('invalid_content') from None


def sections(model, *, technical=True):
    result=list(model['sections'])
    if model.get('review_notes'):
        result.append({'title':'Material limitations and verification gaps','blocks':[{'kind':'paragraph','text':'These points affect how far the answer can be relied on.'}]+[{'kind':'bullet','text':v} for v in model['review_notes']]})
    if model.get('references'):
        result.append({'title':'References','blocks':[{'kind':'paragraph','text':v} for v in model['references']]})
    if model.get('coverage'):
        result.append({'title':'Coverage notes','blocks':[{'kind':'bullet','text':v} for v in model['coverage']]})
    if technical:
        appendix=[{'kind':'paragraph','text':'Task '+model['task_id']+' | '+model['task_reference']+' | '+model['router_version']+' | Review state at generation: '+model['review_state']}]
        for name in ('document','research','drafting'):
            if model.get('stage_summary',{}).get(name):appendix.append({'kind':'bullet','text':model['stage_summary'][name]})
        appendix.append({'kind':'paragraph','text':f"{model.get('warning_count',0)} detailed notices are retained in the saved task record; the grouped reader-facing limitations are shown above."})
        for value in model.get('technical',[])[:8]:appendix.append({'kind':'bullet','text':value})
        if model.get('reference_ids'):
            appendix.append({'kind':'paragraph','text':'Technical reference IDs:'})
            for reference_id in model['reference_ids'][:8]:
                appendix.append({'kind':'bullet','text':reference_id})
        result.append({'title':'Appendix — technical record','blocks':appendix})
    return result


def plain(block):
    if block['kind']=='table':return '\n'.join(' | '.join(row) for row in [block['headers']]+block['rows'])
    return block['text']


def _split_email_body(body, unsafe):
    if not unsafe:return body,[]
    kept=[];removed=[]
    for paragraph in re.split(r'\n{2,}',body):
        kept_lines=[]
        for line in paragraph.splitlines():
            sentences=re.split(r'(?<=[.!?])\s+',line)
            safe=[sentence for sentence in sentences if not any(token and token in sentence.lower() for token in unsafe)]
            unsafe_sentences=[sentence for sentence in sentences if any(token and token in sentence.lower() for token in unsafe)]
            if safe:kept_lines.append(' '.join(safe).strip())
            removed.extend(unsafe_sentences)
        if kept_lines:kept.append('\n'.join(kept_lines))
    return '\n\n'.join(kept).strip(),[s.strip() for s in removed if s.strip()]


def _email_safe_draft(model):
    selected=next((s for s in model['sections'] if s['title']=='Draft'),None)
    if selected is None:raise ArtifactError('no_content')
    body='\n\n'.join(plain(b) for b in selected['blocks'])
    unsafe=[item.get('text','') for item in (model.get('query_fulfilment') or {}).get('legal_specifics',[]) if item.get('verification') in {'unresolved','secondary','unsupported'}]
    notes=list(model.get('email_verification_notes') or [])
    body,removed=_split_email_body(body,unsafe)
    if removed:
        notes.append('Removed from the send-ready email pending verification: '+'; '.join(s[:300] for s in removed)[:1200])
    return body,notes


def email_content(model,to=None):
    body,_notes=_email_safe_draft(model)
    notes=list(_notes)
    if model.get('review_notes'):
        notes.append('Verification notes: '+'; '.join(str(v) for v in model['review_notes'][:8]))
    if model.get('references'):
        notes.append('Source references: '+' | '.join(str(v) for v in model['references'][:8]))
    if model.get('coverage'):
        notes.append('Coverage notes: '+'; '.join(str(v) for v in model['coverage'][:6]))
    subject=model['title'].replace('\r',' ').replace('\n',' ')
    match=re.match(r'^Subject:\s*([^\n]+)\n+',body,re.I)
    if match:subject=match.group(1).replace('\r',' ');body=body[match.end():]
    lines=body.strip().splitlines();greeting='Hello,';closing='Kind regards,\n[Your name]'
    if lines and re.match(r'^(Dear|Hello|Hi|Good morning|Good afternoon)\b',lines[0],re.I):greeting=lines.pop(0)
    for i in range(max(0,len(lines)-5),len(lines)):
        if re.match(r'^(Kind regards|Regards|Best regards|Sincerely|Thank you|Thanks)[,\s]*$',lines[i],re.I):closing='\n'.join(lines[i:]);lines=lines[:i];break
    main='\n'.join(lines).strip()
    verification='\n'.join(notes) or 'No additional verification notes were recorded for this email.'
    return {'subject':subject,'to':to,'greeting':greeting,'body':greeting+'\n\n'+main+'\n\n'+closing,'verification_notes':verification,'sent':False}
