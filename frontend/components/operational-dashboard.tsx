"use client";
import { OperationalAnalytics } from "@/components/operational-analytics";
import { useEffect, useState } from "react";
import { statusLabel, taskApi, type TaskPage, type TaskRecord, type TaskSummary } from "@/lib/tasks";
import { taskTitle } from "@/lib/task-title";
import { TaskId } from "@/components/task-id";

export function TaskBadge({value}:{value:string}) { return <span className={`task-badge task-${value}`}>{statusLabel(value)}</span>; }
export const taskTime = (value:number) => new Date(value*1000).toLocaleString();

export function OperationalDashboard({history=false,onOpen,onNewTask}:{history?:boolean;onOpen:(id:string)=>void;onNewTask:()=>void}) {
  const [data,setData] = useState<TaskPage|null>(null);
  const [summary,setSummary] = useState<TaskSummary|null>(null);
  const [search,setSearch] = useState(""); const [status,setStatus] = useState("");
  const [outcome,setOutcome] = useState("");
  const [since,setSince] = useState(""); const [until,setUntil] = useState("");
  const [page,setPage] = useState(1); const [refresh,setRefresh] = useState(0);
  const [loading,setLoading] = useState(true); const [error,setError] = useState("");
  useEffect(()=>{
    const controller = new AbortController(); let active=true;
    void Promise.resolve().then(() => { if (active) { setLoading(true); setError(""); } });
    const query = new URLSearchParams({page:String(page),page_size:history?"10":"5",search,status,since,until,outcome});
    for (const key of ["status","since","until","outcome"]) if (!query.get(key)) query.delete(key);
    // Sequential requests establish the browser scope before fetching its records.
    taskApi<TaskSummary>("/summary",{signal:controller.signal}).then(async counts=>{
      const records=await taskApi<TaskPage>(`?${query}`,{signal:controller.signal});
      if(active){setSummary(counts);setData(records);}
    }).catch(e=>{if(active)setError(e.message);}).finally(()=>{if(active)setLoading(false);});
    return ()=>{active=false;controller.abort();};
  },[page,search,status,since,until,outcome,refresh,history]);
  return <section className="operations" aria-busy={loading}>
    <div className="operations-heading"><div><p className="overline">Your workspace</p><h1>{history?"Task history":"Operational dashboard"}</h1><p>{history?"Find previous requests and continue your review.":"A clear view of your team’s administrative and compliance work."}</p></div><button className="primary-button" onClick={onNewTask}>New task</button></div>
    {!history && <OperationalAnalytics />}
    {!history && <div className="metric-grid">{[["All retained tasks",summary?.total],["Queued or running",summary?.in_progress]].map(([label,value])=><div className="metric-card" key={label}><span>{label}</span><strong>{loading?"…":error?"—":value??0}</strong></div>)}</div>}
    <div className="activity-heading"><h2>{history?"All tasks":"Recent activity"}</h2><button className="secondary-button" onClick={()=>setRefresh(v=>v+1)}>Refresh tasks</button></div>
    {history && <form className="history-filters" onSubmit={e=>e.preventDefault()}>
      <label>Search requests or Task ID<input type="search" value={search} placeholder="Search task description or paste a 32-character Task ID" maxLength={500} onChange={e=>{setSearch(e.target.value);setPage(1);}} /></label>
      <label>Execution / review state<select value={status} onChange={e=>{setStatus(e.target.value);setPage(1);}}><option value="">All statuses</option>{["pending","running","completed","failed","needs_review"].map(s=><option key={s} value={s}>{statusLabel(s)}</option>)}</select></label>
      <label>Outcome<select value={outcome} onChange={e=>{setOutcome(e.target.value);setPage(1);}}><option value="">All outcomes</option>{["completed","partial","unable_to_answer","failed","unverified"].map(s=><option key={s} value={s}>{statusLabel(s)}</option>)}</select></label>
      <label>From (UTC)<input type="date" value={since} onChange={e=>{setSince(e.target.value);setPage(1);}} /></label>
      <label>Through (UTC)<input type="date" value={until} onChange={e=>{setUntil(e.target.value);setPage(1);}} /></label>
    </form>}
    {error ? <div className="state-card" role="alert"><h2>History unavailable</h2><p>{error}</p><button className="secondary-button" onClick={()=>setRefresh(v=>v+1)}>Try again</button></div> : loading ? <p role="status" className="history-empty">Loading task records…</p> : data?.items.length ? <>
      <div className="task-table-wrap"><table className="task-table"><thead><tr><th>Request</th><th>Task ID</th><th>Status</th><th>Capabilities</th><th>Submitted</th><th>Human review</th></tr></thead><tbody>{data.items.map(task=><tr key={task.id}><td><a className="task-link" href={`?task=${task.id}`} title={task.task_text} onClick={event=>{event.preventDefault();onOpen(task.id);}}>{taskTitle(task.task_text)}</a></td><td><TaskId id={task.id} short compact /></td><td><TaskBadge value={task.fulfilment?.status ?? task.status} /></td><td>{task.route?.agents.join(" + ") || "Not selected"}</td><td><time dateTime={new Date(task.created_at*1000).toISOString()}>{taskTime(task.created_at)}</time></td><td>{statusLabel(task.review_status)}</td></tr>)}</tbody></table></div>
      {history && <div className="pagination"><span>{data.total} tasks · Page {page} of {Math.max(1,Math.ceil(data.total/data.page_size))}</span><button className="secondary-button" disabled={page===1} onClick={()=>setPage(p=>p-1)}>Previous</button><button className="secondary-button" disabled={page*data.page_size>=data.total} onClick={()=>setPage(p=>p+1)}>Next</button></div>}
    </> : <div className="history-empty"><h2>{search||status||outcome||since||until?"No matching tasks":"No tasks yet"}</h2><p>{search||status||outcome||since||until?"Adjust the filters to find a request.":"Submit your first request to begin a persistent work history."}</p></div>}
    <p className="retention-note">Controlled local prototype · History is scoped to this browser and retained for 30 days. Generated content requires human judgement. No external actions are taken.</p>
  </section>;
}

export function ReviewPanel({task,onChange}:{task:TaskRecord;onChange:(task:TaskRecord)=>void}) {
  const [note,setNote]=useState(task.review_note); const [saving,setSaving]=useState(false); const [error,setError]=useState("");
  async function save(status:"reviewed"|"revision_required") {
    setSaving(true);setError("");
    try { onChange(await taskApi<TaskRecord>(`/${task.id}/review`,{method:"PATCH",headers:{"Content-Type":"application/json"},body:JSON.stringify({status,note})})); }
    catch(e){setError(e instanceof Error?e.message:"Review could not be saved.");} finally {setSaving(false);}
  }
  const eligible=task.status !== "failed" && ["success","blocked","outside_scope"].includes(task.execution_status??"");
  return <section className="review-panel" aria-label="Human review"><div className="activity-heading"><h2>{eligible ? "Human review" : "Review unavailable"}</h2>{eligible && <TaskBadge value={task.review_status}/>}</div><p>This records an internal review decision. It does not constitute legal approval, regulatory clearance or permission to publish.</p>{eligible ? <><label htmlFor="review-note">Review note (optional)</label><textarea id="review-note" value={note} maxLength={2000} rows={3} onChange={e=>setNote(e.target.value)} disabled={saving}/><div className="review-actions"><button className="primary-button" disabled={saving || task.execution_status !== "success"} onClick={()=>save("reviewed")}>Mark reviewed for internal use</button><button className="secondary-button" disabled={saving} onClick={()=>save("revision_required")}>Requires revision</button></div>{saving&&<p role="status">Saving review…</p>}{task.reviewed_at&&<p role="status">Review saved · {taskTime(task.reviewed_at)}</p>}</> : <p>Review is available after a reviewable execution finishes. Failed tasks must be resubmitted.</p>}{error&&<p role="alert">{error}</p>}</section>;
}
