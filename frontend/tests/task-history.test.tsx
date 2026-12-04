import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, describe, expect, it, vi } from "vitest";
import { OperationalDashboard, ReviewPanel } from "@/components/operational-dashboard";
import { taskApi, type TaskRecord } from "@/lib/tasks";
import { proxyTask } from "@/lib/task-proxy";
import { successResult } from "./fixtures";
Object.assign(globalThis,{IS_REACT_ACT_ENVIRONMENT:true});
let root:Root|undefined; let host:HTMLDivElement;
afterEach(async()=>{if(root)await act(async()=>root?.unmount());root=undefined;host?.remove();vi.unstubAllGlobals();});
async function mount(element:React.ReactNode){host=document.createElement("div");document.body.append(host);root=createRoot(host);await act(async()=>{root!.render(element);});}
async function settle(){await act(async()=>{await new Promise(r=>setTimeout(r,0));});}
const record=():TaskRecord=>({id:"a".repeat(32),task_text:"Synthetic policy briefing",created_at:1700000000,updated_at:1700000000,status:"needs_review",execution_status:"success",review_status:"unreviewed",review_note:"",reviewed_at:null,error_summary:null,attachments:[],route:successResult().route,result:successResult()});

// Analytics is a separate API. Keep legacy history scenarios scoped to their own responses.
function stubFetch(mock:typeof fetch){vi.stubGlobal('fetch',(input:RequestInfo|URL,init?:RequestInit)=>String(input).includes('/analytics')?Promise.resolve(Response.json({sample_size:0,matching_records:0,truncated:false,retention_days:30,outcomes:[],daily:[],capabilities:[],issues:[],reviews:[],duration:[],duration_sample_size:0})):mock(input,init));}

const summary={total:1,in_progress:0,completed:0,failed:0,needs_review:1};
describe("operational workspace",()=>{
  it("renders loading, stored counts and opens a saved task",async()=>{
    let release!:(r:Response)=>void;const first=new Promise<Response>(r=>release=r);
    const fetcher=vi.fn().mockReturnValueOnce(first).mockResolvedValueOnce(Response.json({items:[record()],total:1,page:1,page_size:5}));stubFetch(fetcher);
    const open=vi.fn();await mount(<OperationalDashboard onOpen={open} onNewTask={()=>{}}/>);expect(host.textContent).toContain("Loading task records");
    await act(async()=>{release(Response.json(summary));});await settle();
    expect(host.textContent).toContain("Synthetic policy briefing");expect(host.textContent).toContain("Needs Review");expect(host.querySelectorAll(".metric-card")[0].textContent).toContain("1");
    expect(host.textContent).toContain(`#${record().id.slice(0, 8)}`);
    expect(host.querySelector(".task-id-control")?.getAttribute("title")).toContain(record().id);
    expect(host.querySelector(".task-id-copy")).toBeTruthy();
    await act(async()=>{(host.querySelector(".task-link") as HTMLButtonElement).click();});expect(open).toHaveBeenCalledWith(record().id);
  });
  it("provides an empty state and new-task action",async()=>{
    stubFetch(vi.fn().mockResolvedValueOnce(Response.json({...summary,total:0})).mockResolvedValueOnce(Response.json({items:[],total:0,page:1,page_size:5})));
    const next=vi.fn();await mount(<OperationalDashboard onOpen={()=>{}} onNewTask={next}/>);await settle();expect(host.textContent).toContain("No tasks yet");
    await act(async()=>{(host.querySelector("button") as HTMLButtonElement).click();});expect(next).toHaveBeenCalled();
  });
  it("renders errors without invented counts and retries",async()=>{
    const fetcher=vi.fn().mockResolvedValue(Response.json({detail:"offline"},{status:502}));stubFetch(fetcher);
    await mount(<OperationalDashboard onOpen={()=>{}} onNewTask={()=>{}}/>);await settle();expect(host.querySelector('[role="alert"]')?.textContent).toContain("History unavailable");expect(host.querySelector(".metric-card strong")?.textContent).toBe("—");
    await act(async()=>{Array.from(host.querySelectorAll("button")).find(b=>b.textContent==="Try again")!.click();});expect(fetcher).toHaveBeenCalledTimes(2);
  });
  it("supports status/date/search filters and filtered empty states",async()=>{
    const fetcher=vi.fn().mockImplementation((url:string)=>Promise.resolve(Response.json(url.endsWith("summary")?summary:{items:[],total:0,page:1,page_size:10})));stubFetch(fetcher);
    await mount(<OperationalDashboard history onOpen={()=>{}} onNewTask={()=>{}}/>);await settle();expect(host.querySelector('input[type="search"]')).toBeTruthy();expect(host.querySelectorAll('input[type="date"]')).toHaveLength(2);
    await act(async()=>{const select=host.querySelector("select")!;select.value="failed";select.dispatchEvent(new Event("change",{bubbles:true}));});await settle();expect(fetcher.mock.calls.some(([url])=>url.includes("status=failed"))).toBe(true);expect(host.textContent).toContain("No matching tasks");
  });
  it("accepts a canonical Task ID in the history search field",async()=>{
    const fetcher=vi.fn().mockImplementation((url:string)=>Promise.resolve(Response.json(url.endsWith("summary")?summary:{items:[],total:0,page:1,page_size:10})));stubFetch(fetcher);
    await mount(<OperationalDashboard history onOpen={()=>{}} onNewTask={()=>{}}/>);await settle();
    const search=host.querySelector('input[type="search"]') as HTMLInputElement;
    const setValue=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,"value")!.set!;
    await act(async()=>{setValue.call(search,record().id);search.dispatchEvent(new Event("input",{bubbles:true}));});await settle();await settle();
    expect(fetcher.mock.calls.some(([url])=>String(url).includes(`search=${record().id}`))).toBe(true);
  });
  it("saves review decisions and reports update failures",async()=>{
    const update=vi.fn();const fetcher=vi.fn().mockResolvedValueOnce(Response.json({...record(),review_status:"reviewed",reviewed_at:1700000001})).mockResolvedValueOnce(Response.json({}, {status:500}));stubFetch(fetcher);
    await mount(<ReviewPanel task={record()} onChange={update}/>);expect(host.textContent).toContain("does not constitute legal approval");
    await act(async()=>{Array.from(host.querySelectorAll("button")).find(b=>b.textContent?.startsWith("Mark reviewed"))!.click();});await settle();expect(update).toHaveBeenCalledWith(expect.objectContaining({review_status:"reviewed"}));expect(JSON.parse(fetcher.mock.calls[0][1].body).status).toBe("reviewed");
    await act(async()=>{Array.from(host.querySelectorAll("button")).find(b=>b.textContent==="Requires revision")!.click();});await settle();expect(host.querySelector('[role="alert"]')).toBeTruthy();
  });
  it("prevents review of failed executions",async()=>{
    await mount(<ReviewPanel task={{...record(),execution_status:"error",status:"failed"}} onChange={()=>{}}/>);expect(host.querySelectorAll("button")).toHaveLength(0);expect(host.textContent).toContain("Failed tasks must be resubmitted");
  });
  it("handles invalid records and guards the proxy",async()=>{
    stubFetch(vi.fn().mockResolvedValue(Response.json({}, {status:404})));await expect(taskApi('/'+record().id)).rejects.toThrow("unavailable or has expired");
    expect((await proxyTask(new Request("http://localhost:3000/api/weave/tasks",{headers:{origin:"https://evil.example"}}))).status).toBe(403);
    expect((await proxyTask(new Request("http://localhost:3000/api/weave/tasks"),["bad-id"])).status).toBe(404);
  });
});
