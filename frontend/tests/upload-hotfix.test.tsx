import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, expect, it, vi } from "vitest";
import { uploadDocument, validateDocument } from "@/lib/documents";
import { proxyDocument } from "@/lib/upload-proxy";
import { TaskComposer } from "@/components/task-composer";
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
let root: Root | undefined;
let host: HTMLDivElement | undefined;
afterEach(async () => { if (root) await act(async () => root?.unmount()); root = undefined; host?.remove(); vi.unstubAllGlobals(); vi.useRealTimers(); });
const file = () => new File(["synthetic"], "terms.pdf", { type: "application/pdf" });

it.each([
  [401, "text/plain", "Unauthorized", /gateway/i],
  [401, "text/html", "<html>private token</html>", /gateway/i],
  [403, "text/html", "<html>Forbidden</html>", /gateway/i],
  [413, "text/html", "<html>Too large</html>", /20 MB/],
  [415, "text/plain", "unsupported", /Supported formats/],
  [408, "text/plain", "timeout", /too long/],
  [504, "text/html", "gateway", /too long/],
  [524, "text/html", "timeout", /too long/],
  [502, "text/html", "upstream private path", /temporarily unavailable/],
  [503, "application/json", '{"detail":{"message":"/private/server/path"}}', /temporarily unavailable/],
  [200, "text/html", "<html>challenge secret</html>", /gateway/i],
  [200, "application/json", "", /could not be completed/],
  [422, "application/json", '{"detail":{"code":"invalid_pdf","message":"raw stacktrace"}}', /could not be read/],
  [422, "application/json", '{"detail":{"code":"unsupported_format"}}', /Supported formats/],
  [422, "application/json", '{"detail":{"code":"ocr_required"}}', /selectable text/],
  [422, "application/json", '{"detail":{"code":"encrypted_pdf"}}', /unencrypted copy/],
])("safely explains status %s (%s)", async (status, type, body, pattern) => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(body, { status, headers: { "content-type": type } })));
  await expect(uploadDocument(file())).rejects.toThrow(pattern);
});
it.each(["pdf", "docx"])("accepts a valid %s receipt", async (ext) => {
  const receipt = { id: "a".repeat(32), filename: `terms.${ext}`, size_bytes: 9 };
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json(receipt, { status: 201 })));
  await expect(uploadDocument(new File(["synthetic"], `terms.${ext}`))).resolves.toEqual(receipt);
});
it("keeps the exact 20 MB boundary", () => {
  expect(validateDocument({ name: "terms.pdf", size: 20_000_000 })).toBeNull();
  expect(validateDocument({ name: "terms.pdf", size: 20_000_001 })).toMatch(/20 MB/);
});
it("explains a broken connection without exposing the network exception", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("sensitive internals")));
  await expect(uploadDocument(file())).rejects.toThrow(/interrupted/);
});
it("bounds time spent waiting for headers or body", async () => {
  vi.useFakeTimers();
  vi.stubGlobal("fetch", vi.fn().mockImplementation((_url, init) => new Promise((_resolve, reject) => {
    init.signal.addEventListener("abort", () => reject(new Error("abort")));
  })));
  const assertion = expect(uploadDocument(file())).rejects.toThrow(/too long/);
  await vi.advanceTimersByTimeAsync(60_000); await assertion;
});
it("does not misreport an interrupted multipart stream as oversized", async () => {
  const stream = new ReadableStream({ start(c) { c.error(new Error("disconnect")); } });
  const request = new Request("http://localhost/api/weave/documents", { method: "POST", headers: { "content-type": "multipart/form-data; boundary=test" }, body: stream, duplex: "half" } as RequestInit);
  const response = await proxyDocument(request);
  expect(response.status).toBe(408); expect((await response.json()).detail.code).toBe("upload_interrupted");
});
it("clears loading state and permits retry after an upstream rejection", async () => {
  const receipt = { id: "a".repeat(32), filename: "terms.pdf", size_bytes: 9, warnings: [], expires_at: 1900000000 };
  vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(Response.json({ documents: [] }))
    .mockResolvedValueOnce(new Response("Unauthorized", { status: 401 }))
    .mockResolvedValueOnce(Response.json(receipt, { status: 201 })));
  host = document.createElement("div"); document.body.append(host); root = createRoot(host);
  await act(async () => root!.render(<TaskComposer pending={false} connection="reachable" onSubmit={() => {}} />));
  const input = host.querySelector('input[type="file"]') as HTMLInputElement;
  Object.defineProperty(input, "files", { configurable: true, value: [file()] });
  await act(async () => input.dispatchEvent(new Event("change", { bubbles: true })));
  expect(host.textContent).toMatch(/gateway/i); expect(host.textContent).not.toContain("Uploading and validating"); expect(input.disabled).toBe(false);
  await act(async () => input.dispatchEvent(new Event("change", { bubbles: true })));
  expect(host.querySelector('[role="alert"]')).toBeNull(); expect(host.textContent).toContain("terms.pdf uploaded"); expect(input.disabled).toBe(false);
});
it("times out an interrupted response body even after headers arrived", async () => {
  vi.useFakeTimers();
  vi.stubGlobal("fetch", vi.fn().mockImplementation((_url, init) => Promise.resolve({
    status: 201, headers: new Headers({ "content-type": "application/json" }),
    arrayBuffer: () => new Promise((_resolve, reject) => init.signal.addEventListener("abort", () => reject(new Error("body aborted")))),
  })));
  const assertion = expect(uploadDocument(file())).rejects.toThrow(/too long/);
  await vi.advanceTimersByTimeAsync(60_000); await assertion;
});
