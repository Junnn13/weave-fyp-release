"use client";

import { SourceAttachments,type SourceAttachment } from "@/components/source-attachments";
import type { Fulfilment } from "@/lib/tasks";
import { Deliverables } from "@/components/deliverables";
import { useState } from "react";
import type { TaskExecutionResult } from "@/lib/contracts";
import { displayFinalOutput, parseAgentOutput } from "@/lib/agent-output";
import { AgentTimeline } from "@/components/agent-timeline";
import { Diagnostics } from "@/components/diagnostics";
import { EvidenceInspector } from "@/components/evidence-inspector";
import { ExecutionFailure } from "@/components/execution-failure";
import { MarkdownOutput } from "@/components/markdown-output";
import { PartialResults } from "@/components/partial-results";
import { RouteThread } from "@/components/route-thread";
import { StatusMark } from "@/components/status-mark";
import { TaskId } from "@/components/task-id";
import { rewriteIncidentCommunication, splitUnsafeEmail } from "@/lib/email-safety";

export function ResultWorkspace({ result, requestText = "", providedInputs, onNewTask, reviewStatus, fulfilment, attachments=[] }: {
  result: TaskExecutionResult;
  fulfilment?:Fulfilment|null;
  attachments?:SourceAttachment[];
  reviewStatus?: string;
  requestText?: string;
  providedInputs: Record<string, unknown>;
  onNewTask?: () => void;
}) {
  const outcome=fulfilment??{status:result.orchestration_status==='error'?'failed':'unverified',issues:['Fulfilment has not been verified from a saved coverage record.'],next_steps:['Review sources and unresolved information before using this result.']};
  const outcomeLabel=({completed:'Completed',partial:'Partially completed',unable_to_answer:'Unable to answer',failed:'Failed',unverified:'Fulfilment not verified'} as Record<string,string>)[outcome.status];
  const requestCheck=fulfilment?.query_fulfilment;
  const requestIssues=[...(requestCheck?.issues??[]),...(requestCheck?.contradictions??[])].filter((value):value is string=>typeof value==='string'&&value.trim().length>0);
  const requestLabel=({met:'Answer matches the requested form',partial:'Answer needs review before reliance',unmet:'Requested answer was not established',not_applicable:'No request-shape check applies',unverified:'Request coverage could not be verified'} as Record<string,string>)[requestCheck?.status??'unverified'];
  const [copied, setCopied] = useState(false);
  const [copyError, setCopyError] = useState(false);
  const finalOutput = displayFinalOutput(result.agent_results, result.final_output);
  const drafting = result.agent_results.map(parseAgentOutput).find((item) => item?.kind === "drafting");
  const draft = drafting?.kind === "drafting" ? drafting.value : null;
  const unsafeLegalTokens = (fulfilment?.query_fulfilment?.legal_specifics ?? [])
    .filter((item) => ["unresolved", "secondary", "unsupported"].includes(item.verification))
    .map((item) => item.text);
  const incidentRewrite = draft?.draft_type === "email" && finalOutput
    ? rewriteIncidentCommunication(finalOutput)
    : { text: finalOutput, rewritten: false };
  const emailSafety = draft?.draft_type === "email" && incidentRewrite.text && unsafeLegalTokens.length
    ? splitUnsafeEmail(incidentRewrite.text, unsafeLegalTokens)
    : null;
  const readerOutput = emailSafety?.safe || incidentRewrite.text || finalOutput;

  async function copyOutput() {
    if (!readerOutput) return;
    try {
      await navigator.clipboard.writeText(readerOutput);
      setCopyError(false); setCopied(true); window.setTimeout(() => setCopied(false), 1600);
    } catch { setCopyError(true); }
  }

  return <article className="result-workspace">
    <header className="result-header">
      <div className="request-summary"><span>Your request</span><p>{requestText || "Task details were submitted to Weave."}</p></div>
      {onNewTask && <button type="button" className="secondary-button new-result-task" onClick={onNewTask}>New task</button>}
    </header>

    <section className="result-hero" aria-labelledby="result-title">
      <div className="result-title-row"><div><span className={`fulfilment-badge fulfilment-${outcome.status}`}>{outcomeLabel}</span><h1 id="result-title">{draft?.title ?? (result.errors.length ? "Workflow incomplete — available findings" : "Findings and output")}</h1></div><TaskId id={result.task_id} short className="result-task-id" /></div>
      {result.human_review_required && <div className="review-banner"><span aria-hidden="true">!</span><div><strong>{reviewStatus === "reviewed" ? "Reviewed for internal use" : reviewStatus === "revision_required" ? "Revision required" : "Human review required"}</strong><p>{reviewStatus === "reviewed" ? "An internal review was recorded. This remains generated output and does not establish legal approval or regulatory clearance." : "Check legal accuracy, evidence, audience, and authority before using this output."}</p></div></div>}
      <div className="output-heading"><div><span>Reviewable output</span><small>{draft ? `${draft.draft_type} · ${draft.audience}` : "Returned workflow result"}</small></div>{finalOutput && <button type="button" className="copy-button" onClick={copyOutput}>{copied ? "Copied" : draft ? "Copy draft" : "Copy output"}</button>}</div>
      {readerOutput ? <div className="draft-paper"><MarkdownOutput content={readerOutput} /></div> : <div className="empty-output"><strong>No final deliverable was returned.</strong><p>{result.errors.length ? "The requested workflow did not complete. Any validated upstream findings are shown separately below." : "Review the workflow details and diagnostics below."}</p></div>}
      {incidentRewrite.rewritten && <p className="email-safety-note" role="note">Incident-response wording was adjusted so time-sensitive notification obligations are assessed promptly. No legal deadline is asserted.</p>}
      {emailSafety && emailSafety.removed.length > 0 && <p className="email-safety-note" role="note">Unverified legal details were withheld from the copy-ready email: {Array.from(new Set(unsafeLegalTokens)).join(", ")}. They remain in the saved result and export verification notes.</p>}
      {copyError && <p role="alert">Copy was unavailable. Select the output text to copy it manually.</p>}
    </section>

    {requestCheck && (requestCheck.status!=='met' || requestIssues.length>0) && <section className="request-check" aria-labelledby="request-check-title">
      <div className="request-check-heading"><div><p className="overline">Request check</p><h2 id="request-check-title">What this output covers</h2></div><span className={"request-check-badge status-"+requestCheck.status}>{requestLabel}</span></div>
      {requestIssues.length>0 && <ul>{requestIssues.slice(0,6).map((issue,index)=><li key={index}>{issue}</li>)}</ul>}
      {requestCheck.current_official_requested && <p>Official/regulator sources retrieved: {requestCheck.official_sources_retrieved}. This records retrieval, not manual legal verification.</p>}
      {requestCheck.stage_summary && Object.keys(requestCheck.stage_summary).length>0 && <details><summary>What each stage checked</summary><ul>{Object.entries(requestCheck.stage_summary).map(([name,value])=><li key={name}><strong>{name[0].toUpperCase()+name.slice(1)}:</strong> {value}</li>)}</ul></details>}
      <small>Derived deterministically from the saved structured evidence; this is not a legal-correctness score.</small>
    </section>}
    <PartialResults result={result} />
    <ExecutionFailure result={result}/>

    <SourceAttachments items={attachments}/>
    <section className="result-issues"><h2>Issues requiring review</h2><ul>{outcome.issues.map((issue,i)=><li key={i}>{issue}</li>)}</ul>{!outcome.issues.length&&<p>No fulfilment limitation was recorded. This does not establish correctness or professional approval.</p>}<h2>Recommended next steps</h2><ul>{outcome.next_steps.map((step,i)=><li key={i}>{step}</li>)}</ul>{result.warnings.length>0&&<p>Source and review notices are recorded. Check coverage above and the cited evidence below; exact records remain in technical details.</p>}</section>
    <section className="primary-evidence"><h2>Evidence and citations</h2><EvidenceInspector result={result} providedInputs={providedInputs}/></section>
    {/^[a-f0-9]{32}$/.test(result.task_id) && (result.orchestration_status === "success" || fulfilment?.status === "partial") && <Deliverables taskId={result.task_id} />}
    <div className="result-details">
      <details><summary><span>Advanced technical details</span><small>Execution, TRIBE classification, Router v0.4 and exact notices</small></summary><div className="detail-body"><h2>Execution status</h2><StatusMark value={result.orchestration_status}/><RouteThread result={result}/>{result.route?.agents.length?<AgentTimeline result={result}/>:null}<h2>Warnings and diagnostics</h2><Diagnostics result={result}/></div></details>
    </div>
  </article>;
}
