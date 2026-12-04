'use client';
import { useEffect,useState } from 'react';
import { artifactError,artifactRequest,readArtifactList,OUTPUT_FORMATS,type ArtifactList,type OutputFormat } from '@/lib/artifacts';
import { responseFailure } from '@/lib/errors';
export function Deliverables({taskId}:{taskId:string}){
 const [data,setData]=useState<ArtifactList>({artifacts:[],delivery:null});const [format,setFormat]=useState<OutputFormat>('docx');
 const [busy,setBusy]=useState(false);const [error,setError]=useState('');const [email,setEmail]=useState<{subject:string;body:string;to?:string|null;verification_notes?:string}|null>(null);const [copied,setCopied]=useState('');
 const path=`/api/weave/tasks/${taskId}/artifacts`;
 useEffect(()=>{let active=true;artifactRequest<ArtifactList>(path).then(value=>{if(active)setData(readArtifactList(value));}).catch(e=>{if(active)setError(e.message);});return()=>{active=false;};},[path]);
 async function generate(){setBusy(true);setError('');try{await artifactRequest(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({format})});setData(readArtifactList(await artifactRequest<ArtifactList>(path)));}catch(e){setError(e instanceof Error?e.message:artifactError(''));}finally{setBusy(false);}}
 async function download(id:string,name:string){setBusy(true);setError('');try{
  const response=await fetch(`${path}/${id}/download`,{cache:'no-store',redirect:'error'});
  if(!response.ok)throw new Error((await responseFailure(response,'download')).message);
  if(response.headers.get('X-Weave-Response')!=='application-v1' || !response.headers.get('content-disposition')?.startsWith('attachment;'))throw new Error('The file response was unavailable. Reopen the saved task and retry.');
  const blob=await response.blob();
  {const url=URL.createObjectURL(blob);const a=document.createElement('a');a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}
 }catch(e){setError(e instanceof Error?e.message:'The download was interrupted. Retry from the saved task.');}finally{setBusy(false);}}
 async function copy(value:string,label:string){try{await navigator.clipboard.writeText(value);setCopied(label);}catch{setError('Copy is unavailable. Select the draft text and copy it manually.');}}
 return <section className="deliverables" aria-label="Generated deliverables"><h2>Deliverables</h2><p>Files are generated from this saved result, including evidence and review notes. Retained for 24 hours; generate again from task history while the result remains available. Maximum 5 MB per file.</p>
 <div className="export-actions"><label>Export format <select value={format} onChange={e=>setFormat(e.target.value as OutputFormat)} disabled={busy}>{OUTPUT_FORMATS.map(([value,label])=><option key={value} value={value}>{label}</option>)}</select></label><button type="button" className="secondary-button" disabled={busy} onClick={generate}>{busy?'Preparing file…':'Generate file'}</button></div>
 {(error || data.delivery?.error) && <p role={data.delivery?.error==='rendering' && !error ? 'status' : 'alert'}>{error || artifactError(data.delivery!.error!)}</p>}
 {!data.artifacts.length && !busy && <p>No files are currently retained. Choose a format to generate a compatible export.</p>}
 <ul className="artifact-list">{data.artifacts.map(file=><li key={file.id}><div><strong>{file.filename}</strong><small>{file.format==='email'?'Email draft (.eml)':file.format.toUpperCase()} · {(file.size_bytes/1000).toFixed(1)} KB · expires {new Date(file.expires_at*1000).toLocaleString()}</small></div><div>{file.format==='email' && <button type="button" className="secondary-button" disabled={busy} onClick={()=>{if(file.email_draft)setEmail(file.email_draft);}}>View email draft</button>}<button type="button" className="secondary-button" disabled={busy} onClick={()=>download(file.id,file.filename)}>Download</button></div></li>)}</ul>
 {email && <div className="email-preview"><h3>Email draft · not sent</h3><p>Recipient: {email.to || 'not specified. Add a verified recipient in your email application.'}</p><label>Subject<textarea readOnly value={email.subject}/></label><button type="button" onClick={()=>copy(email.subject,'Subject')}>Copy subject</button><label>Body<textarea readOnly rows={14} value={email.body}/></label><button type="button" onClick={()=>copy(email.body,'Body')}>Copy body</button>{email.verification_notes && <details className="email-verification-notes"><summary>Evidence and legal-verification notes · not part of the send-ready email</summary><pre>{email.verification_notes}</pre></details>}<span role="status">{copied?`${copied} copied`:''}</span></div>}
 </section>;
}
