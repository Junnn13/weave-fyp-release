import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { TaskComposer } from "@/components/task-composer";
import { EvidenceInspector } from "@/components/evidence-inspector";
import { buildTaskRequest } from "@/lib/api";
import { validateDocument, uploadDocument, deleteDocument } from "@/lib/documents";
import { boundedBody, invalidOrigin, scopeHeaders, proxyDocument } from "@/lib/upload-proxy";
import { successResult } from "./fixtures";

afterEach(() => vi.unstubAllGlobals());

describe("document browser boundary", () => {
  it("shows supported formats, limits and provider disclosure", () => {
    const html=renderToStaticMarkup(<TaskComposer pending={false} connection="reachable" onSubmit={() => {}} />);
    expect(html).toContain('type="file"');
    expect(html).toContain("20 MB per file"); expect(html).toContain("20 per task");
    expect(html).toContain("DeepSeek API"); expect(html).toContain("24 hours");
  });
  it("validates all supported types and rejects empty/large/unsupported files", () => {
    for (const ext of ["txt","md","csv","json","pdf","docx"]) expect(validateDocument({ name:`terms.${ext}`,size:10 })).toBeNull();
    expect(validateDocument({name:"empty.txt",size:0})).toMatch(/Empty/);
    expect(validateDocument({name:"large.pdf",size:20_000_001})).toMatch(/20 MB/);
    expect(validateDocument({name:"unsafe.exe",size:1})).toMatch(/Supported/);
  });
  it("sends only opaque identifiers, preserving inline data and the path prohibition", () => {
    const request=buildTaskRequest({taskId:"test",taskText:"Review attachment",providedInputs:{note:"inline"},uploadIds:["a".repeat(32)]});
    expect(request.upload_ids).toEqual(["a".repeat(32)]);
    expect(request.provided_files).toEqual([]); expect(request.provided_inputs.note).toBe("inline");
    expect(JSON.stringify(request)).not.toContain("storage_path");
  });
  it("uses multipart upload without setting a fake content type", async () => {
    const fetcher=vi.fn().mockResolvedValue(Response.json({id:"a".repeat(32),filename:"terms.txt",size_bytes:4}));
    vi.stubGlobal("fetch",fetcher);
    await uploadDocument(new File(["text"],"terms.txt",{type:"text/plain"}));
    expect(fetcher.mock.calls[0][0]).toBe("/api/weave/documents");
    const init=fetcher.mock.calls[0][1]; expect(init.body).toBeInstanceOf(FormData); expect(init.headers).toBeUndefined();
  });
  it("shows controlled backend upload failures and supports deletion", async () => {
    vi.stubGlobal("fetch",vi.fn().mockResolvedValueOnce(Response.json({detail:{code:"ocr_required",message:"OCR is unavailable"}},{status:422})).mockResolvedValueOnce(new Response(null,{status:204})));
    await expect(uploadDocument(new File(["synthetic"],"scan.pdf"))).rejects.toThrow(/OCR/);
    await expect(deleteDocument("a".repeat(32))).resolves.toBeUndefined();
  });
  it("forwards only the upload scope cookie and rejects cross-origin traffic", () => {
    const request=new Request("http://localhost/api/weave/documents",{headers:{cookie:`unrelated=private; weave_upload_scope=${"a".repeat(64)}`,origin:"http://localhost"}});
    expect(scopeHeaders(request).get("cookie")).toBe(`weave_upload_scope=${"a".repeat(64)}`);
    expect(invalidOrigin(request)).toBe(false);
    expect(invalidOrigin(new Request(request.url,{headers:{origin:"https://elsewhere.example"}}))).toBe(true);
    expect(invalidOrigin(new Request("http://localhost:3000/api/weave/documents",{headers:{host:"127.0.0.1:3000",origin:"http://127.0.0.1:3000"}}))).toBe(false);
    expect(invalidOrigin(new Request(request.url,{headers:{host:"public.example",origin:"http://public.example"}}))).toBe(true);
  });
  it("bounds actual streamed request bytes", async () => {
    const body=new ReadableStream({ start(controller) { controller.enqueue(new Uint8Array(6*1024*1024+1)); controller.close(); } });
    await expect(boundedBody(new Request("http://localhost/upload",{method:"POST",body,duplex:"half"} as RequestInit))).rejects.toThrow(/size/);
  });
  it("rejects malformed document IDs before backend access", async () => {
    const fetcher=vi.fn(); vi.stubGlobal("fetch",fetcher);
    expect((await proxyDocument(new Request("http://localhost/api/weave/documents/path",{method:"DELETE"}),"../secret")).status).toBe(404);
    expect(fetcher).not.toHaveBeenCalled();
  });
  it("displays genuine extracted text and warnings even when reasoning fails", () => {
    const result=successResult();
    result.agent_results=[{agent:"document",status:"error",output:JSON.stringify({documents_processed:1,sources:[{id:"source",filename:"terms.pdf",format:"pdf",extracted_text:"Synthetic payment term: 30 days",truncated:true}],warnings:["Some content was truncated"],extraction_errors:[],reasoning:null,reasoning_metadata:null}),error:"Document reasoning provider is unavailable",warnings:[],metadata:{},duration_ms:null}];
    const html=renderToStaticMarkup(<EvidenceInspector result={result} providedInputs={{}} />);
    expect(html).toContain("Synthetic payment term: 30 days"); expect(html).toContain("Truncated"); expect(html).toContain("Some content was truncated");
  });
});
