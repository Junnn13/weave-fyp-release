"use client";

import { FormEvent, useEffect, useId, useRef, useState } from "react";
import type { UploadedDocument } from "@/lib/contracts";
import { deleteDocument, listDocuments, uploadDocument, validateDocument, MAX_ATTACHMENTS } from "@/lib/documents";
import type { TaskRequest } from "@/lib/contracts";
import { buildTaskRequest } from "@/lib/api";

import { OUTPUT_FORMATS, type OutputFormat } from "@/lib/artifacts";
import { useSettings } from "@/components/settings-provider";

export interface ComposerProps { pending: boolean; connection: "checking" | "reachable" | "unreachable"; onSubmit: (request: TaskRequest, providedInputs: Record<string, unknown>, selectedDocuments?: UploadedDocument[]) => void; initialSelection?: string[]; }

export function validateInputs(taskText: string, rawInputs: string): { inputs?: Record<string, unknown>; error?: string } {
  const task = taskText.trim();
  if (!task) return { error: "Describe the operational request before executing it." };
  if (task.length > 50_000) return { error: "Keep the task description within 50,000 characters." };
  let parsed: unknown;
  try { parsed = JSON.parse(rawInputs || "{}"); } catch { return { error: "Provided inputs must be valid JSON." }; }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return { error: "Provided inputs must be a JSON object with named values." };
  const inputs = parsed as Record<string, unknown>;
  if (Object.keys(inputs).length > 100) return { error: "Provided inputs can contain at most 100 named values." };
  const bytes = new TextEncoder().encode(JSON.stringify({ provided_inputs: inputs, metadata: {} })).length;
  if (bytes > 5 * 1024 * 1024) return { error: "Provided inputs exceed the 5 MiB HTTP limit." };
  return { inputs };
}

export function TaskComposer({ pending, connection, onSubmit, initialSelection = [] }: ComposerProps) {
  const { settings } = useSettings();
  const [outputFormat,setOutputFormat] = useState<OutputFormat>(settings.defaultExport);
  const [formatTouched,setFormatTouched] = useState(false);
  const [taskText, setTaskText] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [documents, setDocuments] = useState<UploadedDocument[]>([]);
  const [selected, setSelected] = useState<string[]>([]);
  const [uploadStatus, setUploadStatus] = useState("");
  const [attempts,setAttempts] = useState<{id:string;file:File;status:"waiting"|"uploading"|"failed";error?:string}[]>([]);
  const [fileErrors,setFileErrors] = useState<Record<string,string>>({});
  const [dragging,setDragging] = useState(false);
  const [uploading, setUploading] = useState(false);
  const uploadLock = useRef(false);
  const fileId = useId();
  const initialSelectionRef = useRef(initialSelection);
  useEffect(() => {
    let active = true;
    listDocuments().then((items) => {
      if (!active) return;
      setDocuments(items);
      const seeded = initialSelectionRef.current.filter((id) => items.some((document) => document.id === id));
      if (seeded.length) {
        setSelected((current) => Array.from(new Set([...current, ...seeded])));
        setUploadStatus(`${seeded.length} stored document(s) selected from My Documents.`);
      }
      if (seeded.length !== initialSelectionRef.current.length) setFileErrors((current) => ({ ...current, seeded: "One or more selected documents are no longer available. Select a stored file again." }));
    }).catch((error: unknown) => {
      if (active) setUploadStatus(error instanceof Error ? error.message : "Stored documents could not be loaded. Please retry shortly.");
    });
    return () => { active = false; };
    // The composer is remounted with a new key when the seed changes.
  }, []);
  useEffect(() => {
    if (!formatTouched) setOutputFormat(settings.defaultExport);
  }, [settings.defaultExport, formatTouched]);

  async function addFiles(files: FileList | File[] | null, retryId?:string) {
    if (!files || uploadLock.current || pending) return;
    const items = Array.from(files);
    if (items.length + selected.length > MAX_ATTACHMENTS) { setUploadStatus("Select at most 20 documents for a task. Remove an attachment before adding more."); return; }
    const batch = items.map(file=>({id:crypto.randomUUID(),file,status:"waiting" as const}));
    setAttempts(current=>[...current.filter(item=>item.id!==retryId && !items.some(file=>file.name===item.file.name && file.size===item.file.size)),...batch]);
    uploadLock.current = true; setUploading(true); setError(null);setUploadStatus("");
    try {
      for (const attempt of batch) {
        setAttempts(current=>current.map(item=>item.id===attempt.id?{...item,status:"uploading",error:undefined}:item));
        try {
          const problem=validateDocument(attempt.file);
          if(problem) throw new Error(problem);
          const saved = await uploadDocument(attempt.file);
          setDocuments(current=>[...current,saved]);
          setSelected(current=>[...current,saved.id]);
          setAttempts(current=>current.filter(item=>item.id!==attempt.id));
          setUploadStatus(`${attempt.file.name} uploaded. It will be analysed only if Document is selected.`);
        } catch(error) {
          const message=error instanceof Error?error.message:"The upload was interrupted. Check your connection and try again.";
          setAttempts(current=>current.map(item=>item.id===attempt.id?{...item,status:"failed",error:message}:item));
        }
      }
    } finally { uploadLock.current=false;setUploading(false); }
  }

  async function removeStored(document: UploadedDocument) {
    if (!window.confirm(`Permanently delete stored document ${document.filename}? This cannot be undone.`)) return;
    setFileErrors(current=>({...current,[document.id]:"Deleting stored file…"}));
    try {
      await deleteDocument(document.id);
      setDocuments(items=>items.filter(item=>item.id!==document.id));
      setSelected(items=>items.filter(id=>id!==document.id));
      setFileErrors(current=>{const next={...current};delete next[document.id];return next;});
    } catch(error) {setFileErrors(current=>({...current,[document.id]:error instanceof Error?error.message:"The stored file could not be deleted. Try again shortly."}));}
  }
  const taskId = useId(); const errorId = useId();

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (uploadLock.current) return;
    // The raw JSON editor is intentionally removed from the UI. Structured
    // inputs remain part of the TaskRequest contract and buildTaskRequest;
    // the composer submits an empty object unless a future UI reintroduces it.
    const validation = validateInputs(taskText, "{}");
    if (!validation.inputs) { setError(validation.error ?? "Check the request fields."); return; }
    setError(null);
    onSubmit(buildTaskRequest({ taskId: "server-assigned", taskText, providedInputs: validation.inputs, uploadIds: selected, outputFormat }), validation.inputs, documents.filter((document) => selected.includes(document.id)));
  }

  return <section className="composer" aria-labelledby="composer-title">
    <div className="composer-heading"><span className="composer-mark" aria-hidden="true">W</span><h1 id="composer-title">What can Weave help with?</h1><p>Describe the outcome you need. Weave will select the right capabilities and return work you can review.</p></div>
    <form onSubmit={submit} noValidate>
      <label className="output-selector">Output format <select value={outputFormat} onChange={e=>{setFormatTouched(true);setOutputFormat(e.target.value as OutputFormat);}} disabled={pending}>{OUTPUT_FORMATS.map(([value,label])=><option key={value} value={value}>{label}</option>)}</select><small>Auto infers a supported format from your request, otherwise Word. Email drafts are never sent.</small></label>
      <div className="prompt-box"><label className="sr-only" htmlFor={taskId}>Operational request</label><textarea id={taskId} value={taskText} onChange={(e) => setTaskText(e.target.value)} aria-describedby={error ? errorId : undefined} aria-invalid={!!error} placeholder="Describe what you need Weave to do…" rows={6} disabled={pending} /><div className="composer-actions"><span>{taskText.length.toLocaleString()} / 50,000</span><button className="primary-button" type="submit" disabled={pending || uploading || connection !== "reachable"}>{pending ? "Executing task…" : "Execute"} <span aria-hidden="true">→</span></button></div></div>
      <p className="task-id-note">A canonical Task ID is issued when Weave admits this request. It remains visible during execution and in Task History after the workflow finishes.</p>
      <section className="document-attachments" aria-label="Document attachments">
        <label htmlFor={fileId}>Attach documents</label>
        <p>PDF, DOCX, TXT, MD, CSV, JSON · 20 MB per file · up to 20 per task · PDFs up to 300 pages. Embedded text only; no OCR.</p>
        <div className={"attachment-dropzone"+(dragging?" is-dragging":"")} role="button" tabIndex={pending || uploading?-1:0} aria-label="Drop documents here" aria-disabled={pending || uploading}
          onKeyDown={event=>{if((event.key==="Enter"||event.key===" ")&&!pending&&!uploading){event.preventDefault();document.getElementById(fileId)?.click();}}}
          onClick={()=>{if(!pending&&!uploading)document.getElementById(fileId)?.click();}}
          onDragOver={event=>{event.preventDefault();setDragging(true);}} onDragLeave={()=>setDragging(false)}
          onDrop={event=>{event.preventDefault();setDragging(false);if(connection==="reachable")void addFiles(event.dataTransfer.files);}}>
          <strong>Drop documents here</strong><span>or click to browse files</span>
        </div>
        <input className="sr-only attachment-file-input" id={fileId} type="file" multiple accept=".pdf,.docx,.txt,.md,.csv,.json" disabled={pending || uploading || connection !== "reachable"} onChange={(event) => { void addFiles(event.target.files); event.target.value = ""; }} />
        <p className="provider-disclosure">Selected extracted content may be sent to the configured DeepSeek API for reasoning. Uploads expire after 24 hours; you can delete them sooner.</p>
        {uploadStatus && <p role="status">{uploadStatus}</p>}
        {fileErrors.seeded && <p className="form-error" role="alert">{fileErrors.seeded}</p>}
        {uploading && <p role="status">Please wait for upload validation before executing.</p>}
        {attempts.length>0 && <ul className="attachment-list queued-list">{attempts.map(attempt=>{
          const state=attempt.status==="failed"?"Rejected":attempt.status==="waiting"?"Waiting to upload":"Uploading and validating";
          return <li key={attempt.id} className={"attachment-row"+(attempt.status==="failed"?" is-failed":"")}>
            <div className="attachment-file-copy">
              <span className={"file-state-badge file-state-"+attempt.status}>{state}</span>
              <strong title={attempt.file.name}>{attempt.file.name}</strong>
              <small>{(attempt.file.name.split('.').pop()||"FILE").toUpperCase()} · {(attempt.file.size/1_000_000).toFixed(2)} MB · {attempt.status==="failed"?"Not stored":"Transfer in progress"}</small>
              {attempt.error&&<p className="form-error" role="alert">{attempt.error}</p>}
            </div>
            <div className="attachment-row-actions">{attempt.status==="failed"&&<button type="button" disabled={pending||uploading} onClick={()=>void addFiles([attempt.file],attempt.id)}>Retry upload</button>}<button type="button" disabled={pending||uploading} onClick={()=>setAttempts(current=>current.filter(item=>item.id!==attempt.id))}>Remove</button></div>
          </li>;
        })}</ul>}
        {documents.length > 0 && <ul className="attachment-list stored-list">{documents.map((document) => {
          const selectedForTask=selected.includes(document.id);
          const type=(document.filename.split('.').pop()||"file").toUpperCase();
          return <li key={document.id} className={"attachment-row"+(selectedForTask?" is-selected":"")}>
            <label className="attachment-select"><input type="checkbox" checked={selectedForTask} disabled={pending || uploading} onChange={(e) => {
              if (e.target.checked && selected.length >= MAX_ATTACHMENTS) { setError("Select at most 20 documents."); return; }
              setSelected((current) => e.target.checked ? [...current, document.id] : current.filter((id) => id !== document.id));
            }} /><span className="attachment-file-copy"><span className={"file-state-badge"+(selectedForTask?" selected":"")}>{selectedForTask ? "Attached to current task" : "Stored · not attached"}</span><strong title={document.filename}>{document.filename}</strong><small>{type} · {(document.size_bytes / 1_000_000).toFixed(2)} MB · Available until {new Date(document.expires_at * 1000).toLocaleString()}</small></span></label>
            <div className="attachment-row-actions">
              {selectedForTask && <button type="button" disabled={uploading || pending} onClick={() => setSelected((current) => current.filter((id) => id !== document.id))}>Remove attachment</button>}
              <button type="button" disabled={uploading || pending || fileErrors[document.id]==="Deleting stored file…"} onClick={() => void removeStored(document)}>Delete stored file</button>
            </div>
            {fileErrors[document.id]&&<p className="form-error" role="alert">{fileErrors[document.id]}</p>}
          </li>;
        })}</ul>}
      </section>
      {error && <p className="form-error" id={errorId} role="alert">{error}</p>}
    </form>
    <div className={"connection-note status-" + connection} role="status"><span aria-hidden="true" />{connection === "checking" ? "Checking the local backend…" : connection === "reachable" ? "Local backend connected" : "Local backend unavailable"}<small>Provider readiness is determined only when a task runs.</small></div>
  </section>;
}
