export const APPLICATION_RESPONSE = 'application-v1';
export const SESSION_EXPIRED = 'Your Weave session has expired. Sign in again to continue.';
export const GATEWAY_REJECTED = 'A gateway could not pass this request to Weave. Check your private connection, reopen the configured Weave URL if needed, then retry. Your work has been kept.';
export function authenticationExpired() {
  if(typeof window !== 'undefined') window.dispatchEvent(new Event('weave-auth-expired'));
  return SESSION_EXPIRED;
}
export function operationError(status:number, operation:string):string {
  if(status===401) return GATEWAY_REJECTED;
  if(status===403) return `This ${operation} request was blocked. Reopen the authorised website and try again.`;
  if(status===404) return 'This record is unavailable or has expired. Refresh the list and select an available record.';
  if(status===422 || status===400) return 'Check the request fields and attachments, then try again.';
  if(status===429 || status>=500) return `The ${operation} service is temporarily unavailable. Try again shortly. For a task submission, check task history before retrying to avoid duplicate work.`;
  return `The ${operation} request could not be completed. Check task history before retrying a submission; other operations can be retried.`;
}
const UNSAFE_MESSAGE = /(?:\/private\/|\\|[A-Za-z]:\\|api[_-]?key|authorization|bearer\s|traceback|stack trace|raw_response|at\s+[\w.$]+\([^)]*\))/i;

export function safeErrorMessage(stage:string, code:string, message:string|undefined|null):string {
  const fallback=executionError(stage,code);
  if(!message) return fallback;
  const value=message.trim();
  if(!value || value.length>500 || UNSAFE_MESSAGE.test(value)) return fallback;
  return value;
}

export function executionError(stage:string, code=''):string {
  if(code==='document_extraction_failed') return 'No readable document content could be extracted. Attach a readable PDF, DOCX, TXT, MD, CSV or JSON file.';
  if(code==='document_retrieval_failed') return 'The documents were extracted, but relevant sections could not be assembled for analysis.';
  if(code==='document_context_preparation_failed') return 'The extracted documents could not be assembled into a safe analysis context.';
  if(code==='document_provider_authentication') return 'The configured Document reasoning provider rejected its credentials.';
  if(code==='document_provider_rate_limit') return 'The Document reasoning provider rate limit was reached. Wait briefly, then retry.';
  if(code==='document_provider_timeout') return 'The Document reasoning provider timed out. Retry the task or use smaller documents.';
  if(code==='document_provider_unavailable') return 'The Document reasoning provider is temporarily unavailable. Retry later.';
  if(code==='document_output_limit_exceeded') return 'The Document analysis response exceeded its configured output limit. Split the comparison into smaller groups and retry.';
  if(code==='document_invalid_model_response') return 'The Document reasoning provider returned malformed or unverifiable structured output. Retry or reduce the comparison scope.';
  if(code==='document_internal_error') return 'An unexpected internal error stopped Document analysis. Retry and quote the diagnostic reference if it repeats.';
  if(code==='document_failed') return 'Document analysis did not complete. Check the attachment and extracted evidence, then try again with a readable document.';
  if(code==='research_provider_authentication') return 'The configured Research provider rejected its credentials. Check the server configuration; the validated Document result is preserved.';
  if(code==='research_provider_rate_limit') return 'The Research provider rate limit was reached. Wait briefly, then retry; the validated Document result is preserved.';
  if(code==='research_provider_timeout') return 'Research did not finish because the provider timed out. Retry with a narrower question; the validated Document result is preserved.';
  if(code==='research_provider_unavailable') return 'External research could not be completed because the provider is unavailable. Retry later; the validated Document result is preserved.';
  if(code==='research_evidence_unavailable') return 'External research could not retrieve usable public evidence. Retry later or check the search provider; the validated Document result is preserved.';
  if(code==='research_output_limit_exceeded') return 'Research synthesis was cut off at the output limit before a complete structured result was available. The larger-budget recovery attempt also failed; no incomplete result is shown.';
  if(code==='research_json_parse_failed') return 'Research returned malformed JSON instead of a complete structured result. Retry; no malformed output was accepted.';
  if(code==='research_schema_validation_failed') return 'Research returned structured output that did not match the required schema. Retry with a narrower question.';
  if(code==='research_evidence_validation_failed') return 'Research returned citations that did not match the retrieved sources. Unsupported citations were rejected and were not passed to Drafting.';
  if(code==='research_partial_evidence') return 'Research retained only a validated subset of its evidence. Unsupported findings and citations were excluded; current external verification is incomplete.';
  if(code==='research_invalid_model_response') return 'Research returned structured output that could not be validated. Retry with a narrower question; no unsupported current-law claim is shown.';
  if(code==='research_context_preparation_failed') return 'Research could not assemble retrieved evidence into a safe context. Narrow the research question or reduce the supplied context.';
  if(code==='research_internal_error') return 'An unexpected internal error stopped Research. Retry and quote the diagnostic reference if it repeats.';
  if(code==='drafting_context_preparation_failed') return 'Drafting could not assemble the validated upstream evidence into a safe context. Narrow the request or reduce the attachments.';
  if(code==='drafting_provider_authentication') return 'The configured Drafting provider rejected its credentials. The validated upstream results are preserved.';
  if(code==='drafting_provider_rate_limit') return 'The Drafting provider rate limit was reached. Wait briefly, then retry; the validated upstream results are preserved.';
  if(code==='drafting_provider_timeout') return 'Drafting could not finish because the provider timed out. Retry with a shorter or narrower deliverable.';
  if(code==='drafting_provider_unavailable') return 'The Drafting provider is temporarily unavailable. Retry later; the validated upstream results are preserved.';
  if(code==='drafting_output_limit_exceeded') return 'Drafting could not finish because the model response was incomplete. Retry with a shorter deliverable or split the work into smaller sections.';
  if(code==='drafting_invalid_model_response') return 'Drafting returned output that could not be validated. Retry with a narrower request; no unsupported content is shown as a final result.';
  if(code==='drafting_internal_error') return 'An unexpected internal error stopped Drafting. Retry and quote the diagnostic reference if it repeats.';
  if(code==='output_limit_exceeded') return 'The model response was incomplete because it exceeded the configured output limit.';
  if(code==='invalid_model_response') return 'The model returned structured output that could not be validated.';
  if(code==='completion_truncated') return 'The model response was cut off before a complete structured result was produced.';
  if(code==='provider_authentication') return 'The configured model provider rejected its credentials.';
  if(code==='provider_rate_limit') return 'The model provider rate limit was reached. Wait briefly, then retry.';
  if(code==='provider_timeout') return 'The model provider timed out before returning a complete response.';
  if(code==='provider_unavailable') return 'The model provider is temporarily unavailable. Retry later.';
  if(code==='provider_error') return 'The model provider call failed before a complete response was returned.';
  if(code==='context_preparation_failure') return 'The validated upstream evidence could not be assembled into a safe drafting context.';
  if(stage==='classification') return 'Weave could not classify this request. Try again; if it repeats, simplify the request or contact the researcher.';
  if(stage==='routing') return 'Weave could not select a supported workflow. Review the request and try again.';
  if(stage==='document') return 'Document analysis did not complete. Check the attachment and extracted evidence, then try again with a readable document.';
  if(stage==='research') return 'Research did not return validated evidence. Review the available sources and try again later. The findings require human review.';
  if(stage==='drafting') return 'Drafting did not complete. Review earlier agent outcomes and resolve missing evidence before trying again.';
  if(code.includes('validation') || stage==='validation') return 'The request could not be accepted. Check the request fields and attachments, then try again.';
  return 'The workflow did not complete. Review agent outcomes and saved results before trying again.';
}

export type ResponseFailureKind = 'authentication' | 'gateway' | 'boundary' | 'network' | 'validation' | 'server';
export interface ResponseFailure {
  kind: ResponseFailureKind;
  message: string;
  code?: string;
  pageCount?: number;
  pageLimit?: number;
}

/** HTTP status alone never proves that the application's session expired. */
export async function responseFailure(response:Response, operation:string):Promise<ResponseFailure> {
  const redirected=response.redirected || response.type==='opaqueredirect' || (response.status>=300 && response.status<400);
  const json=/^application\/json(?:\s*;|$)/i.test(response.headers.get('content-type')??'');
  let code:string|undefined;
  let pageCount:number|undefined;
  let pageLimit:number|undefined;
  if(json && !redirected) {
    try {
      const body=await response.clone().json();
      if(typeof body?.detail?.code==='string')code=body.detail.code;
      if(Number.isInteger(body?.detail?.page_count))pageCount=body.detail.page_count;
      if(Number.isInteger(body?.detail?.page_limit))pageLimit=body.detail.page_limit;
    }
    catch {/* Do not expose unreadable gateway or application bodies. */}
  }
  const controlled=response.headers.get('X-Weave-Response')===APPLICATION_RESPONSE && json && !redirected;
  if(response.status===401 && controlled && code==='authentication_required')return {kind:'authentication',message:authenticationExpired(),code};
  if(response.status===403 && controlled && code==='invalid_origin')return {kind:'boundary',message:'This request was blocked because its website address or origin is not trusted. Reopen the configured private Weave URL and retry.',code};
  if(redirected || response.status===0 || response.status===401 || response.status===403 || (response.ok && !json))return {kind:'gateway',message:GATEWAY_REJECTED,code};
  if(controlled && (code==='backend_unreachable' || code==='authentication_unavailable'))return {kind:'network',message:'The Weave backend is temporarily unavailable. Try again shortly. If a task was submitted, check task history before retrying.',code};
  return {kind:response.status===400 || response.status===422?'validation':'server',message:operationError(response.status,operation),code,pageCount,pageLimit};
}

export async function activeWeaveSession(response:Response):Promise<boolean> {
  if(!response.ok || response.redirected || response.headers.get('X-Weave-Response')!==APPLICATION_RESPONSE || !/^application\/json(?:\s*;|$)/i.test(response.headers.get('content-type')??''))return false;
  try {return (await response.clone().json()).authenticated===true;}catch{return false;}
}
