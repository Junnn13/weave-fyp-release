"use client";

import type { TaskRecord } from "@/lib/tasks";
import { statusLabel } from "@/lib/tasks";
import { taskTitle } from "@/lib/task-title";
import { useSettings } from "@/components/settings-provider";
import type { WorkspaceView } from "@/lib/navigation";
import { TaskId } from "@/components/task-id";

export function Sidebar({
  view, onNavigate, onNewTask, recentTasks, recentLoading, recentError, activeTaskId, onOpenTask,
  connection, mobileOpen, onCloseMobile,
}: {
  view: WorkspaceView;
  onNavigate: (view: WorkspaceView) => void;
  onNewTask: () => void;
  recentTasks: TaskRecord[];
  recentLoading: boolean;
  recentError: string;
  activeTaskId?: string | null;
  onOpenTask: (id: string) => void;
  connection: "checking" | "reachable" | "unreachable";
  mobileOpen: boolean;
  onCloseMobile: () => void;
}) {
  const { settings } = useSettings();
  const recent = recentTasks.slice(0, settings.recentCount);
  const navigate = (next: WorkspaceView) => { onNavigate(next); onCloseMobile(); };
  return (
    <aside className={"sidebar" + (mobileOpen ? " is-open" : "")} aria-label="Workspace navigation">
      <div className="sidebar-brand-row">
        <div className="brand"><span className="brand-symbol" aria-hidden="true">W</span><strong>WEAVE</strong></div>
        <button type="button" className="sidebar-close" aria-label="Close navigation" onClick={onCloseMobile}>×</button>
      </div>
      <button className="new-task-button" type="button" onClick={() => { onNewTask(); onCloseMobile(); }}><span aria-hidden="true">＋</span> New task</button>
      <nav aria-label="Primary navigation">
        <span className="nav-label">Workspace</span>
        <button className={"nav-item " + (view === "overview" ? "active" : "")} aria-current={view === "overview" ? "page" : undefined} onClick={() => navigate("overview")}><span aria-hidden="true">◇</span> Intelligence Overview</button>
        <button className={"nav-item " + (view === "history" ? "active" : "")} aria-current={view === "history" ? "page" : undefined} onClick={() => navigate("history")}><span aria-hidden="true">◷</span> Task History</button>
        <button className={"nav-item " + (view === "documents" ? "active" : "")} aria-current={view === "documents" ? "page" : undefined} onClick={() => navigate("documents")}><span aria-hidden="true">▤</span> My Documents</button>
      </nav>
      <div className="sidebar-recent" aria-label="Recent tasks">
        <div className="sidebar-recent-heading"><span className="nav-label">Recent tasks</span><small>{recent.length}/{settings.recentCount}</small></div>
        {recentLoading ? <p className="sidebar-note" role="status">Loading recent tasks…</p>
          : recentError ? <p className="sidebar-note sidebar-error" role="alert">{recentError}</p>
          : recent.length ? <ul>{recent.map((task) => {
              const outcome = task.fulfilment?.status ?? task.status;
              return <li key={task.id} className="recent-task-row">
                <button type="button" className={"recent-task " + (task.id === activeTaskId ? "active" : "")} aria-current={task.id === activeTaskId ? "page" : undefined} title={task.task_text} onClick={() => { onOpenTask(task.id); onCloseMobile(); }}>
                  <span className={"recent-dot task-" + outcome} aria-hidden="true" />
                  <span className="recent-copy"><strong>{taskTitle(task.task_text)}</strong><small>{statusLabel(outcome)}</small></span>
                </button>
                <TaskId id={task.id} short compact className="recent-task-id" />
              </li>;
            })}</ul>
          : <p className="sidebar-note">No saved tasks yet.</p>}
        <button type="button" className="view-all-tasks" onClick={() => navigate("history")}>View all tasks <span aria-hidden="true">→</span></button>
      </div>
      <div className="sidebar-bottom">
        <button className={"nav-item " + (view === "settings" ? "active" : "")} aria-current={view === "settings" ? "page" : undefined} onClick={() => navigate("settings")}><span aria-hidden="true">⚙</span> Settings</button>
        <div className={"sidebar-status status-" + connection} role="status"><span aria-hidden="true" />{connection === "checking" ? "Connecting" : connection === "reachable" ? "Backend connected" : "Backend offline"}</div>
      </div>
    </aside>
  );
}
