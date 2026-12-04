import { act } from 'react';
import { createRoot } from 'react-dom/client';
import { expect,it,vi } from 'vitest';
import { Workspace } from '@/components/workspace';
import { successResult } from './fixtures';
Object.assign(globalThis,{IS_REACT_ACT_ENVIRONMENT:true});
it('presents findings before asking the user to record a human review',async()=>{
 const id='a'.repeat(32);window.history.replaceState({},'',`/?task=${id}`);const host=document.createElement('div');document.body.append(host);const root=createRoot(host);
 vi.stubGlobal('fetch',vi.fn(async(input:string|URL|Request)=>{
  const url=String(input);
  const body=url.includes('/analytics')?{sample_size:0,matching_records:0,truncated:false,retention_days:30,outcomes:[],daily:[],capabilities:[],issues:[],reviews:[],duration:[],duration_sample_size:0}:url.endsWith('/artifacts')?{artifacts:[],delivery:null}:url.includes(id)?{id,task_text:'Synthetic review',status:'needs_review',execution_status:'success',review_status:'unreviewed',review_note:'',created_at:1,updated_at:2,attachments:[],result:successResult({task_id:id}),fulfilment:{status:'partial',issues:['Evidence needs review'],next_steps:['Check sources']}}:url.endsWith('/summary')?{total:0}:url.includes('/tasks')?{items:[],total:0,page:1,page_size:5}:{status:'ok'};
  return Response.json(body,{headers:{'X-Weave-Response':'application-v1'}});
 }));
 try{
  await act(async()=>{root.render(<Workspace/>);});await act(async()=>{await new Promise(resolve=>setTimeout(resolve,30));});
  const result=host.querySelector('.result-workspace');const review=host.querySelector('.review-panel');expect(result).toBeTruthy();expect(review).toBeTruthy();expect(!!(result!.compareDocumentPosition(review!)&Node.DOCUMENT_POSITION_FOLLOWING)).toBe(true);
 }finally{await act(async()=>root.unmount());host.remove();vi.unstubAllGlobals();window.history.replaceState({},'','/');}
});
