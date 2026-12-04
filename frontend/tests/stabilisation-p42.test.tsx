import { act } from 'react';
import { createRoot } from 'react-dom/client';
import { afterEach, expect, it, vi } from 'vitest';
import { TaskComposer } from '@/components/task-composer';
import { validateDocument } from '@/lib/documents';
import { scopeHeaders } from '@/lib/upload-proxy';
import { executeTask, buildTaskRequest } from '@/lib/api';
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
afterEach(() => vi.unstubAllGlobals());

it('forwards an opaque session cookie but no arbitrary identity headers', () => {
  const headers = scopeHeaders(new Request('http://localhost/api/weave/tasks', {headers:{cookie:`weave_session=${'a'.repeat(64)}; secret=private`,Authorization:'Bearer forged','X-User':'researcher'}}));
  expect(headers.get('cookie')).toBe(`weave_session=${'a'.repeat(64)}`);
  expect(headers.get('Authorization')).toBeNull();
});
it('accepts 20 decimal MB and rejects the next byte', () => {
  expect(validateDocument({name:'large.pdf', size:20_000_000})).toBeNull();
  expect(validateDocument({name:'large.pdf', size:20_000_001})).toContain('20 MB');
});
it('explains a gateway failure without asserting application expiry', async () => {
  const fetcher = vi.fn().mockResolvedValue(new Response('Unauthorized', {status:401}));
  await expect(executeTask(buildTaskRequest({taskId:'test', taskText:'Review',providedInputs:{}}), fetcher)).rejects.toMatchObject({kind:'gateway',message:expect.stringContaining('gateway')});
});
it('never displays upstream exception text on validation failure', async () => {
  const fetcher = vi.fn().mockResolvedValue(Response.json({detail:{message:'/private/path secret stack'}},{status:422}));
  await expect(executeTask(buildTaskRequest({taskId:'test', taskText:'Review',providedInputs:{}}),fetcher)).rejects.toThrow('Check');
});
it('continues a partial batch and retries only the failed file', async () => {
  const fetcher = vi.fn().mockResolvedValueOnce(Response.json({documents:[]}))
    .mockResolvedValueOnce(Response.json({detail:{code:'corrupted_pdf'}},{status:422}))
    .mockResolvedValueOnce(Response.json({id:'b'.repeat(32), filename:'second.txt',size_bytes:4}))
    .mockResolvedValueOnce(Response.json({id:'a'.repeat(32), filename:'first.pdf',size_bytes:4}));
  vi.stubGlobal('fetch',fetcher);
  const host = document.createElement('div'); document.body.append(host); const root=createRoot(host);
  try {
    await act(async()=>root.render(<TaskComposer pending={false} connection="reachable" onSubmit={()=>{}}/>));
    const input=host.querySelector('input[type=file]') as HTMLInputElement;
    Object.defineProperty(input,'files',{configurable:true,value:[new File(['bad'],'first.pdf'),new File(['text'],'second.txt')]});
    await act(async()=>input.dispatchEvent(new Event('change',{bubbles:true})));
    expect(host.textContent).toContain('second.txt');
    const retry=Array.from(host.querySelectorAll('button')).find(b=>b.textContent==='Retry upload');
    expect(retry).toBeDefined();
    await act(async()=>retry!.click());
    expect(host.querySelector('[role=alert]')).toBeNull();
    expect(fetcher.mock.calls.filter(([url])=>url==='/api/weave/documents')).toHaveLength(4);
    expect(host.querySelector('[aria-label="Drop documents here"]')).not.toBeNull();
  } finally {await act(async()=>root.unmount()); host.remove();}
});

it('keeps internal exception text out of failed-agent diagnostics', async () => {
  const {renderToStaticMarkup}=await import('react-dom/server');
  const {Diagnostics}=await import('@/components/diagnostics');
  const {AgentTimeline}=await import('@/components/agent-timeline');
  const {ResultWorkspace}=await import('@/components/result-workspace');
  const {successResult}=await import('./fixtures');
  const result=successResult();
  result.errors=[{stage:'classification',agent:null,code:'classification_failed',message:'/private/internal-path exception',retryable:true}];
  result.agent_results[0].error='/private/internal-path exception';
  const html=renderToStaticMarkup(<><Diagnostics result={result}/><AgentTimeline result={result}/><ResultWorkspace result={result} providedInputs={{}}/></>);
  expect(html).not.toContain('/private/internal-path');
  expect(html).toContain('try again');
});

it('preserves request text when returning from a failed submission', async () => {
  const {Workspace}=await import('@/components/workspace');
  vi.stubGlobal('fetch',vi.fn().mockImplementation((url:string,init?:RequestInit)=>Promise.resolve(Response.json(
    url.endsWith('/health')?{status:'ok'}:url.endsWith('/documents')?{documents:[]}:url.endsWith('/summary')?{total:0,in_progress:0,completed:0,failed:0,needs_review:0}:init?.method==='POST'?{detail:{code:'service_overloaded'}}:{items:[],total:0},
    {status:init?.method==='POST'?503:200}))));
  const host=document.createElement('div');document.body.append(host);const root=createRoot(host);
  try {
    await act(async()=>root.render(<Workspace/>));
    await act(async()=>Array.from(host.querySelectorAll('button')).find(b=>b.textContent?.includes('New task'))!.click());
    const composerText=host.querySelector('textarea') as HTMLTextAreaElement;
    const setter=Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,"value")!.set!;
    await act(async()=>{setter.call(composerText,"Review a compliance record.");composerText.dispatchEvent(new Event("input",{bubbles:true}));});
    const original=composerText.value;
    await act(async()=>host.querySelector('form')!.dispatchEvent(new Event('submit',{bubbles:true,cancelable:true})));
    await act(async()=>Array.from(host.querySelectorAll('button')).find(b=>b.textContent==='Return to task')!.click());
    expect((host.querySelector('textarea') as HTMLTextAreaElement).value).toBe(original);
  } finally {await act(async()=>root.unmount());host.remove();}
});

it.each([
  [507,'storage_full',/Delete stored files/],
  [422,'docx_resource_limit',/shorter or simpler/],
  [422,'extraction_resource_limit',/shorter or simpler/],
  [422,'page_limit_exceeded',/300-page limit/],
])('gives actionable recovery for document capacity errors (%s %s)',async(status,code,message)=>{
  const {uploadDocument}=await import('@/lib/documents');
  vi.stubGlobal('fetch',vi.fn().mockResolvedValue(Response.json({detail:{code}},{status:status as number})));
  await expect(uploadDocument(new File(['synthetic'],'terms.pdf'))).rejects.toThrow(message as RegExp);
});

it('uses the same exact size-limit message for browser and server rejection',async()=>{
  const {uploadDocument}=await import('@/lib/documents');
  vi.stubGlobal('fetch',vi.fn().mockResolvedValue(Response.json({detail:{code:'file_too_large'}},{status:413})));
  await expect(uploadDocument(new File(['synthetic'],'terms.pdf'))).rejects.toMatchObject({message:validateDocument({name:'terms.pdf',size:20_000_001})});
});

it('shows the actual page count and configured limit when the backend supplies them', async () => {
  const {uploadDocument} = await import('@/lib/documents');
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(Response.json({detail:{code:'page_limit_exceeded',page_count:302,page_limit:300}},{status:422})));
  await expect(uploadDocument(new File(['synthetic'],'long.pdf'))).rejects.toThrow(/302 pages.*300-page limit/);
});
