import { renderToStaticMarkup } from 'react-dom/server';
import { describe,it,expect } from 'vitest';
import { TaskComposer } from '@/components/task-composer';
import { buildTaskRequest } from '@/lib/api';
import { artifactError } from '@/lib/artifacts';
describe('deliverable presentation stays separate from workflow',()=>{
 it('offers the six real output choices and no email sending',()=>{
  const html=renderToStaticMarkup(<TaskComposer pending={false} connection="reachable" onSubmit={()=>{}}/>);
  for(const label of ['Output format','Auto','Word','Excel','PowerPoint','PDF','Email draft'])expect(html).toContain(label);
  expect(html).not.toContain('Send email');
 });
 it('passes format separately without rewriting the classifier task text',()=>{
  const request=buildTaskRequest({taskId:'server-assigned',taskText:'Review these terms',providedInputs:{},outputFormat:'xlsx'});
  expect(request.task_text).toBe('Review these terms');expect(request.output_format).toBe('xlsx');
 });
 it('uses controlled actionable errors without backend payloads',()=>{
  expect(artifactError('content_limit')).toContain('shorter');
  expect(artifactError('<secret>')).not.toContain('secret');
  expect(artifactError('render_interrupted')).toContain('Retry');
 });
});

import { afterEach,vi } from 'vitest';
import { proxyTask } from '@/lib/task-proxy';
describe('artifact proxy preserves the authenticated boundary',()=>{
 afterEach(()=>vi.unstubAllGlobals());
 it('forwards exact artifact paths and preserves attachment security headers',async()=>{
  const upstream=vi.fn<(url:string,init?:RequestInit)=>Promise<Response>>(async()=>new Response(new Uint8Array([37,80,68,70]),{headers:{'Content-Type':'application/pdf','Content-Disposition':'attachment; filename="weave.pdf"','X-Content-Type-Options':'nosniff','X-Weave-Response':'application-v1'}}));vi.stubGlobal('fetch',upstream);
  const response=await proxyTask(new Request('http://localhost:3000/api/weave/tasks/'+ 'a'.repeat(32)+'/artifacts/'+ 'b'.repeat(32)+'/download',{headers:{Cookie:`weave_session=${'c'.repeat(64)}; weave_task_scope=${'d'.repeat(64)}`}}),['a'.repeat(32),'artifacts','b'.repeat(32),'download']);
  expect(response.status).toBe(200);expect(response.headers.get('content-disposition')).toContain('attachment;');expect(response.headers.get('x-content-type-options')).toBe('nosniff');
  expect(new Headers(upstream.mock.calls[0]?.[1]?.headers).get('Cookie')).toContain('weave_session='+'c'.repeat(64));
 });
 it('rejects cross-origin and arbitrary file paths before contacting the backend',async()=>{
  const upstream=vi.fn();vi.stubGlobal('fetch',upstream);
  const forged=await proxyTask(new Request('http://localhost:3000/api/weave/tasks',{method:'POST',headers:{Origin:'https://evil.invalid'}}),['a'.repeat(32),'artifacts']);expect(forged.status).toBe(403);
  for(const segments of [['a'.repeat(32),'artifacts','private.pdf'],['a'.repeat(32),'artifacts','..','download'],['a'.repeat(32),'anything']])expect((await proxyTask(new Request('http://localhost:3000/api/weave/tasks'),segments)).status).toBe(404);
  expect(upstream).not.toHaveBeenCalled();
 });
});

import { readArtifactList } from '@/lib/artifacts';
it('rejects malformed export lists before they can crash the saved result',()=>{
 for(const body of [{},{artifacts:null},{artifacts:[{id:'../../private'}]}])expect(()=>readArtifactList(body)).toThrow('could not be read');
 expect(readArtifactList({artifacts:[],delivery:null}).artifacts).toEqual([]);
});
