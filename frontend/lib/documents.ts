import { responseFailure, GATEWAY_REJECTED } from "@/lib/errors";
import type { UploadedDocument } from "@/lib/contracts";

import { MAX_DOCUMENT_BYTES } from "@/lib/document-limits";
export { MAX_DOCUMENT_BYTES } from "@/lib/document-limits";
export const MAX_ATTACHMENTS = 20;

export function validateDocument(file: Pick<File, "name" | "size">): string | null {
  if (!/\.(pdf|docx|txt|md|csv|json)$/i.test(file.name)) return "Supported formats: PDF, DOCX, TXT, MD, CSV, JSON.";
  if (!file.size) return "Empty documents cannot be uploaded.";
  if (file.size > MAX_DOCUMENT_BYTES) return "This file exceeds the 20 MB upload limit. Choose a smaller file.";
  return null;
}

// Never display upstream bodies: an authentication gateway may return HTML or plain text.
function responseError(status: number, code?: string, pageCount?: number, pageLimit?: number): string {
  if (code === "storage_full") return "Document storage is full. Delete stored files you no longer need, then retry the upload.";
  if (code === "page_limit_exceeded") {
    const limit = Number.isInteger(pageLimit) && pageLimit! > 0 && pageLimit! <= 10_000 ? pageLimit! : 300;
    const actual = Number.isInteger(pageCount) && pageCount! > limit && pageCount! <= 1_000_000 ? pageCount! : null;
    return actual
      ? `This PDF has ${actual} pages, exceeding Weave's ${limit}-page limit. Split the document or upload only the relevant pages, then retry.`
      : `This PDF exceeds Weave's ${limit}-page limit. Upload a shorter document or a relevant section, then retry.`;
  }
  if (["docx_resource_limit", "extraction_resource_limit"].includes(code ?? "")) return "This document exceeds safe processing limits. Choose a shorter or simpler document, then try again.";
  if (code === "upload_interrupted") return "The document transfer was interrupted. Check your connection, then retry.";
  if (status === 403) return "This document request was blocked. Reopen the authorised website and sign in again before retrying.";
  if (status === 413 || code === "file_too_large") return "This file exceeds the 20 MB upload limit. Choose a smaller file.";
  if (code === "unsupported_format" || status === 415) return "Supported formats: PDF, DOCX, TXT, MD, CSV, JSON. Choose one of these formats.";
  if (status === 408 || status === 504 || status === 524 || code === "extraction_timeout") return "The upload took too long. Please retry; if it happens again, try a simpler document.";
  if (status === 429 || status >= 500) return "The document service is temporarily unavailable. Please try again shortly.";
  if (code === "invalid_pdf" || code === "corrupted_pdf") return "This PDF could not be read. Try uploading a PDF containing selectable text.";
  if (code === "ocr_required") return "This PDF has no readable text. Upload a PDF with selectable text or a DOCX; scanned documents need OCR first.";
  if (code === "encrypted_pdf") return "This PDF is password protected. Upload an unencrypted copy.";
  if (status === 404) return "This document is no longer available. Upload it again if needed.";
  if (status === 422 || status === 400) return "This file could not be processed. It may be damaged or contain unsupported content. Try opening it and exporting a new PDF or DOCX.";
  return "The upload could not be completed. Sign in again if needed, then retry. If it continues, contact the researcher.";
}

async function readResponse(response: Response): Promise<unknown> {
  const failure=await responseFailure(response,"document");
  if(["authentication","gateway","boundary","network"].includes(failure.kind))throw new Error(failure.message);
  let body;
  try { body = await response.json(); }
  catch {
    throw new Error(responseError(response.status));
  }
  if (!response.ok) {
    throw new Error(responseError(response.status, failure.code, failure.pageCount, failure.pageLimit));
  }
  return body;
}

async function documentRequest(url: string, init: RequestInit = {}): Promise<Response> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 60_000);
  try {
    const response = await fetch(url, { ...init, signal: controller.signal, redirect:"manual" });
    if(response.redirected || response.type==="opaqueredirect" || (response.status>=300 && response.status<400))throw new Error(GATEWAY_REJECTED);
    // Include body receipt within the timeout, not just the response headers.
    const body = response.status === 204 ? null : await response.arrayBuffer();
    return new Response(body, { status: response.status, headers: response.headers });
  } catch(error) {
    if(error instanceof Error && error.message===GATEWAY_REJECTED)throw error;
    if (controller.signal.aborted) throw new Error("The upload took too long. Please retry; if it happens again, try a simpler document.");
    throw new Error("The upload was interrupted. Check your private connection and try again.");
  } finally { clearTimeout(timer); }
}

export async function listDocuments(): Promise<UploadedDocument[]> {
  const body = await readResponse(await documentRequest("/api/weave/documents", { cache: "no-store" })) as { documents: UploadedDocument[] };
  if (!Array.isArray(body.documents)) throw new Error("The document list could not be read.");
  return body.documents;
}

export interface DocumentPolicy {
  supported_formats: string[];
  max_file_bytes: number;
  max_pdf_pages: number;
  max_files_per_task: number;
  max_stored_files: number;
  max_stored_bytes: number;
  retention_seconds: number;
  retention_hours: number;
  expiry_behavior: string;
  current_stored_files: number;
  current_stored_bytes: number;
}

export interface DocumentLibrary { documents: UploadedDocument[]; policy: DocumentPolicy }

export async function getDocumentLibrary(): Promise<DocumentLibrary> {
  const body = await readResponse(await documentRequest("/api/weave/documents/library", { cache: "no-store" })) as DocumentLibrary;
  if (!Array.isArray(body.documents) || !body.policy || !Array.isArray(body.policy.supported_formats)) throw new Error("The document library could not be read.");
  return body;
}

export async function downloadDocument(id: string, filename: string): Promise<void> {
  const response = await documentRequest(`/api/weave/documents/${encodeURIComponent(id)}/download`);
  if (!response.ok) await readResponse(response);
  if (!response.headers.get("content-disposition")?.startsWith("attachment;")) throw new Error("The original file could not be retrieved safely. Retry from My Documents.");
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export async function uploadDocument(file: File): Promise<UploadedDocument> {
  const error = validateDocument(file); if (error) throw new Error(error);
  const form = new FormData(); form.append("file", file);
  const saved=await readResponse(await documentRequest("/api/weave/documents", { method: "POST", body: form })) as UploadedDocument;
  if(!saved || !/^[a-f0-9]{32}$/.test(saved.id) || typeof saved.filename!=="string" || !Number.isInteger(saved.size_bytes) || saved.size_bytes<=0 || saved.size_bytes>MAX_DOCUMENT_BYTES)throw new Error(GATEWAY_REJECTED);
  return saved;
}

export async function deleteDocument(id: string): Promise<void> {
  const response = await documentRequest(`/api/weave/documents/${encodeURIComponent(id)}`, { method: "DELETE" });
  if (!response.ok) await readResponse(response);
}
