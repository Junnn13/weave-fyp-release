import { afterEach, describe, expect, it, vi } from "vitest";
import { mkdtempSync, writeFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { invalidOrigin, publicOrigin, secureRequestCookies } from "@/lib/request-boundary";
import { proxyTask } from "@/lib/task-proxy";
import { scopeHeaders } from "@/lib/upload-proxy";

const remote="https://synthetic-p41-demo.trycloudflare.com";
afterEach(()=>{delete process.env.WEAVE_PUBLIC_ORIGIN;delete process.env.WEAVE_PUBLIC_ORIGIN_FILE;vi.unstubAllGlobals();});
function request(method="GET",headers:Record<string,string>={}) {
  return new Request(remote+"/api/weave/tasks",{method,headers:{host:new URL(remote).host,...headers}});
}

describe("exact protected-tunnel origin boundary",()=>{
  it("fails closed until an operator origin is configured",()=>{
    expect(invalidOrigin(request())).toBe(true);
    process.env.WEAVE_PUBLIC_ORIGIN=remote;expect(invalidOrigin(request())).toBe(false);
  });
  it("accepts HTTPS same-origin mutations and rejects absent, foreign or downgraded origins",()=>{
    process.env.WEAVE_PUBLIC_ORIGIN=remote;
    expect(invalidOrigin(request("POST",{origin:remote}))).toBe(false);
    for(const origin of ["", "https://evil.example", remote.replace("https:","http:")])expect(invalidOrigin(request("POST",{origin}))).toBe(true);
    expect(invalidOrigin(request("DELETE",{origin:remote,"sec-fetch-site":"cross-site"}))).toBe(true);
  });
  it("rejects lookalike and alternate tunnel hosts and ignores spoofed forwarding headers",()=>{
    process.env.WEAVE_PUBLIC_ORIGIN=remote;
    for(const host of ["other.trycloudflare.com","synthetic-p41-demo.trycloudflare.com.evil.example","evil.example"]){
      expect(invalidOrigin(request("POST",{host,origin:remote,"x-forwarded-host":new URL(remote).host,"x-forwarded-proto":"https",forwarded:`host=${new URL(remote).host};proto=https`}))).toBe(true);
    }
    expect(invalidOrigin(request("POST",{origin:remote,"x-forwarded-host":"evil.example","x-forwarded-proto":"http"}))).toBe(false);
  });
  it("retains loopback behaviour without trusting a forwarded remote origin",()=>{
    expect(invalidOrigin(new Request("http://localhost:3000/api/weave/tasks",{method:"POST",headers:{host:"127.0.0.1:3000",origin:"http://127.0.0.1:3000"}}))).toBe(false);
    expect(invalidOrigin(new Request("http://localhost:3000/api/weave/tasks",{method:"POST",headers:{host:"127.0.0.1:3000",origin:remote,"x-forwarded-host":new URL(remote).host}}))).toBe(true);
  });
  it("rejects invalid operator configurations",()=>{
    for(const value of ["https://example.com","http://synthetic-p41-demo.trycloudflare.com",remote+"/",remote+"?x=1","https://user:password@synthetic-p41-demo.trycloudflare.com"]){process.env.WEAVE_PUBLIC_ORIGIN=value;expect(publicOrigin()).toBeNull();}
  });
  it("reads only the trusted server file and fails closed on missing or malformed configuration",()=>{
    const directory=mkdtempSync(join(tmpdir(),"weave-p41-origin-"));const path=join(directory,"origin.json");
    try{
      process.env.WEAVE_PUBLIC_ORIGIN_FILE=path;expect(invalidOrigin(request())).toBe(true);
      writeFileSync(path,JSON.stringify({origin:remote}));expect(invalidOrigin(request())).toBe(false);
      writeFileSync(path,"invalid JSON");expect(invalidOrigin(request())).toBe(true);
    }finally{rmSync(directory,{recursive:true});}
  });
  it("marks only trusted HTTPS cookies Secure",()=>{
    process.env.WEAVE_PUBLIC_ORIGIN=remote;
    expect(secureRequestCookies(request())).toBe(true);
    expect(secureRequestCookies(new Request("http://localhost:3000"))).toBe(false);
    expect(secureRequestCookies(request("POST"))).toBe(false);
  });
  it("preserves private cookie flags and forwards no client host, auth or forwarding headers",async()=>{
    process.env.WEAVE_PUBLIC_ORIGIN=remote;
    const headers=new Headers();headers.append("set-cookie",`weave_task_scope=${"a".repeat(64)}; Path=/; HttpOnly; SameSite=strict`);
    const fetcher=vi.fn().mockResolvedValue(new Response("{}",{status:200,headers}));vi.stubGlobal("fetch",fetcher);
    const req=request("POST",{origin:remote,cookie:`weave_upload_scope=${"b".repeat(64)}; CF_Authorization=private; unexpected=value`,"x-forwarded-host":"evil.example",authorization:"Bearer private"});
    const response=await proxyTask(req);
    expect(response.status).toBe(200);const cookie=response.headers.get("set-cookie")!;
    expect(cookie).toContain("Secure");expect(cookie).toContain("HttpOnly");expect(cookie).toContain("SameSite=strict");expect(cookie).not.toContain("Domain=");
    expect(fetcher.mock.calls[0][0]).toBe("http://127.0.0.1:8000/api/tasks");
    const forwarded=fetcher.mock.calls[0][1].headers as Headers;
    expect(forwarded.get("cookie")).toBe(`weave_upload_scope=${"b".repeat(64)}`);
    for(const name of ["host","origin","authorization","x-forwarded-host","x-forwarded-proto","forwarded"])expect(forwarded.has(name)).toBe(false);
    expect(scopeHeaders(req).has("authorization")).toBe(false);
  });
});
