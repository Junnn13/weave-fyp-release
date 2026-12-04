import { afterEach, describe, expect, it, vi } from 'vitest';
import { NextRequest } from 'next/server';
import { invalidOrigin, trustedOrigin } from '@/lib/request-boundary';
import { proxy } from '../proxy';
const remote='https://synthetic-release-origin.trycloudflare.com';
const host=new URL(remote).host;
afterEach(()=>{delete process.env.WEAVE_PUBLIC_ORIGIN;vi.unstubAllGlobals();});
function incoming(path='/',method='GET',headers:Record<string,string>={}) {
  // Next receives HTTP from cloudflared; the external Host is retained.
  return new NextRequest('http://localhost:3000'+path,{method,headers:{host,'x-forwarded-proto':'https','x-forwarded-host':host,...headers}});
}
describe('protected HTTPS document navigation after an external authentication redirect',()=>{
  it('allows the configured public root document to reach application authentication',async()=>{
    process.env.WEAVE_PUBLIC_ORIGIN=remote;
    const request=incoming('/','GET',{'sec-fetch-site':'cross-site','sec-fetch-mode':'navigate','sec-fetch-dest':'document'});
    vi.stubGlobal('fetch',vi.fn().mockResolvedValue(new Response(null,{status:401})));
    expect(trustedOrigin(request)).toBe(remote);
    expect(invalidOrigin(request)).toBe(false);
    const response=await proxy(request);
    expect(response.status).toBe(307);
    expect(response.headers.get('location')).toMatch(/\/login$/);
  });
  it('accepts the exact public HTTPS URL as well as the normalised HTTP transport URL',()=>{
    process.env.WEAVE_PUBLIC_ORIGIN=remote;
    const request=new NextRequest(remote+'/',{headers:{host,'sec-fetch-site':'cross-site','sec-fetch-mode':'navigate','sec-fetch-dest':'document'}});
    expect(trustedOrigin(request)).toBe(remote);
    expect(invalidOrigin(request)).toBe(false);
  });
  it.each(['POST','PUT','PATCH','DELETE'])('still rejects cross-site %s even with navigation-like headers',method=>{
    process.env.WEAVE_PUBLIC_ORIGIN=remote;
    expect(invalidOrigin(incoming('/',method,{origin:remote,'sec-fetch-site':'cross-site','sec-fetch-mode':'navigate','sec-fetch-dest':'document'}))).toBe(true);
  });
  it.each(['/api/weave/tasks','/api/weave/documents','/api/weave/health'])('does not exempt cross-site API requests (%s)',path=>{
    process.env.WEAVE_PUBLIC_ORIGIN=remote;
    expect(invalidOrigin(incoming(path,'GET',{'sec-fetch-site':'cross-site','sec-fetch-mode':'navigate','sec-fetch-dest':'document'}))).toBe(true);
  });
  it.each([
    {'sec-fetch-mode':'cors','sec-fetch-dest':'empty'},
    {'sec-fetch-mode':'navigate','sec-fetch-dest':'iframe'},
    {'sec-fetch-mode':'no-cors','sec-fetch-dest':'image'},
    {},
  ] as Record<string,string>[])('rejects cross-site non-document requests (%j)',headers=>{
    process.env.WEAVE_PUBLIC_ORIGIN=remote;
    expect(invalidOrigin(incoming('/','GET',{'sec-fetch-site':'cross-site',...headers}))).toBe(true);
  });
  it.each(['evil.example','other.trycloudflare.com',host+'.evil.example'])('rejects forged Host %s despite forwarding and navigation headers',forged=>{
    process.env.WEAVE_PUBLIC_ORIGIN=remote;
    expect(invalidOrigin(incoming('/','GET',{host:forged,'sec-fetch-site':'cross-site','sec-fetch-mode':'navigate','sec-fetch-dest':'document'}))).toBe(true);
  });
  it.each(['https://evil.example',remote.replace('https:','http:')])('still rejects a foreign or downgraded Origin %s',origin=>{
    process.env.WEAVE_PUBLIC_ORIGIN=remote;
    expect(invalidOrigin(incoming('/','GET',{origin,'sec-fetch-site':'cross-site','sec-fetch-mode':'navigate','sec-fetch-dest':'document'}))).toBe(true);
  });
  it('keeps exact public mutation Origin checks and ignores forged forwarding headers',()=>{
    process.env.WEAVE_PUBLIC_ORIGIN=remote;
    expect(invalidOrigin(incoming('/api/weave/tasks','POST',{origin:remote,'sec-fetch-site':'same-origin','x-forwarded-host':'evil.example','x-forwarded-proto':'http'}))).toBe(false);
    expect(invalidOrigin(incoming('/api/weave/tasks','POST',{'sec-fetch-site':'same-origin'}))).toBe(true);
  });
  it('preserves local development and rejects attempts to select the public origin using forwarded headers',()=>{
    process.env.WEAVE_PUBLIC_ORIGIN=remote;
    const local=(origin:string)=>new Request('http://localhost:3000/api/weave/tasks',{method:'POST',headers:{host:'127.0.0.1:3000',origin,'x-forwarded-host':host,'x-forwarded-proto':'https'}});
    expect(invalidOrigin(local('http://127.0.0.1:3000'))).toBe(false);
    expect(invalidOrigin(local(remote))).toBe(true);
  });
  it('fails closed for navigation until an operator public origin is configured',()=>{
    expect(invalidOrigin(incoming('/','GET',{'sec-fetch-site':'cross-site','sec-fetch-mode':'navigate','sec-fetch-dest':'document'}))).toBe(true);
  });
});
