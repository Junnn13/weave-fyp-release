import { responseFailure } from "@/lib/errors";
import type { TaskExecutionResult, UploadedDocument } from "@/lib/contracts";
export type TaskStatus = "pending" | "running" | "completed" | "failed" | "needs_review";
export interface QueryFulfilment {requested_format:string;delivered_format:string;status:"met"|"partial"|"unmet"|"not_applicable"|"unverified";checks:{id:string;status:string;detail:string}[];issues:string[];official_sources_retrieved:number;legal_specifics:{kind:string;text:string;verification:string;sentence?:string}[];copy_ready_email_safe:boolean;contradictions:string[];stage_summary?:Record<string,string>;word_count?:number;document_only?:boolean;current_official_requested?:boolean;concise_requested?:boolean;has_draft?:boolean;}
export interface Fulfilment {status:"completed"|"partial"|"unable_to_answer"|"failed"|"unverified";issues:string[];next_steps:string[];query_fulfilment?:QueryFulfilment;}
export interface TaskRecord {
  fulfilment?:Fulfilment|null;finished_at?:number|null;operational?:{executed_agents?:string[];duration_ms?:number|null};
  id:string; task_text:string; created_at:number; updated_at:number; status:TaskStatus;
  execution_status:string|null; review_status:"unreviewed"|"reviewed"|"revision_required";
  review_note:string; reviewed_at:number|null; error_summary:string|null;
  attachments:(UploadedDocument & import("@/components/source-attachments").SourceAttachment)[];
  route:TaskExecutionResult["route"]; result?:TaskExecutionResult|null;
}
export interface TaskPage {items:TaskRecord[];total:number;page:number;page_size:number}
export interface TaskSummary {total:number;in_progress:number;completed:number;failed:number;needs_review:number}
export const statusLabel = (value:string) => ({partial:"Partially completed",unable_to_answer:"Unable to answer",unverified:"Not verified",needs_review:"Needs Review",pending:"Pending",running:"Running",completed:"Completed",failed:"Failed",unreviewed:"Generated · unreviewed",reviewed:"Reviewed for internal use",revision_required:"Revision required"}[value] ?? value);
export async function taskApi<T>(path = "", init?:RequestInit):Promise<T> {
  let response:Response;
  try {response = await fetch(`/api/weave/tasks${path}`,{...init,cache:"no-store",redirect:"manual"});}
  catch {throw new Error("Task records could not be loaded or updated. Check your connection and try again.");}
  const failure=await responseFailure(response,"task records");
  if(!response.ok || ["authentication","gateway","boundary"].includes(failure.kind))throw new Error(failure.message);
  try {return await response.json() as T;}
  catch {throw new Error("Task records could not be read. Refresh the list and try again.");}
}
