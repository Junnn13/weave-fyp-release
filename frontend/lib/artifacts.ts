import { responseFailure } from '@/lib/errors';
export type OutputFormat='auto'|'docx'|'xlsx'|'pptx'|'pdf'|'email';
export const OUTPUT_FORMATS: [OutputFormat,string][]=[['auto','Auto'],['docx','Word'],['xlsx','Excel'],['pptx','PowerPoint'],['pdf','PDF'],['email','Email draft']];
export interface Artifact {id:string;task_id:string;format:OutputFormat;filename:string;mime_type:string;size_bytes:number;sha256:string;expires_at:number;email_draft?:{subject:string;to:string|null;body:string;verification_notes?:string;sent:false};}
export interface ArtifactList {artifacts:Artifact[];delivery:{format:OutputFormat;error:string|null}|null;}
export function artifactError(code:string):string {
 const messages:Record<string,string>={
  rendering:'File generation is in progress. Refresh the saved task shortly to check for the finished file.',
  content_limit:'This result is too long or complex for a safe export. Keep the saved result and request a shorter deliverable.',
  output_limit:'The generated file exceeds the 5 MB output limit. Request a shorter deliverable.',
  unsupported_conversion:'Original-file conversion is not supported. Request an analysis or draft, then select an export format.',
  unsupported_format:'This conversion is not supported. Choose Word, Excel, PowerPoint, PDF or Email draft.',
  no_content:'No compatible completed content is available. Review the workflow outcome before exporting.',
  invalid_content:'This saved content cannot be formatted safely. Review the original result and try another task.',
  not_found:'This file is unavailable or has expired. Reopen the saved task and generate it again.',
  font_unsupported:'This PDF contains characters the available font cannot display. Choose Word to preserve the text.',
  storage_full:'Private export storage is full. Retry after existing files expire; the task result is preserved.',
 };
 return messages[code]??'The file could not be generated safely. Retry or choose another format. Your saved task is preserved.';
}
export async function artifactRequest<T>(path:string,init?:RequestInit):Promise<T>{
 let response:Response;
 try{response=await fetch(path,{...init,cache:'no-store',redirect:'error'});}catch{throw new Error('The export connection was interrupted. Retry; your saved task is preserved.');}
 if(!response.ok){const error=await responseFailure(response,'export');throw new Error(error.code && !['authentication','gateway','boundary','network'].includes(error.kind)?artifactError(error.code):error.message);}
 if(response.headers.get('X-Weave-Response')!=='application-v1' || !/^application\/json/i.test(response.headers.get('content-type')??''))throw new Error('The export response was unavailable. Check your connection and retry.');
 try{return await response.json() as T;}catch{throw new Error('The export response could not be read. Retry from the saved task.');}
}

export function readArtifactList(value:unknown):ArtifactList {
 const fail=()=>{throw new Error('The export list could not be read. Reopen the saved task and retry; your results are preserved.');};
 if(!value || typeof value!=='object')return fail();
 const candidate=value as ArtifactList;
 if(!Array.isArray(candidate.artifacts) || candidate.artifacts.length>100)return fail();
 for(const item of candidate.artifacts){
  if(!item || !/^[a-f0-9]{32}$/.test(item.id) || !/^[a-f0-9]{32}$/.test(item.task_id) || !OUTPUT_FORMATS.some(([kind])=>kind===item.format && kind!=='auto') || typeof item.filename!=='string' || item.filename.length>100 || !Number.isFinite(item.size_bytes) || item.size_bytes<=0 || item.size_bytes>5_000_000 || !Number.isFinite(item.expires_at) || !/^[a-f0-9]{64}$/.test(item.sha256))return fail();
  if(item.email_draft && (typeof item.email_draft.subject!=='string' || typeof item.email_draft.body!=='string' || item.email_draft.body.length>100_000 || (item.email_draft.verification_notes!==undefined && typeof item.email_draft.verification_notes!=='string') || item.email_draft.sent!==false))return fail();
 }
 if(candidate.delivery!=null && (typeof candidate.delivery!=='object' || typeof candidate.delivery.format!=='string' || (candidate.delivery.error!==null && typeof candidate.delivery.error!=='string')))return fail();
 return candidate;
}
