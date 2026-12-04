import { act } from 'react';
import { createRoot } from 'react-dom/client';
import { afterEach, expect, it, vi } from 'vitest';
import { NextRequest } from 'next/server';
import { uploadDocument, validateDocument } from '@/lib/documents';
import { buildTaskRequest, executeTask } from '@/lib/api';
import { taskApi } from '@/lib/tasks';
import { operationError } from '@/lib/errors';
import { invalidOrigin, publicOrigin } from '@/lib/request-boundary';
import { TaskComposer } from '@/components/task-composer';
import { proxy } from '../proxy';
Object.assign(globalThis,{IS_REACT_ACT_ENVIRONMENT:true});
const file=()=>new File(['synthetic'],'terms.docx');
const marker={'X-Weave-Response':'application-v1'};
const receipt={id:'a'.repeat(32),filename:'terms.docx',size_bytes:9};
afterEach(()=>{vi.unstubAllGlobals();delete process.env.WEAVE_PUBLIC_ORIGIN;delete process.env.WEAVE_TAILSCALE_HOSTNAME;});

it.each([
  new Response('Unauthorized',{status:401}),
  new Response('<html>private challenge</html>',{status:401,headers:{'Content-Type':'text/html'}}),
  Response.json({detail:{code:'authentication_required'}},{status:401}),
])('does not emit Weave session expiry for an unproven upstream 401 (%#)',async(response)=>{
  const expired=vi.fn();window.addEventListener('weave-auth-expired',expired);
  try {
    vi.stubGlobal('fetch',vi.fn().mockResolvedValue(response));
    await expect(uploadDocument(file())).rejects.toThrow(/gateway/i);
    expect(expired).not.toHaveBeenCalled();
  } finally {window.removeEventListener('weave-auth-expired',expired);}
});
it('emits expiry only for the application-controlled authentication contract',async()=>{
  const expired=vi.fn();window.addEventListener('weave-auth-expired',expired);
  try {
    vi.stubGlobal('fetch',vi.fn().mockResolvedValue(Response.json({detail:{code:'authentication_required'}},{status:401,headers:marker})));
    await expect(uploadDocument(file())).rejects.toThrow('Your Weave session has expired');expect(expired).toHaveBeenCalledTimes(1);
  } finally {window.removeEventListener('weave-auth-expired',expired);}
});
it('a bare status helper cannot assert session expiry',()=>{
  const expired=vi.fn();window.addEventListener('weave-auth-expired',expired);
  try {expect(operationError(401,'document')).toMatch(/gateway/i);expect(expired).not.toHaveBeenCalled();}
  finally {window.removeEventListener('weave-auth-expired',expired);}
});
it.each([new Response(null,{status:302,headers:{Location:'https://gateway.invalid/login'}}),new Response('<html>sign in</html>',{status:200,headers:{'Content-Type':'text/html'}})])('handles redirects and unexpected HTML without asserting expiry (%#)',async(response)=>{
  vi.stubGlobal('fetch',vi.fn().mockResolvedValue(response));await expect(uploadDocument(file())).rejects.toThrow(/gateway/i);
});
it('does not mistake gateway rejection for application task authentication',async()=>{
  const fetcher=vi.fn().mockResolvedValue(new Response('Unauthorized',{status:401}));
  await expect(executeTask(buildTaskRequest({taskId:'test',taskText:'Review',providedInputs:{}}),fetcher)).rejects.toMatchObject({kind:'gateway'});
});
it('history handles a gateway 401 without asserting the app session expired',async()=>{
  vi.stubGlobal('fetch',vi.fn().mockResolvedValue(new Response('Unauthorized',{status:401})));await expect(taskApi()).rejects.toThrow(/gateway/i);
});
it('Next produces explicit application provenance on an auth rejection',async()=>{
  vi.stubGlobal('fetch',vi.fn().mockResolvedValue(new Response(null,{status:401})));
  const response=await proxy(new NextRequest('http://localhost:3000/api/weave/tasks'));
  expect(response.status).toBe(401);expect(response.headers.get('X-Weave-Response')).toBe('application-v1');
});
it('permits only the exact operator-pinned Tailscale hostname',()=>{
  const origin='https://synthetic-host.synthetic-tail.ts.net';process.env.WEAVE_TAILSCALE_HOSTNAME='synthetic-host.synthetic-tail.ts.net';process.env.WEAVE_PUBLIC_ORIGIN=origin;
  expect(publicOrigin()?.origin).toBe(origin);
  const request=(host:string,source=origin)=>new Request('http://localhost:3000/api/weave/documents',{method:'POST',headers:{host,origin:source,'x-forwarded-host':'synthetic-host.synthetic-tail.ts.net','x-forwarded-proto':'https'}});
  expect(invalidOrigin(request('synthetic-host.synthetic-tail.ts.net'))).toBe(false);
  for(const host of ['another.synthetic-tail.ts.net','synthetic-host.other.ts.net','synthetic-host.synthetic-tail.ts.net.evil.example','evil.example'])expect(invalidOrigin(request(host))).toBe(true);
  expect(invalidOrigin(request('synthetic-host.synthetic-tail.ts.net','https://evil.example'))).toBe(true);
  expect(invalidOrigin(request('synthetic-host.synthetic-tail.ts.net','http://synthetic-host.synthetic-tail.ts.net'))).toBe(true);
});
it('rejects unpinned or mismatched Tailscale origins',()=>{
  process.env.WEAVE_PUBLIC_ORIGIN='https://synthetic-host.synthetic-tail.ts.net';expect(publicOrigin()).toBeNull();
  process.env.WEAVE_TAILSCALE_HOSTNAME='another.synthetic-tail.ts.net';expect(publicOrigin()).toBeNull();
});
it('accepts 6.74 MB without changing the 20 MB boundary',()=>{
  expect(validateDocument({name:'permitted.docx',size:6_740_000})).toBeNull();
  expect(validateDocument({name:'limit.docx',size:20_000_000})).toBeNull();
  expect(validateDocument({name:'over.docx',size:20_000_001})).toMatch(/20 MB/);
});
it('retries an upstream-rejected upload without refreshing or clearing the composer',async()=>{
  const expired=vi.fn();window.addEventListener('weave-auth-expired',expired);
  vi.stubGlobal('fetch',vi.fn().mockResolvedValueOnce(Response.json({documents:[]})).mockResolvedValueOnce(new Response('Unauthorized',{status:401})).mockResolvedValueOnce(Response.json(receipt,{status:201})));
  const host=document.createElement('div');document.body.append(host);const root=createRoot(host);
  try {
    await act(async()=>root.render(<TaskComposer pending={false} connection="reachable" onSubmit={()=>{}}/>));
    const composerText=host.querySelector('textarea') as HTMLTextAreaElement;
    const setter=Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,"value")!.set!;
    await act(async()=>{setter.call(composerText,"Review a compliance record.");composerText.dispatchEvent(new Event("input",{bubbles:true}));});
    const text=composerText.value;
    const input=host.querySelector('input[type=file]') as HTMLInputElement;Object.defineProperty(input,'files',{configurable:true,value:[file()]});
    await act(async()=>input.dispatchEvent(new Event('change',{bubbles:true})));
    expect(host.textContent).toMatch(/gateway/i);expect(expired).not.toHaveBeenCalled();
    await act(async()=>Array.from(host.querySelectorAll('button')).find(b=>b.textContent==='Retry upload')!.click());
    expect((host.querySelector('textarea') as HTMLTextAreaElement).value).toBe(text);expect(host.querySelector('input[type=checkbox]')).not.toBeNull();expect(expired).not.toHaveBeenCalled();
  } finally {window.removeEventListener('weave-auth-expired',expired);await act(async()=>root.unmount());host.remove();}
});

it('does not describe a gateway 401 as an incorrect application password',async()=>{
  const {default:Login}=await import('@/app/login/page');
  vi.stubGlobal('fetch',vi.fn().mockResolvedValue(new Response('Unauthorized',{status:401})));
  const host=document.createElement('div');document.body.append(host);const root=createRoot(host);
  try {
    await act(async()=>root.render(<Login/>));
    await act(async()=>host.querySelector('form')!.dispatchEvent(new Event('submit',{bubbles:true,cancelable:true})));
    expect(host.textContent).toMatch(/gateway/i);expect(host.textContent).not.toContain('password is incorrect');
  } finally {await act(async()=>root.unmount());host.remove();}
});

it('still explains an application-controlled invalid password accurately',async()=>{
  const {default:Login}=await import('@/app/login/page');
  vi.stubGlobal('fetch',vi.fn().mockResolvedValue(Response.json({detail:{code:'invalid_credentials'}},{status:401,headers:marker})));
  const host=document.createElement('div');document.body.append(host);const root=createRoot(host);
  try {await act(async()=>root.render(<Login/>));await act(async()=>host.querySelector('form')!.dispatchEvent(new Event('submit',{bubbles:true,cancelable:true})));expect(host.textContent).toContain('password is incorrect');}
  finally {await act(async()=>root.unmount());host.remove();}
});

it('distinguishes a backend outage from document processing failure',async()=>{
  vi.stubGlobal('fetch',vi.fn().mockResolvedValue(Response.json({detail:{code:'backend_unreachable'}},{status:502,headers:marker})));
  await expect(uploadDocument(file())).rejects.toThrow(/backend/i);
});
it('does not classify unavailable authentication verification as execution overload',async()=>{
  const fetcher=vi.fn().mockResolvedValue(Response.json({detail:{code:'authentication_unavailable'}},{status:503,headers:marker}));
  await expect(executeTask(buildTaskRequest({taskId:'test',taskText:'Review',providedInputs:{}}),fetcher)).rejects.toMatchObject({kind:'network'});
});
