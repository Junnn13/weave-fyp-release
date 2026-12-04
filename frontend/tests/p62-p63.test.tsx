import { readFileSync } from "node:fs";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { IntelligenceDashboard } from "@/components/intelligence-dashboard";
import { MyDocuments } from "@/components/my-documents";
import { SettingsPage } from "@/components/settings-page";
import { SettingsProvider } from "@/components/settings-provider";
import { Sidebar } from "@/components/sidebar";
import { TaskComposer } from "@/components/task-composer";
import { taskTitle } from "@/lib/task-title";
import { DEFAULT_SETTINGS, readSettings, SETTINGS_KEY, writeSettings } from "@/lib/settings";
import type { IntelligenceOverview } from "@/lib/intelligence";
import type { TaskRecord } from "@/lib/tasks";

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
let root: Root | undefined; let host: HTMLDivElement;
afterEach(async () => { if (root) await act(async () => root?.unmount()); root = undefined; host?.remove(); vi.unstubAllGlobals(); localStorage.clear(); document.documentElement.dataset.theme = ""; });
async function mount(element: React.ReactNode) { host = document.createElement("div"); document.body.append(host); root = createRoot(host); await act(async () => { root!.render(element); }); }
async function settle() { await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); }); }

const outcomes = (completed = 0, partial = 0, unable = 0, failed = 0, unverified = 0) => ({ completed, partial, unable_to_answer: unable, failed, unverified });
const routeRows = () => [
  { agents: ["document"], key: "document", count: 1, outcomes: outcomes(1) },
  { agents: ["document", "drafting"], key: "document+drafting", count: 1, outcomes: outcomes(0, 1) },
  { agents: [], key: "none", count: 1, outcomes: outcomes(0, 0, 0, 0, 1) },
  { agents: ["research"], key: "research", count: 0, outcomes: outcomes() },
  { agents: ["drafting"], key: "drafting", count: 0, outcomes: outcomes() },
  { agents: ["document", "research"], key: "document+research", count: 0, outcomes: outcomes() },
  { agents: ["research", "drafting"], key: "research+drafting", count: 0, outcomes: outcomes() },
  { agents: ["document", "research", "drafting"], key: "document+research+drafting", count: 0, outcomes: outcomes() },
];
function overview(): IntelligenceOverview {
  const dimensions = [
    { key: "trigger", labels: [{ label: "external", count: 2, percentage: 0.667 }, { label: "internal", count: 1, percentage: 0.333 }] },
    { key: "recurrence", labels: [{ label: "one_time", count: 2, percentage: 0.667 }, { label: "ad_hoc_recurring", count: 1, percentage: 0.333 }] },
    { key: "information_dependency", labels: [{ label: "external_only", count: 1, percentage: 0.333 }, { label: "hybrid", count: 2, percentage: 0.667 }] },
    { key: "beneficiary", labels: [{ label: "client_facing", count: 2, percentage: 0.667 }, { label: "internal", count: 1, percentage: 0.333 }] },
    { key: "execution_complexity", labels: [{ label: "atomic", count: 2, percentage: 0.667 }, { label: "sequential", count: 1, percentage: 0.333 }] },
  ];
  return {
    generated_at: 1, range: { since: null, until: null, timezone: "UTC" }, sample_size: 3, truncated: false, retention_days: 30,
    kpis: {
      tasks_classified: { value: 3, denominator: 3, missing: 0 },
      agent_execution_success: { value: 3, successful: 3, attempted: 4, rate: 0.75, errors: 1, unknown: 0, excluded_blocked: 1, excluded_skipped: 0 },
      multi_agent_workflows: { value: 1, executed_workflows: 3, proportion: 1 / 3 },
      median_execution_time: { value: 12500, eligible: 3, missing: 0, excluded_unexecuted: 1, excluded_in_progress: 0, unit: "ms" },
      tasks_fulfilled: { value: 1, denominator: 3, unverified: 0, partial: 1, failed: 0, unable_to_answer: 0 },
      documents_processed: { value: 2, accepted: 3, extracted: 2, retrieved: 1, cited: 1 },
      needs_attention: { value: 1, failed: 0, partial: 1, unable_to_answer: 0 },
    },
    tribe: { denominator: 3, missing: 0, dimensions }, fulfilment: { denominator: 3, counts: outcomes(1, 1, 0, 0, 1) },
    routes: { selected_combinations: routeRows(), executed_combinations: routeRows(), agents: { document: { selected: 2, executed: 2, success: 2, error: 0, blocked: 0, skipped: 0, outcomes: outcomes(1, 1) }, research: { selected: 0, executed: 0, success: 0, error: 0, blocked: 0, skipped: 0, outcomes: outcomes() }, drafting: { selected: 1, executed: 1, success: 1, error: 0, blocked: 0, skipped: 0, outcomes: outcomes(0, 1) } } },
    attention: [{ task_id: "b".repeat(32), created_at: 2, task_status: "needs_review", execution_status: "success", outcome: "partial", stage: "fulfilment", agent: null, category: "partial_fulfilment", summary: "Synthetic limitation." }],
    traces: [
      { task_id: "a".repeat(32), created_at: 1, task_text: "i need you to compare two attached tenancy documents source by source", task_text_truncated: false, classification: { trigger: "external", recurrence: "one_time", information_dependency: "hybrid", beneficiary: "client_facing", execution_complexity: "sequential" }, route: { agents: ["document"], reasoning: "Recorded rationale", router_version: "router-v0.4" }, executed_agents: ["document"], agent_results: [{ agent: "document", status: "success", error: null }], fulfilment: "completed", task_status: "completed", execution_status: "success", final_output_available: true },
      { task_id: "b".repeat(32), created_at: 2, task_text: "Second synthetic task with a partial result", task_text_truncated: false, classification: null, route: null, executed_agents: [], agent_results: [], fulfilment: "partial", task_status: "needs_review", execution_status: "success", final_output_available: true },
    ],
    documents: { accepted: 3, extracted: 2, retrieved: 1, cited: 1, units: "unique attachment IDs", subset_checks: { accepted_not_extracted: 1, extracted_not_accepted: 0, retrieved_not_extracted: 0, cited_not_extracted: 0, cumulative_valid: true }, current_store_count: 2, multi_file_tasks: 1, file_types: [{ label: "docx", count: 2 }, { label: "pdf", count: 1 }], processing_failures: [{ label: "malformed_json", count: 1 }], agent_failures: [] },
    definitions: {},
  };
}

describe("P6.2/P6.3 task titles and settings", () => {
  it("creates deterministic concise titles without inventing subject matter", () => {
    expect(taskTitle("i need you to compare two attached tenancy documents source by source")).toBe("Compare two attached tenancy documents source by…");
    expect(taskTitle("Review the attached contract.")).toBe("Review the attached contract");
  });
  it("persists theme, export and recent-count preferences", () => {
    writeSettings({ theme: "dark", defaultExport: "pdf", recentCount: 5 });
    expect(readSettings()).toEqual({ theme: "dark", defaultExport: "pdf", recentCount: 5 });
    expect(JSON.parse(localStorage.getItem(SETTINGS_KEY) ?? "{}")).toMatchObject({ theme: "dark", defaultExport: "pdf", recentCount: 5 });
    expect(DEFAULT_SETTINGS.recentCount).toBe(10);
  });
  it("renders recent task shortcuts and active state", () => {
    const tasks = [{ id: "a".repeat(32), task_text: "Review the attached contract", status: "completed", fulfilment: { status: "completed", issues: [], next_steps: [] } } as unknown as TaskRecord];
    const html = renderToStaticMarkup(<Sidebar view="overview" onNavigate={() => undefined} onNewTask={() => undefined} recentTasks={tasks} recentLoading={false} recentError="" activeTaskId={tasks[0].id} onOpenTask={() => undefined} connection="reachable" mobileOpen={false} onCloseMobile={() => undefined} />);
    expect(html).toContain("Review the attached contract");
    expect(html).toContain("View all tasks");
    expect(html).toContain("recent-task active");
  });
  it("renders Settings as a shared nav item and styles its full interaction states", () => {
    const html = renderToStaticMarkup(<Sidebar view="settings" onNavigate={() => undefined} onNewTask={() => undefined} recentTasks={[]} recentLoading={false} recentError="" activeTaskId={null} onOpenTask={() => undefined} connection="reachable" mobileOpen={false} onCloseMobile={() => undefined} />);
    expect(html).toContain("⚙</span> Settings");
    expect((html.match(/nav-item active/g) || []).length).toBe(1);
    const css = readFileSync("app/globals.css", "utf8");
    expect(css).toMatch(/\.nav-item \{[^}]*background: transparent/);
    expect(css).toMatch(/\.nav-item:hover \{[^}]*var\(--sidebar-nav-hover\)/);
    expect(css).toMatch(/\.nav-item\.active \{[^}]*var\(--sidebar-nav-active\)/);
    expect(css).toContain(".nav-item:focus-visible");
    expect(css).toContain(".nav-item:disabled");
    expect(css).toContain("--sidebar-nav-text");
  });
  it("applies the recent-task-count preference to the sidebar", async () => {
    writeSettings({ theme: "system", defaultExport: "docx", recentCount: 5 });
    const tasks = Array.from({ length: 8 }, (_, index) => ({ id: String(index).padStart(32, "a"), task_text: `Synthetic task ${index}`, status: "completed", fulfilment: { status: "completed", issues: [], next_steps: [] } } as unknown as TaskRecord));
    await mount(<SettingsProvider><Sidebar view="overview" onNavigate={() => undefined} onNewTask={() => undefined} recentTasks={tasks} recentLoading={false} recentError="" activeTaskId={null} onOpenTask={() => undefined} connection="reachable" mobileOpen={false} onCloseMobile={() => undefined} /></SettingsProvider>);
    await settle(); await settle();
    expect(host.querySelectorAll(".recent-task")).toHaveLength(5);
  });
  it("applies the default export preference to the New Task selector", async () => {
    writeSettings({ theme: "system", defaultExport: "pdf", recentCount: 10 });
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ documents: [] })));
    await mount(<SettingsProvider><TaskComposer pending={false} connection="reachable" onSubmit={() => undefined} /></SettingsProvider>);
    await settle(); await settle();
    expect((host.querySelector(".output-selector select") as HTMLSelectElement).value).toBe("pdf");
  });
});

describe("Intelligence Overview", () => {
  it("renders real API KPIs, switches TRIBE dimensions, shows route distinctions and opens attention tasks", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json(overview())));
    const open = vi.fn();
    await mount(<IntelligenceDashboard onOpenTask={open} onNewTask={() => undefined} refreshKey={0} />);
    await settle();
    expect(host.textContent).toContain("Tasks Classified");
    expect(host.textContent).toContain("Agent Execution Success Rate");
    expect(host.textContent).toContain("75.0%");
    expect(host.textContent).toContain("3 successful · 4 attempted agent executions");
    expect(host.textContent).toContain("Multi-Agent Workflows");
    expect(host.textContent).toContain("33.3% of 3 executed workflows");
    expect(host.textContent).toContain("Median Execution Time");
    expect(host.textContent).toContain("12.50 s");
    expect(host.textContent).toContain("3 eligible terminal workflows");
    expect(host.textContent).not.toContain("Tasks Fulfilled");
    expect(host.textContent).not.toContain("Documents Processed");
    expect(host.textContent).not.toContain("Needs Attention");
    expect(host.textContent).toContain("external");
    expect(host.textContent).toContain("Selected route combinations");
    expect(host.textContent).toContain("Attempted execution combinations");
    expect(host.textContent).toContain("Capability routes and execution");
    expect(host.textContent).toContain("Classification distribution");
    expect(host.textContent).not.toContain("Document insights");
    expect(host.textContent).not.toContain("Document coverage by unique attachment ID");
    const recurrence = Array.from(host.querySelectorAll("button")).find((button) => button.textContent === "Recurrence");
    await act(async () => recurrence!.click());
    expect(host.textContent).toContain("ad_hoc_recurring");
    const attentionButton = Array.from(host.querySelectorAll("button")).find((button) => button.textContent?.includes("Open saved task"));
    await act(async () => attentionButton!.click());
    expect(open).toHaveBeenCalledWith("b".repeat(32));
  });

  it("renders empty KPI states without invalid values", async () => {
    const empty = overview();
    empty.sample_size = 0;
    empty.kpis.tasks_classified = { value: 0, denominator: 0, missing: 0 };
    empty.kpis.agent_execution_success = { value: 0, successful: 0, attempted: 0, rate: null, errors: 0, unknown: 0, excluded_blocked: 0, excluded_skipped: 0 };
    empty.kpis.multi_agent_workflows = { value: 0, executed_workflows: 0, proportion: null };
    empty.kpis.median_execution_time = { value: null, eligible: 0, missing: 0, excluded_unexecuted: 0, excluded_in_progress: 0, unit: "ms" };
    empty.kpis.tasks_fulfilled = { value: 0, denominator: 0, unverified: 0, partial: 0, failed: 0, unable_to_answer: 0 };
    empty.kpis.documents_processed = { value: 0, accepted: 0, extracted: 0, retrieved: 0, cited: 0 };
    empty.kpis.needs_attention = { value: 0, failed: 0, partial: 0, unable_to_answer: 0 };
    empty.tribe = { denominator: 0, missing: 0, dimensions: empty.tribe.dimensions.map((dimension) => ({ ...dimension, labels: [] })) };
    empty.fulfilment = { denominator: 0, counts: outcomes() };
    empty.routes = { selected_combinations: [], executed_combinations: [], agents: empty.routes.agents };
    empty.attention = [];
    empty.traces = [];
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json(empty)));
    await mount(<IntelligenceDashboard onOpenTask={() => undefined} onNewTask={() => undefined} refreshKey={0} />);
    await settle();
    expect(host.textContent).toContain("Agent Execution Success Rate");
    expect(host.textContent).toContain("0 successful · 0 attempted agent executions");
    expect(host.textContent).toContain("No executed workflows in range.");
    expect(host.textContent).toContain("No eligible recorded durations in range.");
    expect(host.textContent).toContain("No tasks in this range");
    expect(host.textContent).not.toContain("NaN");
  });
});

describe("My Documents", () => {
  it("lists owned documents, filters them, and reuses selected files", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({
      documents: [
        { id: "1".repeat(32), filename: "contract.docx", size_bytes: 1200, media_type: "application/vnd.openxmlformats-officedocument.wordprocessingml.document", created_at: 1000, expires_at: 2000, associated_task_count: 1, processing: { status: "extracted", extracted: true, retrieved: true, cited: false, extraction_error_codes: [] } },
        { id: "2".repeat(32), filename: "policy.pdf", size_bytes: 2200, media_type: "application/pdf", created_at: 1001, expires_at: 2001, associated_task_count: 0, processing: { status: "accepted_not_processed", extracted: false, retrieved: false, cited: false, extraction_error_codes: [] } },
      ],
      policy: { supported_formats: ["pdf", "docx"], max_file_bytes: 20000000, max_pdf_pages: 300, max_files_per_task: 20, max_stored_files: 100, max_stored_bytes: 100000000, retention_seconds: 86400, retention_hours: 24, expiry_behavior: "Expires.", current_stored_files: 2, current_stored_bytes: 3400 },
    })));
    const use = vi.fn();
    await mount(<MyDocuments onUseDocuments={use} onNewTask={() => undefined} />);
    await settle();
    expect(host.textContent).toContain("contract.docx");
    expect(host.textContent).toContain("Extracted");
    const typeSelect = host.querySelectorAll(".library-toolbar select")[0] as HTMLSelectElement;
    await act(async () => { typeSelect.value = "pdf"; typeSelect.dispatchEvent(new Event("change", { bubbles: true })); });
    expect(host.textContent).toContain("policy.pdf");
    expect(host.textContent).not.toContain("contract.docx");
    await act(async () => { typeSelect.value = ""; typeSelect.dispatchEvent(new Event("change", { bubbles: true })); });
    expect(host.textContent).toContain("contract.docx");
    const search = host.querySelector('input[type="search"]') as HTMLInputElement;
    await act(async () => { const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!; setter.call(search, "policy"); search.dispatchEvent(new Event("input", { bubbles: true })); });
    expect(host.textContent).toContain("policy.pdf");
    expect(host.textContent).not.toContain("contract.docx");
    const checkbox = host.querySelector('input[type="checkbox"]') as HTMLInputElement;
    await act(async () => checkbox.click());
    const useButton = Array.from(host.querySelectorAll("button")).find((button) => button.textContent?.includes("Use selected in New Task"));
    await act(async () => useButton!.click());
    expect(use).toHaveBeenCalledWith([expect.objectContaining({ filename: "policy.pdf" })]);
  });
});

describe("Settings", () => {
  it("applies and persists theme, export and recent-task preferences", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ documents: [], policy: { supported_formats: ["pdf", "docx"], max_file_bytes: 20000000, max_pdf_pages: 300, max_files_per_task: 20, max_stored_files: 100, max_stored_bytes: 100000000, retention_seconds: 86400, retention_hours: 24, expiry_behavior: "Expires.", current_stored_files: 0, current_stored_bytes: 0 } })));
    await mount(<SettingsProvider><SettingsPage connection="reachable" onSignOut={() => undefined} /></SettingsProvider>);
    await settle(); await settle();
    const dark = Array.from(host.querySelectorAll("button")).find((button) => button.textContent === "Dark");
    await act(async () => dark!.click());
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(readSettings().theme).toBe("dark");
    const exportSelect = Array.from(host.querySelectorAll("select"))[0] as HTMLSelectElement;
    await act(async () => { exportSelect.value = "pdf"; exportSelect.dispatchEvent(new Event("change", { bubbles: true })); });
    expect(readSettings().defaultExport).toBe("pdf");
    const recentSelect = Array.from(host.querySelectorAll("select"))[1] as HTMLSelectElement;
    await act(async () => { recentSelect.value = "5"; recentSelect.dispatchEvent(new Event("change", { bubbles: true })); });
    expect(readSettings().recentCount).toBe(5);
    expect(host.textContent).toContain("20 MB");
  });
});
