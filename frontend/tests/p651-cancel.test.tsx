import { readFileSync } from "node:fs";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Workspace } from "@/components/workspace";

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
afterEach(() => vi.unstubAllGlobals());

const settle = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });

describe("P6.5.1 cancelled-request panel", () => {
  it("renders a complete failure card and preserves Return to task", async () => {
    const taskId = "c".repeat(32);
    let submitted = false;
    vi.stubGlobal("fetch", vi.fn().mockImplementation((url: string, init?: RequestInit) => {
      if (url.endsWith("/health")) return Promise.resolve(Response.json({ status: "ok" }));
      if (url.includes("/api/weave/tasks?page=")) {
        const running = submitted && url.includes("page_size=8");
        return Promise.resolve(Response.json({
          items: running ? [{
            id: taskId, task_text: "Review the synthetic cancellation fixture.",
            created_at: Date.now() / 1000, updated_at: Date.now() / 1000,
            status: "pending", execution_status: null, review_status: "unreviewed",
            review_note: "", reviewed_at: null, error_summary: null,
            attachments: [], route: null, fulfilment: null,
          }] : [],
          total: running ? 1 : 0, page: 1, page_size: running ? 8 : 15,
        }));
      }
      if (url.endsWith("/api/weave/documents")) return Promise.resolve(Response.json({ documents: [] }));
      if (init?.method === "POST") {
        submitted = true;
        return new Promise<Response>((_resolve, reject) => {
          init.signal?.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")));
        });
      }
      return Promise.resolve(Response.json({ items: [], total: 0 }));
    }));
    const host = document.createElement("div"); document.body.append(host); const root = createRoot(host);
    try {
      await act(async () => root.render(<Workspace />));
      await settle();
      await act(async () => Array.from(host.querySelectorAll("button")).find((button) => button.textContent?.includes("New task"))!.click());
      const textarea = host.querySelector("textarea") as HTMLTextAreaElement;
      await act(async () => {
        const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")!.set!;
        setter.call(textarea, "Review the synthetic cancellation fixture.");
        textarea.dispatchEvent(new Event("input", { bubbles: true }));
      });
      await act(async () => host.querySelector("form")!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true })));
      await settle();
      expect(host.textContent).toContain("Executing task");
      await act(async () => { await new Promise((resolve) => setTimeout(resolve, 450)); });
      expect(host.textContent).toContain(`#${taskId.slice(0, 8)}`);
      expect(host.querySelector(".task-id-control")?.getAttribute("title")).toContain(taskId);
      const cancel = Array.from(host.querySelectorAll("button")).find((button) => button.textContent === "Cancel browser request");
      await act(async () => cancel!.click());
      await settle();
      expect(host.textContent).toContain("Request cancelled");
      expect(host.textContent).toContain(`#${taskId.slice(0, 8)}`);
      expect(host.querySelector(".task-id-control")?.getAttribute("title")).toContain(taskId);
      expect(host.textContent).toContain("The browser request was cancelled.");
      expect(host.textContent).toContain("This does not prove that synchronous server-side work has stopped.");
      const panel = host.querySelector(".failure-state.failure-cancelled");
      expect(panel).not.toBeNull();
      const back = Array.from(host.querySelectorAll("button")).find((button) => button.textContent === "Return to task");
      await act(async () => back!.click());
      expect((host.querySelector("textarea") as HTMLTextAreaElement).value).toContain("synthetic cancellation fixture");
    } finally { await act(async () => root.unmount()); host.remove(); }
  });

  it("defines a bounded card, responsive padding and status hierarchy", () => {
    const css = readFileSync("app/globals.css", "utf8");
    expect(css).toMatch(/\.state-card \{[^}]*min-height: auto/);
    expect(css).toMatch(/\.state-card \{[^}]*background: var\(--surface\)/);
    expect(css).toMatch(/\.state-card \{[^}]*border: 1px solid var\(--rule\)/);
    expect(css).toContain(".failure-state {");
    expect(css).toMatch(/\.failure-state \{[^}]*min-height: auto/);
    expect(css).toMatch(/\.failure-state \{[^}]*max-width: 820px/);
    expect(css).toMatch(/\.failure-state \{[^}]*padding: 24px 26px/);
    expect(css).toMatch(/\.failure-state \{[^}]*background: var\(--surface\)/);
    expect(css).toMatch(/\.failure-state \{[^}]*border: 1px solid var\(--rule\)/);
    expect(css).toContain(".failure-state.failure-cancelled");
    expect(css).toMatch(/@media \(max-width: 640px\)[^{]*\{[^}]*\.failure-state \{ margin: 16px auto; padding: 18px; \}/s);
  });
});
