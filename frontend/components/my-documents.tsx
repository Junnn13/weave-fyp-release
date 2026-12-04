"use client";

import { useEffect, useMemo, useState } from "react";
import { DocumentPreviewDialog, type DocumentPreviewData } from "@/components/source-attachments";
import { downloadDocument, getDocumentLibrary, type DocumentLibrary } from "@/lib/documents";
import { responseFailure } from "@/lib/errors";
import type { UploadedDocument } from "@/lib/contracts";

const typeOf = (document: UploadedDocument) => document.filename.split(".").pop()?.toLowerCase() || "unknown";
const processingLabel = (document: UploadedDocument) => {
  const status = document.processing?.status;
  if (status === "extracted") return "Extracted";
  if (status === "failed") return "Extraction failed";
  return "Accepted · not processed";
};

export function MyDocuments({ onUseDocuments, onNewTask }: { onUseDocuments: (documents: UploadedDocument[]) => void; onNewTask: () => void }) {
  const [library, setLibrary] = useState<DocumentLibrary | null>(null);
  const [loading, setLoading] = useState(true); const [error, setError] = useState("");
  const [search, setSearch] = useState(""); const [type, setType] = useState(""); const [sort, setSort] = useState("date_desc");
  const [selected, setSelected] = useState<string[]>([]); const [preview, setPreview] = useState<DocumentPreviewData | null>(null);
  const [busy, setBusy] = useState(""); const [actionError, setActionError] = useState("");
  const [refresh, setRefresh] = useState(0);
  useEffect(() => {
    let active = true; const controller = new AbortController();
    Promise.resolve().then(() => { if (active) { setLoading(true); setError(""); } });
    getDocumentLibrary().then((value) => { if (active) { setLibrary(value); setSelected((current) => current.filter((id) => value.documents.some((document) => document.id === id))); } })
      .catch((reason) => { if (active) setError(reason instanceof Error ? reason.message : "The document library could not be loaded."); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; controller.abort(); };
  }, [refresh]);
  const documents = useMemo(() => library?.documents ?? [], [library]);
  const types = useMemo(() => Array.from(new Set(documents.map(typeOf))).sort(), [documents]);
  const visible = useMemo(() => documents.filter((document) => {
    if (search && !document.filename.toLowerCase().includes(search.toLowerCase())) return false;
    if (type && typeOf(document) !== type) return false;
    return true;
  }).sort((a, b) => {
    if (sort === "date_asc") return a.created_at - b.created_at;
    if (sort === "name_asc") return a.filename.localeCompare(b.filename);
    if (sort === "name_desc") return b.filename.localeCompare(a.filename);
    return b.created_at - a.created_at;
  }), [documents, search, type, sort]);
  const selectedDocuments = documents.filter((document) => selected.includes(document.id));
  async function inspect(document: UploadedDocument) {
    setBusy(document.id); setActionError("");
    try {
      const response = await fetch(`/api/weave/documents/${encodeURIComponent(document.id)}/preview?offset=0`, { cache: "no-store", redirect: "error" });
      if (!response.ok) throw new Error((await responseFailure(response, "document preview")).message);
      const data = await response.json() as DocumentPreviewData;
      if (!Array.isArray(data.chunks) || data.chunks.length > 5 || !data.chunks.every((chunk) => typeof chunk.text === "string" && typeof chunk.location === "string")) throw new Error("The preview could not be read. Download the original instead.");
      setPreview(data);
    } catch (reason) { setActionError(reason instanceof Error ? reason.message : "The preview could not be loaded."); }
    finally { setBusy(""); }
  }
  async function download(document: UploadedDocument) {
    setBusy(document.id); setActionError("");
    try { await downloadDocument(document.id, document.filename); }
    catch (reason) { setActionError(reason instanceof Error ? reason.message : "The original file could not be downloaded."); }
    finally { setBusy(""); }
  }
  const toggle = (id: string) => setSelected((current) => current.includes(id) ? current.filter((item) => item !== id) : [...current, id]);
  return <section className="documents-library" aria-busy={loading}>
    <div className="operations-heading"><div><p className="overline">Private uploads</p><h1>My Documents</h1><p>Search, preview, download and reuse documents already stored for this browser scope.</p></div><button className="primary-button" onClick={onNewTask}>New task</button></div>
    <div className="document-legend"><span><strong>Accepted</strong> upload stored successfully</span><span><strong>Extracted</strong> readable content indexed</span><span><strong>Retrieved</strong> sections supplied for analysis</span><span><strong>Cited</strong> referenced in structured evidence</span></div>
    <div className="library-toolbar">
      <label>Search filenames<input type="search" value={search} maxLength={200} placeholder="Search documents" onChange={(event) => setSearch(event.target.value)} /></label>
      <label>File type<select value={type} onChange={(event) => setType(event.target.value)}><option value="">All types</option>{types.map((item) => <option key={item} value={item}>{item.toUpperCase()}</option>)}</select></label>
      <label>Sort<select value={sort} onChange={(event) => setSort(event.target.value)}><option value="date_desc">Newest first</option><option value="date_asc">Oldest first</option><option value="name_asc">Filename A–Z</option><option value="name_desc">Filename Z–A</option></select></label>
      <button type="button" className="secondary-button" onClick={() => setRefresh((value) => value + 1)}>Refresh</button>
      <button type="button" className="primary-button" disabled={!selectedDocuments.length} onClick={() => onUseDocuments(selectedDocuments)}>Use selected in New Task ({selectedDocuments.length})</button>
    </div>
    {error && <div className="state-card" role="alert"><h2>Document library unavailable</h2><p>{error}</p><button className="secondary-button" onClick={() => setRefresh((value) => value + 1)}>Try again</button></div>}
    {actionError && <p className="form-error" role="alert">{actionError}</p>}
    {loading ? <p role="status">Loading stored documents…</p> : !documents.length ? <div className="state-card"><h2>No stored documents for this browser scope</h2><p>Upload a document from New Task. Uploads are private to the current authenticated browser scope, expire after the retention period, and are not shared across sessions or devices.</p><button className="primary-button" onClick={onNewTask}>Open New Task</button></div>
      : !visible.length ? <div className="state-card"><h2>No matching documents</h2><p>Adjust the filename search or file-type filter. The stored files remain available in the full library.</p></div>
      : <div className="document-table-wrap"><table className="document-table"><thead><tr><th scope="col">Select</th><th scope="col">Document</th><th scope="col">Processing</th><th scope="col">Associated tasks</th><th scope="col">Uploaded / expiry</th><th scope="col">Actions</th></tr></thead><tbody>{visible.map((document) => {
        const processing = document.processing;
        return <tr key={document.id} className={selected.includes(document.id) ? "selected" : ""}>
          <td><label className="document-check"><input type="checkbox" checked={selected.includes(document.id)} onChange={() => toggle(document.id)} aria-label={`Select ${document.filename}`} /></label></td>
          <td><strong>{document.filename}</strong><small>{typeOf(document).toUpperCase()} · {(document.size_bytes / 1_000_000).toFixed(2)} MB</small></td>
          <td><span className={"processing-badge processing-" + (processing?.status ?? "accepted_not_processed")}>{processingLabel(document)}</span><small>{processing?.retrieved ? "Retrieved" : "Not retrieved"} · {processing?.cited ? "Cited" : "Not cited"}</small>{!!processing?.extraction_error_codes.length && <small>Codes: {processing.extraction_error_codes.join(", ")}</small>}</td>
          <td>{document.associated_task_count ? `${document.associated_task_count} task(s)` : "Not referenced by a retained task"}</td>
          <td><time dateTime={new Date(document.created_at * 1000).toISOString()}>{new Date(document.created_at * 1000).toLocaleString()}</time><small>Expires {new Date(document.expires_at * 1000).toLocaleString()}</small></td>
          <td><div className="document-actions"><button type="button" className="secondary-button" disabled={busy === document.id} onClick={() => void inspect(document)}>Preview</button><button type="button" className="secondary-button" disabled={busy === document.id} onClick={() => void download(document)}>Download</button><button type="button" className="kpi-link" onClick={() => onUseDocuments([document])}>Use in New Task</button></div></td>
        </tr>;
      })}</tbody></table></div>}
    {preview && <DocumentPreviewDialog value={preview} onClose={() => setPreview(null)} />}
    <p className="retention-note">Document processing states are derived from retained task records. An accepted upload is not evidence that it was extracted, retrieved or cited. Expired originals are removed from private storage; saved task results remain in history.</p>
  </section>;
}
