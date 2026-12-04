"""Deterministic bounded section selection. No vector service or provider calls."""
import re

TEXT_BUDGET=30_000
STOP=set('the a an is of in on and or to for me what tell this document attached supplied please identify review information section page with from only'.split())

COMPARISON = re.compile(
    r'\b(compare|comparison|discrepanc(?:y|ies)|conflict(?:ing)?|differ(?:ence|ences|ent)?|'
    r'versus|vs\.?|source[ -]by[ -]source|each (?:document|file|source)|'
    r'(?:both|all)(?:\s+(?:the|two|three|\d+))?\s+(?:documents|files|sources)|cross[ -]document)\b',
    re.I,
)


def requested_page(task):
    found=re.search(r'\bpage\s+(\d{1,4})\b',task,re.I)
    return int(found[1]) if found else None


def _score(chunk, terms):
    words=set(re.findall(r'[a-z0-9]{3,}',chunk['text'].lower()))
    heads=set(re.findall(r'[a-z0-9]{3,}',chunk['section'].lower()))
    return len(words&terms)+5*len(heads&terms)


def _cost(chunk):
    return len(chunk['text'])+len(chunk['location'])+len(chunk['section'])+80


def _comparison_order(candidates, terms):
    """Anchor each quarter of the document, then fill by task relevance.

    This prevents late sections from being silently dropped merely because their
    wording does not repeat the user's terms, while keeping the budget bounded.
    """

    ranked=sorted(candidates,key=lambda c:_score(c,terms),reverse=True)
    if not ranked:
        return []
    anchors=[]
    width=max(1,len(candidates)//4)
    for quarter in range(4):
        start=quarter*width
        stop=len(candidates) if quarter==3 else min(len(candidates),(quarter+1)*width)
        block=candidates[start:stop]
        if block:
            best=max(block,key=lambda c:_score(c,terms))
            if best['id'] not in {item['id'] for item in anchors}:
                anchors.append(best)
    return anchors+[item for item in ranked if item['id'] not in {a['id'] for a in anchors}]


def retrieve(task,sources,*,batch=0,batches=1):
    page=requested_page(task)
    wide=bool(re.search(r'\b(entire|whole|all sections|every section|document-wide|full document)\b',task,re.I))
    comparison=bool(COMPARISON.search(task))
    budget=TEXT_BUDGET//max(1,len(sources))
    terms=set(re.findall(r'[a-z0-9]{3,}',task.lower()))-STOP
    result=[]
    for source in sources:
        if not source.chunks:
            result.append(source);continue
        chunks=source.chunks
        status='located'
        scope='page' if page else 'document_wide' if wide else 'comparison' if comparison else 'relevant_sections'
        if page and source.format=='docx':
            candidates=[]
            status='unsupported_pagination'
            limitations=['Upload a PDF to verify a physical page. Word page numbers depend on rendering, fonts and layout.']
        else:
            limitations=['Only body paragraphs and table rows are extracted. Word headers, footers, text boxes, nested tables and images are not fully represented; inspect the original or upload PDF for omitted content.'] if source.format=='docx' else []
            if source.format=='pdf' and source.coverage.get('pages_with_unsupported_content'):
                limitations.append('PDF image/annotation content is not examined; a readable text layer does not establish complete visual-page coverage.')
            candidates=[c for c in chunks if not page or c.get('page')==page]
            if page and not candidates:
                status='page_unavailable'
                limitations=['The requested PDF page is missing, has no extractable text, or was outside safe extraction limits. Upload a readable PDF page or a smaller document.']
            matched_headings=sorted({c['section'] for c in chunks if c['section'] and c['section'].lower() in task.lower()},key=len,reverse=True) if 'section' in task.lower() else []
            if matched_headings and not page:
                scope='section'
                candidates=[c for c in candidates if c['section']==matched_headings[0]]
            if wide and candidates:
                # Interleave sections across the complete indexed document, not just its prefix.
                count=len(candidates)
                order=[]
                for fraction in [0,.5,1,.25,.75]:
                    index=min(count-1,round((count-1)*fraction))
                    if index not in order:
                        order.append(index)
                order+=[i for i in range(count) if i not in order]
                candidates=[candidates[i] for i in order][batch::batches]
            elif not page:
                candidates=_comparison_order(candidates,terms) if comparison else sorted(candidates,key=lambda c:_score(c,terms),reverse=True)
                if 'section' in task.lower() and not any(_score(c,terms)>0 for c in candidates):
                    status='section_not_found'
        chosen=[];used=0;excerpt_truncated_ids=[]
        for chunk in candidates:
            cost=_cost(chunk)
            if used+cost<=budget:
                chosen.append(chunk);used+=cost
            elif not chosen and candidates:
                # Guarantee every applicable file has at least one bounded excerpt in
                # the analysis rather than silently omitting the attachment.
                overhead=len(chunk['location'])+len(chunk['section'])+80
                available=max(120,budget-overhead)
                excerpt=chunk['text'][:available]
                if excerpt:
                    bounded=dict(chunk);bounded['text']=excerpt
                    chosen.append(bounded);used+=_cost(bounded)
                    excerpt_truncated_ids.append(chunk['id'])
                break
        if len(chosen)<len(candidates):
            limitations.append(
                f"Only {len(chosen)} of {len(candidates)} relevant indexed sections were supplied for analysis; "
                "omitted sections may affect the answer."
            )
        if excerpt_truncated_ids:
            limitations.append('One or more selected sections were shortened to keep every source represented; inspect the original for those passages.')
        scope_complete=(status=='located' and not source.truncated
            and not (page and page in source.coverage.get('pages_with_unsupported_content',[]))
            and len(chosen)==len(candidates) and bool(chosen)
            and (scope in ('page','section') or (scope=='comparison' and not excerpt_truncated_ids)))
        selected_ids=[c['id'] for c in chosen]
        omitted=[c['id'] for c in chunks if c['id'] not in selected_ids]
        coverage={**source.coverage,'scope':scope,'request_status':status,'selected_ids':selected_ids,'omitted_ids':omitted,'selected_locations':[{'id':c['id'],'location':c['location'],'section':c['section'],'page':c.get('page')} for c in chosen],'fully_examined':not omitted and not source.truncated and not source.coverage.get('unsupported_content',False),'supported_content_examined':not omitted and not source.truncated and not excerpt_truncated_ids,'limitations':limitations,'provider_batches':batches,'requested_scope_complete':scope_complete,'selection_strategy':'comparison_balanced' if comparison else 'document_order' if wide else 'relevance','excerpt_truncated_ids':excerpt_truncated_ids}
        value='\n\n'.join(f"[Location: {c['location']} | Section: {c['section']}]\n{c['text']}" for c in chosen)
        if not value:value='No verifiable source content was retrieved for this request. '+' '.join(limitations)
        result.append(source.model_copy(update={'extracted_text':value,'chunks':chosen,'coverage':coverage}))
    return result
