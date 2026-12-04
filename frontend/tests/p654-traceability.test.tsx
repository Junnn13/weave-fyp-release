import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { readFileSync } from "node:fs";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ResultWorkspace } from "@/components/result-workspace";
import { Sidebar } from "@/components/sidebar";
import { TaskId } from "@/components/task-id";
import { successResult } from "./fixtures";
import type { TaskRecord } from "@/lib/tasks";

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
let root: Root | undefined;
let host: HTMLDivElement | undefined;
afterEach(async () => {
  if (root) await act(async () => root?.unmount());
  root = undefined; host?.remove(); host = undefined;
  vi.unstubAllGlobals();
});

async function mount(element: React.ReactNode) {
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  await act(async () => { root!.render(element); });
}

const TASK_ID = "0123456789abcdef0123456789abcdef";

function failedResult() {
  return successResult({
    task_id: TASK_ID,
    orchestration_status: "error",
    final_output: null,
    agent_results: [],
    errors: [{
      stage: "research",
      code: "research_schema_validation_failed",
      message: "Research returned structured output that did not match the required schema.",
      retryable: true,
      agent: "research",
      next_step: "Retry the task.",
      diagnostic_id: "research-3b14b9009c75",
    }],
  });
}

describe("P6.5.4 task traceability", () => {
  it("shows the full canonical Task ID separately from the diagnostic reference", () => {
    const html = renderToStaticMarkup(
      <ResultWorkspace result={failedResult()} providedInputs={{}} />,
    );
    expect(html).toContain("Task ID");
    expect(html).toContain(`#${TASK_ID.slice(0, 8)}`);
    expect(html).toContain(TASK_ID);
    expect(html).toContain("Diagnostic reference");
    expect(html).toContain("research-3b14b9009c75");
    expect(html).not.toContain("Partial — Proceed with caution");
    expect(html).not.toContain("Available partial results");
  });

  it("copies the canonical Task ID without truncating it", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
    await mount(<TaskId id={TASK_ID} />);
    expect(host!.textContent).toContain(TASK_ID);
    await act(async () => {
      (host!.querySelector(".task-id-copy") as HTMLButtonElement).click();
      await Promise.resolve();
    });
    expect(writeText).toHaveBeenCalledWith(TASK_ID);
    expect(host!.textContent).toContain("Copied");
  });

  it("places the Task ID in recent-task rows as well as the result view", async () => {
    const record: TaskRecord = {
      id: TASK_ID,
      task_text: "Synthetic policy briefing",
      created_at: 1700000000,
      updated_at: 1700000000,
      status: "needs_review",
      execution_status: "success",
      review_status: "unreviewed",
      review_note: "",
      reviewed_at: null,
      error_summary: null,
      attachments: [],
      route: null,
      result: successResult({ task_id: TASK_ID }),
    };
    await mount(
      <Sidebar
        view="overview" onNavigate={() => {}} onNewTask={() => {}} recentTasks={[record]}
        recentLoading={false} recentError="" activeTaskId={TASK_ID} onOpenTask={() => {}}
        connection="reachable" mobileOpen={false} onCloseMobile={() => {}}
      />,
    );
    expect(host!.textContent).toContain(`#${TASK_ID.slice(0, 8)}`);
    expect(host!.querySelector(".recent-task-id")?.getAttribute("title")).toContain(TASK_ID);
    expect(host!.querySelector(".recent-task-id .task-id-copy")).toBeTruthy();
  });

  it("keeps full Task IDs visible on mobile rather than hiding them", () => {
    const css = readFileSync("app/globals.css", "utf8");
    expect(css).not.toMatch(/\.task-id\s*\{\s*display:\s*none/);
    expect(css).toContain(".result-title-row > .result-task-id");
    expect(css).toContain(".task-table .task-id-control");
  });
});
