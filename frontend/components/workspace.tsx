"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { TaskExecutionResult, TaskRequest, UploadedDocument } from "@/lib/contracts";
import { activeWeaveSession, responseFailure, APPLICATION_RESPONSE } from "@/lib/errors";
import { ApiFailure, checkBackend, executeTask } from "@/lib/api";
import { OperationalDashboard, ReviewPanel, TaskBadge, taskTime } from "@/components/operational-dashboard";
import { taskApi, type TaskPage, type TaskRecord, type TaskSummary } from "@/lib/tasks";
import { SourceAttachments } from "@/components/source-attachments";
import { TaskComposer } from "@/components/task-composer";
import { ResultWorkspace } from "@/components/result-workspace";
import { Sidebar } from "@/components/sidebar";
import { IntelligenceDashboard } from "@/components/intelligence-dashboard";
import { MyDocuments } from "@/components/my-documents";
import { PageNavigation } from "@/components/page-navigation";
import { SettingsPage } from "@/components/settings-page";
import { TaskId } from "@/components/task-id";
import type { WorkspaceView } from "@/lib/navigation";

type Connection = "checking" | "reachable" | "unreachable";
const VIEWS: WorkspaceView[] = ["overview", "history", "documents", "settings", "new", "detail"];

// Page navigation should start at the top: the previous view may have been
// scrolled deep into a saved result, which would place the new heading under
// the sticky top bar and make the sidebar lose its viewport anchoring.
function resetScrollPosition() {
  if (typeof window === "undefined") return;
  const root = document.documentElement;
  const previous = root.style.scrollBehavior;
  root.style.scrollBehavior = "auto";
  window.scrollTo({ top: 0, left: 0, behavior: "auto" });
  if (previous) root.style.scrollBehavior = previous;
  else root.style.removeProperty("scroll-behavior");
}

export function Workspace() {
  const [expired, setExpired] = useState(false);
  const [view, setView] = useState<WorkspaceView>("overview");
  const [task, setTask] = useState<TaskRecord | null>(null);
  const [detailError, setDetailError] = useState("");
  const [detailLoading, setDetailLoading] = useState(false);
  const [connection, setConnection] = useState<Connection>("checking");
  const [pending, setPending] = useState(false);
  const [result, setResult] = useState<TaskExecutionResult | null>(null);
  const [requestText, setRequestText] = useState("");
  const [pendingDocuments, setPendingDocuments] = useState<UploadedDocument[]>([]);
  const [providedInputs, setProvidedInputs] = useState<Record<string, unknown>>({});
  const [failure, setFailure] = useState<ApiFailure | null>(null);
  const [recentTasks, setRecentTasks] = useState<TaskRecord[]>([]);
  const [recentLoading, setRecentLoading] = useState(true);
  const [recentError, setRecentError] = useState("");
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const [seedDocumentIds, setSeedDocumentIds] = useState<string[]>([]);
  const [composerKey, setComposerKey] = useState(0);
  const [dashboardRefresh, setDashboardRefresh] = useState(0);
  const [submissionTaskId, setSubmissionTaskId] = useState<string | null>(null);
  const controller = useRef<AbortController | null>(null);
  const detailController = useRef<AbortController | null>(null);
  const submitStartedAt = useRef<number | null>(null);
  const submissionTaskIdRef = useRef<string | null>(null);

  const loadRecentTasks = useCallback(async () => {
    setRecentLoading(true); setRecentError("");
    try {
      const page = await taskApi<TaskPage>("?page=1&page_size=15");
      setRecentTasks(page.items);
    } catch (error) {
      setRecentError(error instanceof Error ? error.message : "Recent tasks could not be loaded.");
    } finally { setRecentLoading(false); }
  }, []);

  const rememberSubmissionTask = useCallback((id: string) => {
    submissionTaskIdRef.current = id;
    setSubmissionTaskId(id);
  }, []);

  const findSubmissionTask = useCallback(async (startedAt: number, text: string): Promise<string | null> => {
    try {
      const page = await taskApi<TaskPage>("?page=1&page_size=8");
      const match = page.items.find((item) =>
        item.task_text === text
        && item.created_at >= startedAt - 2
        && (item.status === "pending" || item.status === "running"),
      );
      return match?.id ?? null;
    } catch {
      return null;
    }
  }, []);

  // The task is created before execution starts, but the synchronous POST
  // returns only when the whole workflow finishes. Resolve the canonical ID
  // from the owner-scoped history while the request is still running so the
  // running, cancelled and failed views can show the same identifier.
  useEffect(() => {
    if (!pending || submissionTaskId || !requestText) return;
    let active = true;
    let attempts = 0;
    let timer: number | undefined;
    const poll = async () => {
      if (!active) return;
      const startedAt = submitStartedAt.current ?? (Date.now() / 1000);
      const id = await findSubmissionTask(startedAt, requestText);
      if (!active) return;
      if (id) { rememberSubmissionTask(id); return; }
      attempts += 1;
      if (attempts < 20) timer = window.setTimeout(() => void poll(), 400);
    };
    timer = window.setTimeout(() => void poll(), 200);
    return () => { active = false; if (timer !== undefined) window.clearTimeout(timer); };
  }, [pending, requestText, submissionTaskId, findSubmissionTask, rememberSubmissionTask]);

  const setViewFromLocation = useCallback(() => {
    resetScrollPosition();
    const params = new URLSearchParams(window.location.search);
    const taskId = params.get("task");
    if (taskId) { void openTask(taskId); return; }
    const requested = params.get("view") as WorkspaceView | null;
    setView(requested && VIEWS.includes(requested) && requested !== "detail" ? requested : "overview");
  }, []);

  useEffect(() => {
    let active = true;
    const expiredSession = () => setExpired(true);
    window.addEventListener("weave-auth-expired", expiredSession);
    Promise.resolve().then(() => { if (active) { void loadRecentTasks(); setViewFromLocation(); } });
    window.addEventListener("popstate", setViewFromLocation);
    checkBackend().then((reachable) => { if (active) setConnection(reachable ? "reachable" : "unreachable"); });
    return () => { active = false; window.removeEventListener("weave-auth-expired", expiredSession); window.removeEventListener("popstate", setViewFromLocation); controller.current?.abort(); detailController.current?.abort(); };
  }, [loadRecentTasks, setViewFromLocation]);

  async function submit(request: TaskRequest, inputs: Record<string, unknown>, selectedDocuments: UploadedDocument[] = []) {
    if (controller.current) return;
    const nextController = new AbortController();
    controller.current = nextController;
    submissionTaskIdRef.current = null; setSubmissionTaskId(null);
    submitStartedAt.current = Date.now() / 1000;
    setPending(true); setFailure(null); setResult(null); setTask(null); setDetailError("");
    setRequestText(request.task_text); setProvidedInputs(inputs); setPendingDocuments(selectedDocuments);
    try {
      // Establish the owner-scoped task cookie before admission so the running
      // ID lookup and the eventual saved task share one browser scope.
      try { await taskApi<TaskSummary>("/summary"); } catch { /* Execution will report the real boundary failure. */ }
      const response = await executeTask(request, fetch, nextController.signal, "/api/weave/tasks");
      if (controller.current !== nextController) return;
      rememberSubmissionTask(response.task_id);
      setResult(response); resetScrollPosition(); setView("detail");
      window.history.pushState({}, "", `?task=${response.task_id}`);
      try { setTask(await taskApi<TaskRecord>(`/${response.task_id}`)); } catch { setDetailError("The execution returned, but its saved record could not be loaded. Refresh tasks to recover it."); }
      setConnection("reachable");
      setDashboardRefresh((value) => value + 1);
      void loadRecentTasks();
    } catch (error) {
      if (controller.current !== nextController) return;
      const apiFailure = error instanceof ApiFailure ? error : new ApiFailure("server", "The request could not be completed safely.");
      setFailure(apiFailure);
      if (apiFailure.kind === "network") setConnection("unreachable");
      // The server may have admitted the task even when the browser aborted or
      // the response was lost. Recover the same canonical ID from history.
      if (!submissionTaskIdRef.current) {
        const startedAt = submitStartedAt.current ?? (Date.now() / 1000);
        void findSubmissionTask(startedAt, request.task_text).then((id) => {
          if (id) rememberSubmissionTask(id);
        });
      }
    } finally {
      if (controller.current === nextController) { controller.current = null; setPending(false); }
    }
  }

  async function openTask(id: string) {
    if (controller.current) return;
    resetScrollPosition();
    detailController.current?.abort();
    const nextDetail = new AbortController(); detailController.current = nextDetail;
    setView("detail"); setDetailLoading(true); setDetailError(""); setTask(null); setResult(null); setFailure(null); setProvidedInputs({});
    try {
      const record = await taskApi<TaskRecord>(`/${id}`, { signal: nextDetail.signal });
      if (detailController.current !== nextDetail || nextDetail.signal.aborted) return;
      setTask(record); setResult(record.result ?? null); setRequestText(record.task_text);
      window.history.replaceState({}, "", `?task=${record.id}`);
    } catch (error) {
      if (detailController.current === nextDetail && !nextDetail.signal.aborted) setDetailError(error instanceof Error ? error.message : "Task could not be loaded.");
    } finally {
      if (detailController.current === nextDetail && !nextDetail.signal.aborted) setDetailLoading(false);
    }
  }

  function navigate(next: WorkspaceView) {
    if (pending) return;
    resetScrollPosition();
    detailController.current?.abort(); setDetailLoading(false);
    setView(next); setTask(null); setResult(null); setFailure(null); setDetailError("");
    window.history.pushState({}, "", next === "overview" ? "/" : `/?view=${next}`);
  }

  function newTask() {
    if (pending) return;
    resetScrollPosition();
    detailController.current?.abort(); setDetailLoading(false);
    setView("new"); setTask(null); setDetailError(""); setSeedDocumentIds([]); setPendingDocuments([]); setComposerKey((value) => value + 1);
    window.history.pushState({}, "", "/?view=new");
    controller.current?.abort(); controller.current = null; setPending(false);
    submissionTaskIdRef.current = null; setSubmissionTaskId(null); submitStartedAt.current = null;
    setResult(null); setFailure(null); setRequestText(""); setProvidedInputs({}); setPendingDocuments([]);
  }

  function useDocuments(documents: UploadedDocument[]) {
    if (pending) return;
    resetScrollPosition();
    detailController.current?.abort(); setDetailLoading(false);
    setSeedDocumentIds(documents.map((document) => document.id)); setComposerKey((value) => value + 1);
    submissionTaskIdRef.current = null; setSubmissionTaskId(null); submitStartedAt.current = null;
    setView("new"); setTask(null); setResult(null); setFailure(null); setDetailError("");
    window.history.pushState({}, "", "/?view=new");
  }

  async function signOut() {
    try {
      const response = await fetch("/api/weave/auth/logout", { method: "POST", redirect: "manual" });
      if (response.status === 204 && response.headers.get("X-Weave-Response") === APPLICATION_RESPONSE) window.location.replace(new URL("/login", window.location.origin).href);
      else {
        const outcome = await responseFailure(response, "sign-out");
        if (outcome.kind === "authentication") window.location.replace(new URL("/login", window.location.origin).href);
        else setDetailError(outcome.message);
      }
    } catch { setDetailError("Sign-out could not connect. Check your connection and try again."); }
  }

  const activeTaskId = task?.id ?? result?.task_id ?? null;
  return (
    <main className="app-shell">
      {mobileNavOpen && <button type="button" className="sidebar-scrim" aria-label="Close navigation" onClick={() => setMobileNavOpen(false)} />}
      <Sidebar view={view} onNavigate={navigate} onNewTask={newTask} recentTasks={recentTasks} recentLoading={recentLoading} recentError={recentError} activeTaskId={activeTaskId} onOpenTask={(id) => void openTask(id)} connection={connection} mobileOpen={mobileNavOpen} onCloseMobile={() => setMobileNavOpen(false)} />
      <section className="main-area" id="workspace">
        {expired && <div className="session-recovery" role="alert">Your Weave session has expired. <a href="/login" target="_blank" rel="noopener noreferrer">Sign in again</a> in a new tab, then retry here. Your current inputs are kept in this tab.<button type="button" onClick={async () => { try { const response = await fetch("/api/weave/auth/session", { redirect: "manual" }); if (await activeWeaveSession(response)) setExpired(false); } catch { /* Keep recovery visible. */ } }}>Check sign-in</button></div>}
        <header className="topbar"><div className="mobile-brand"><button type="button" className="mobile-menu-button" aria-label="Open navigation" aria-expanded={mobileNavOpen} onClick={() => setMobileNavOpen(true)}>☰</button><span className="brand-symbol" aria-hidden="true">W</span><strong>WEAVE</strong></div><div className="top-nav"><button onClick={() => navigate("overview")} disabled={pending}>Intelligence Overview</button><button onClick={() => navigate("history")} disabled={pending}>Task History</button></div><div className="topbar-actions"><button type="button" onClick={() => void signOut()}>Sign out</button><div className={"top-status status-" + connection}><span aria-hidden="true" />{connection === "reachable" ? "Connected" : connection === "checking" ? "Checking" : "Offline"}</div><button className="mobile-new-task" type="button" disabled={pending} onClick={newTask}>New task</button></div></header>
        <div className={"content-canvas " + (view === "new" && !failure && !pending ? "is-empty" : "has-activity")} aria-live="polite" aria-busy={pending}>
          {view === "overview" && <IntelligenceDashboard onOpenTask={(id) => void openTask(id)} onNewTask={newTask} refreshKey={dashboardRefresh} />}
          {view === "history" && <OperationalDashboard history onOpen={openTask} onNewTask={newTask} />}
          {view === "documents" && <MyDocuments onUseDocuments={useDocuments} onNewTask={newTask} />}
          {view === "settings" && <SettingsPage connection={connection} onSignOut={() => void signOut()} />}
          {view === "detail" && <div className="activity-heading"><button className="secondary-button" onClick={() => navigate("history")}>Back to task history</button>{task && <button className="secondary-button" onClick={() => void openTask(task.id)}>Refresh task</button>}</div>}
          {view === "detail" && detailLoading && <p role="status">Loading saved task…</p>}
          {view === "detail" && detailError && <p role="alert">{detailError}</p>}
          {view === "detail" && task && !detailLoading && <section className="saved-task-summary"><div className="activity-heading"><TaskBadge value={task.fulfilment?.status ?? task.status} /><small>Submitted {taskTime(task.created_at)} · Updated {taskTime(task.updated_at)}</small></div><details className="original-request"><summary>Original request</summary><p>{task.task_text}</p></details>{!result && <><h1>{task.task_text}</h1><p>{task.error_summary || "Execution has not returned. Refresh to check its status."}</p></>}<p>Finished {task.finished_at ? taskTime(task.finished_at) : "Not recorded"} · Selected: {task.route?.agents.join(" → ") || "Not recorded"} · Executed: {task.operational?.executed_agents?.join(" → ") || "Not recorded"}</p>{!result && <SourceAttachments items={task.attachments} />}</section>}
          {view === "new" && !result && <div hidden={!!failure || pending}><TaskComposer key={composerKey} pending={pending} connection={connection} onSubmit={submit} initialSelection={seedDocumentIds} />{connection === "unreachable" && <button className="secondary-button" type="button" onClick={async () => { setConnection("checking"); setConnection(await checkBackend() ? "reachable" : "unreachable"); }}>Check backend connection</button>}</div>}
          {pending && <div className="state-card pending-state compact-pending" role="status"><span className="pending-orbit" aria-hidden="true" /><div><p className="overline">Workflow running</p><h1>Executing task</h1><p className="pending-request">{requestText.length > 220 ? requestText.slice(0, 220) + "…" : requestText || "Weave is processing your request."}</p><div className="pending-meta"><span>{pendingDocuments.length} document{pendingDocuments.length === 1 ? "" : "s"} selected</span><span>Selected capabilities run sequentially</span></div><div className="pending-task-id">{submissionTaskId ? <TaskId id={submissionTaskId} short /> : <span>Task ID is assigned when Weave admits the request; resolving it from this browser scope…</span>}</div>{pendingDocuments.length > 0 && <ul className="pending-documents">{pendingDocuments.map((document) => <li key={document.id}>{document.filename}</li>)}</ul>}<p>Weave is classifying the request, selecting capabilities and running the selected agents. Exact stage progress is not streamed for this synchronous workflow.</p><button type="button" className="secondary-button" onClick={() => controller.current?.abort()}>Cancel browser request</button><small>Cancellation stops this browser request. Already-running server work may continue.</small></div></div>}
          {failure && <div className={"state-card failure-state failure-" + failure.kind} role="alert"><p className="overline">Request not completed</p><h1>{failure.kind === "overloaded" ? "Weave is at capacity" : failure.kind === "validation" ? "Check the request" : failure.kind === "network" ? "Backend unavailable" : failure.kind === "cancelled" ? "Request cancelled" : failure.kind === "malformed" ? "Response could not be read" : "Workflow could not complete"}</h1><p>{failure.message}</p>{submissionTaskId ? <TaskId id={submissionTaskId} short /> : <p className="failure-task-id-note">No canonical Task ID was returned for this attempt. If the request reached Weave, check Task History before resubmitting; do not assume it was not admitted.</p>}{failure.kind === "overloaded" && <small>{failure.retryAfterSeconds ? `Try again in at least ${failure.retryAfterSeconds} second${failure.retryAfterSeconds === 1 ? "" : "s"}.` : "Wait a moment before trying again."} Weave did not resubmit the task.</small>}{failure.kind === "cancelled" && <small>This does not prove that synchronous server-side work has stopped.</small>}<button type="button" className="primary-button compact-button" onClick={() => { setFailure(null); setView("new"); }}>Return to task</button></div>}
          {!pending && !failure && result && view === "detail" && <ResultWorkspace result={result} reviewStatus={task?.review_status} fulfilment={task?.fulfilment} attachments={task?.attachments ?? []} requestText={requestText} providedInputs={providedInputs} onNewTask={newTask} />}
          {view === "detail" && task && !detailLoading && <ReviewPanel key={task.id} task={task} onChange={setTask} />}
        </div>
        <PageNavigation view={view} hidden={mobileNavOpen} />
      </section>
    </main>
  );
}
