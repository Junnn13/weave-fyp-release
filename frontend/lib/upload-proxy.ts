import { forwardToBackend, unavailableResponse } from "@/lib/backend-proxy";

import { invalidOrigin, secureRequestCookies } from "@/lib/request-boundary";
export { invalidOrigin } from "@/lib/request-boundary";

import { MAX_DOCUMENT_REQUEST_BYTES } from "@/lib/document-limits";
const MAX_BODY = 6 * 1024 * 1024;
export const MAX_DOCUMENT_BODY = MAX_DOCUMENT_REQUEST_BYTES;

export function scopeHeaders(request: Request): Headers {
  const headers = new Headers();
  const scopes = (request.headers.get("cookie") ?? "").split(";").map((v) => v.trim()).filter((v) => /^weave_(?:(upload|task)_scope|session)=[a-f0-9]{64}$/.test(v));
  if (scopes.length) headers.set("Cookie", scopes.join("; "));
  return headers;
}

export async function boundedBody(request: Request, maxBody = MAX_BODY): Promise<Uint8Array> {
  if (Number(request.headers.get("content-length") ?? 0) > maxBody) throw new Error("size");
  const reader = request.body?.getReader();
  if (!reader) return new Uint8Array();
  const chunks: Uint8Array[] = []; let size = 0;
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      size += value.length;
      if (size > maxBody) { await reader.cancel(); throw new Error("size"); }
      chunks.push(value);
    }
  } finally { reader.releaseLock(); }
  const result = new Uint8Array(size); let offset = 0;
  for (const chunk of chunks) { result.set(chunk, offset); offset += chunk.length; }
  return result;
}

export async function proxyDocument(request: Request, id?: string, action?: "download" | "preview"): Promise<Response> {
  if (invalidOrigin(request)) return Response.json({ detail: "Cross-origin document requests are not permitted" }, { status: 403 });
  if (id !== undefined && !/^[a-f0-9]{32}$/.test(id)) return Response.json({ detail: "Document is unavailable" }, { status: 404 });
  const headers = scopeHeaders(request);
  let body: Uint8Array | undefined;
  if (request.method === "POST") {
    const type = request.headers.get("content-type") ?? "";
    if (!type.startsWith("multipart/form-data;")) return Response.json({ detail: "Use multipart/form-data" }, { status: 422 });
    headers.set("Content-Type", type);
    try { body = await boundedBody(request, MAX_DOCUMENT_BODY); }
    catch (error) {
      const oversized = error instanceof Error && error.message === "size";
      return Response.json({ detail: { code: oversized ? "file_too_large" : "upload_interrupted", message: oversized ? "This file exceeds the 20 MB upload limit. Choose a smaller file." : "The upload was interrupted; please retry" } }, { status: oversized ? 413 : 408 });
    }
  }
  try {
    return await forwardToBackend(`/api/documents${id ? `/${id}` : ""}${action ? `/${action}` : ""}${action === "preview" ? new URL(request.url).search : ""}`, {
      method: request.method, headers, body: body as BodyInit | undefined,
    }, secureRequestCookies(request));
  } catch { return unavailableResponse(); }
}

export async function proxyDocumentLibrary(request: Request): Promise<Response> {
  if (invalidOrigin(request)) return Response.json({ detail: "Cross-origin document requests are not permitted" }, { status: 403 });
  try {
    return await forwardToBackend("/api/documents/library", { method: "GET", headers: scopeHeaders(request) }, secureRequestCookies(request));
  } catch { return unavailableResponse(); }
}
