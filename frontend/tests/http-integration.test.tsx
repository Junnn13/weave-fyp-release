import { request as httpRequest } from "node:http";
import { scryptSync } from "node:crypto";
import { spawn, type ChildProcess } from "node:child_process";
import { createServer } from "node:net";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { ResultWorkspace } from "@/components/result-workspace";
import type { TaskExecutionResult, TaskRequest } from "@/lib/contracts";

// Node fetch overwrites Sec-Fetch-Mode with "cors". Use actual HTTP bytes for navigation fixtures.
async function navigationRequest(url:string,headers:Record<string,string>,method="GET",body?:string):Promise<Response> {
  return await new Promise((resolve,reject)=>{
    const request=httpRequest(url,{method,headers},response=>{
      const chunks:Buffer[]=[];response.on("data",chunk=>chunks.push(chunk));response.on("end",()=>{
        const resultHeaders=new Headers();
        for(const [name,value] of Object.entries(response.headers)) if(value) resultHeaders.set(name,Array.isArray(value)?value.join(","):value);
        resolve(new Response(Buffer.concat(chunks).toString("utf8"),{status:response.statusCode,headers:resultHeaders}));
      });
    });
    request.on("error",reject);request.setTimeout(10000,()=>request.destroy(new Error("HTTP navigation fixture timed out")));request.end(body);
  });
}

async function freePort(): Promise<number> {
  return await new Promise((resolve, reject) => {
    const server = createServer();
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const address = server.address();
      if (!address || typeof address === "string") return reject(new Error("No test port"));
      server.close(() => resolve(address.port));
    });
  });
}

async function waitFor(url: string, process: ChildProcess, timeoutMs = 20_000): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (process.exitCode !== null) throw new Error(`Server exited early with ${process.exitCode}`);
    try { if ((await fetch(url)).ok) return; } catch { /* startup */ }
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  throw new Error(`Timed out waiting for ${url}`);
}

async function stop(process: ChildProcess | undefined): Promise<void> {
  if (!process || process.exitCode !== null) return;
  process.kill("SIGTERM");
  await Promise.race([
    new Promise<void>((resolve) => process.once("exit", () => resolve())),
    new Promise<void>((resolve) => setTimeout(resolve, 3_000)),
  ]);
  if (process.exitCode === null) process.kill("SIGKILL");
}

function request(taskText: string, taskId = "http-success"): TaskRequest {
  return {
    task_id: taskId,
    task_text: taskText,
    execution_mode: "executable_now",
    provided_inputs: { matter_reference: "SYNTHETIC-HTTP-001" },
    provided_files: [],
    metadata: { source: "http-integration-test" },
  };
}

describe.sequential("real loopback HTTP path with deterministic AI fixture", () => {
  let backend: ChildProcess;
  let frontend: ChildProcess;
  let backendPort: number;
  let frontendPort: number;
  let origin: string;
  let documentRoot: string;
  let sessionCookie = "";
  const publicOrigin="https://synthetic-origin-hotfix.trycloudflare.com";
  function sessionFetch(url:string, init:RequestInit={}) {
    const headers=new Headers(init.headers);headers.set("Cookie",[sessionCookie,headers.get("Cookie")].filter(Boolean).join("; "));
    return fetch(url,{...init,headers});
  }

  beforeAll(async () => {
    backendPort = await freePort();
    frontendPort = await freePort();
    documentRoot = mkdtempSync(join(tmpdir(), "weave-upload-http-test-"));
    backend = spawn("../.venv/bin/python", ["-m", "uvicorn", "integration.mock_backend:app", "--host", "127.0.0.1", "--port", String(backendPort)], {
      cwd: process.cwd(), stdio: "ignore", env: { ...process.env, PYTHONDONTWRITEBYTECODE: "1", WEAVE_PASSWORD_HASH: `scrypt$${"01".repeat(16)}$${scryptSync("synthetic-http-password-only",Buffer.from("01".repeat(16),"hex"),64,{N:131072,r:8,p:1,maxmem:256*1024*1024}).toString("hex")}`, WEAVE_DOCUMENT_ROOT: documentRoot, WEAVE_TASK_DB: join(documentRoot, "tasks.sqlite3") },
    });
    await waitFor(`http://127.0.0.1:${backendPort}/health`, backend);
    frontend = spawn("./node_modules/.bin/next", ["start", "--hostname", "127.0.0.1", "--port", String(frontendPort)], {
      cwd: process.cwd(), stdio: "ignore",
      env: { ...process.env, WEAVE_PUBLIC_ORIGIN: publicOrigin, WEAVE_BACKEND_URL: `http://127.0.0.1:${backendPort}`, NEXT_TELEMETRY_DISABLED: "1" },
    });
    origin = `http://127.0.0.1:${frontendPort}`;
    await waitFor(origin, frontend);
    expect((await fetch(`${origin}/api/weave/tasks`)).status).toBe(401);
    const login=await fetch(`${origin}/api/weave/auth/login`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({password:"synthetic-http-password-only"})});
    expect(login.status).toBe(200);
    expect(login.headers.get("X-Weave-Response")).toBe("application-v1");
    sessionCookie=login.headers.getSetCookie().find(cookie=>cookie.startsWith("weave_session="))!.split(";")[0];
  }, 30_000);

  afterAll(async () => { await stop(frontend); await stop(backend); if (documentRoot) rmSync(documentRoot, { recursive: true, force: true }); }, 10_000);

  it("serves the page and reaches FastAPI health through the Next proxy", async () => {
    const page = await sessionFetch(origin);
    expect(page.status).toBe(200);
    expect(await page.text()).toContain("Intelligence Overview");
    const health = await sessionFetch(`${origin}/api/weave/health`);
    expect(health.status).toBe(200);
    expect(await health.json()).toEqual({ status: "ok" });
  });

  it("accepts only public root document navigation from another site, while preserving authentication", async () => {
    const headers={Host:new URL(publicOrigin).host,"X-Forwarded-Host":new URL(publicOrigin).host,"X-Forwarded-Proto":"https","Sec-Fetch-Site":"cross-site","Sec-Fetch-Mode":"navigate","Sec-Fetch-Dest":"document"};
    const page=await navigationRequest(origin,headers);
    expect(page.status).toBe(307);
    const login=new URL(page.headers.get("location")!,publicOrigin);
    expect(login.origin).toBe(publicOrigin);expect(login.pathname).toBe("/login");
    const loggedIn=await navigationRequest(origin,{...headers,Cookie:sessionCookie});
    expect(loggedIn.status).toBe(200);
    for(const path of ["/api/weave/tasks","/api/weave/documents"]) {
      expect((await navigationRequest(origin+path,{...headers,Cookie:sessionCookie})).status).toBe(403);
    }
    expect((await navigationRequest(origin,{...headers,Host:"forged.example"})).status).toBe(403);
    expect((await navigationRequest(origin,{...headers,Origin:"https://foreign.example"})).status).toBe(403);
    expect((await navigationRequest(origin+"/api/weave/auth/login",{...headers,Origin:publicOrigin,"Content-Type":"application/json"},"POST",JSON.stringify({password:"invalid"}))).status).toBe(403);
  });

  it("accepts the browser loopback Origin when Next normalises its internal URL", async () => {
    const form = '--origin-test\r\nContent-Disposition: form-data; name="file"; filename="terms.txt"\r\nContent-Type: text/plain\r\n\r\nsynthetic text\r\n--origin-test--\r\n';
    const response = await sessionFetch(`${origin}/api/weave/documents`, {
      method: "POST", headers: { Origin: origin, "Content-Type": "multipart/form-data; boundary=origin-test" }, body: form,
    });
    // Upload/storage are real; only this suite's workflow provider is a fixture.
    expect(response.status).toBe(201);
    const uploaded = await response.json();
    expect(uploaded.filename).toBe("terms.txt");
    const cookie = response.headers.get("set-cookie")!.split(";")[0];
    expect(cookie).toMatch(/^weave_upload_scope=[a-f0-9]{64}$/);
    const listed = await sessionFetch(`${origin}/api/weave/documents`, { headers: { Cookie: cookie } });
    expect((await listed.json()).documents.map((doc: { id: string }) => doc.id)).toContain(uploaded.id);
    const deleted = await sessionFetch(`${origin}/api/weave/documents/${uploaded.id}`, { method: "DELETE", headers: { Cookie: cookie } });
    expect(deleted.status).toBe(204);
    const rejected = await sessionFetch(`${origin}/api/weave/documents`, {
      method: "POST", headers: { Origin: "https://untrusted.example", "Content-Type": "multipart/form-data; boundary=origin-test" }, body: form,
    });
    expect(rejected.status).toBe(403);
  });

  it("preserves an exact 20 MB multipart upload through Next Proxy", async () => {
    const body=Buffer.concat([Buffer.from('--capacity-test\r\nContent-Disposition: form-data; name="file"; filename="exact-limit.txt"\r\nContent-Type: text/plain\r\n\r\n'),Buffer.alloc(20_000_000,120),Buffer.from('\r\n--capacity-test--\r\n')]);
    const response=await sessionFetch(`${origin}/api/weave/documents`,{method:"POST",body,headers:{"Content-Type":"multipart/form-data; boundary=capacity-test"}});
    expect(response.status).toBe(201);
    const receipt=await response.json();expect(receipt.size_bytes).toBe(20_000_000);
    const cookie=response.headers.getSetCookie().find(value=>value.startsWith("weave_upload_scope="))!.split(";")[0];
    expect((await sessionFetch(`${origin}/api/weave/documents/${receipt.id}`,{method:"DELETE",headers:{Cookie:cookie}})).status).toBe(204);
  },60_000);

  it("carries the exact payload through both HTTP layers and renders the typed result", async () => {
    const response = await sessionFetch(`${origin}/api/weave/execute`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(request("Prepare a synthetic compliance review.")),
    });
    expect(response.status).toBe(200);
    const result = await response.json() as TaskExecutionResult;
    expect(result.task_id).toBe("http-success");
    expect(result.classification?.information_dependency).toBe("hybrid");
    expect(result.route?.agents).toEqual(["document", "research", "drafting"]);
    expect(result.agent_results.map((item) => item.status)).toEqual(["success", "success", "success"]);
    expect(result.agent_results.every((item) => String(item.metadata.worker_thread).startsWith("weave-workflow"))).toBe(true);
    expect(result.final_output).toContain("SYNTHETIC-HTTP-001");
    const html = renderToStaticMarkup(<ResultWorkspace result={result} requestText="Prepare a synthetic compliance review." providedInputs={{ matter_reference: "SYNTHETIC-HTTP-001" }} />);
    expect(html).toContain("Synthetic compliance review");
    expect(html).toContain("Review matter SYNTHETIC-HTTP-001 before approval");
    expect(html).toContain("web:synthetic-guidance");
    expect(html.indexOf("Document")).toBeLessThan(html.indexOf("Research"));
  });

  it("preserves HTTP 200 typed ERROR and HTTP 422 validation", async () => {
    const typedError = await sessionFetch(`${origin}/api/weave/execute`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(request("[ERROR] Synthetic controlled failure.", "http-error")),
    });
    expect(typedError.status).toBe(200);
    const errorResult = await typedError.json() as TaskExecutionResult;
    expect(errorResult.orchestration_status).toBe("error");
    const html = renderToStaticMarkup(<ResultWorkspace result={errorResult} requestText="Synthetic failure" providedInputs={{}} />);
    expect(html).toContain("Weave could not select a supported workflow");
    expect(html).not.toContain("status-success");

    const invalid = await sessionFetch(`${origin}/api/weave/execute`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...request("valid"), task_text: " " }),
    });
    expect(invalid.status).toBe(422);
    expect(JSON.stringify(await invalid.json())).not.toContain("input");
  });

  it("surfaces actual runtime overload through both HTTP layers without retrying", async () => {
    const slow = sessionFetch(`${origin}/api/weave/execute`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(request("[SLOW] Hold the single test worker.", "http-slow")),
    });
    await new Promise((resolve) => setTimeout(resolve, 150));
    const overloaded = await sessionFetch(`${origin}/api/weave/execute`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(request("Second admission must fail.", "http-overload")),
    });
    expect(overloaded.status).toBe(503);
    expect(overloaded.headers.get("retry-after")).toBe("1");
    expect(await overloaded.json()).toEqual({ detail: { code: "service_overloaded", message: "Workflow execution capacity is temporarily unavailable" } });
    expect((await slow).status).toBe(200);
  });

  it("returns a generic disconnected-backend response with no internal detail", async () => {
    await stop(backend);
    const response = await sessionFetch(`${origin}/api/weave/health`);
    expect(response.status).toBe(502);
    const text = await response.text();
    expect(text).toContain("backend_unreachable");
    expect(text).not.toContain("/home/");
    expect(text).not.toContain("Traceback");
  });
});
