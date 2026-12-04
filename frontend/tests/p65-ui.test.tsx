import { readFileSync } from "node:fs";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Sidebar } from "@/components/sidebar";
import { TaskComposer } from "@/components/task-composer";

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
afterEach(() => vi.unstubAllGlobals());

const settle = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });

describe("P6.5 theme and upload-list stabilisation", () => {
  it("uses semantic theme tokens for the original request, decision path and upload rows", () => {
    const css = readFileSync("app/globals.css", "utf8");
    for (const selector of [".original-request", ".route-origin", ".route-step > div", ".attachment-row"]) {
      expect(css).toContain(selector);
    }
    expect(css).toMatch(/\.original-request\{[^}]*background:var\(--surface\)/);
    expect(css).toMatch(/\.route-origin,[^{]*\.route-step > div \{[^}]*background: var\(--surface\)/);
    expect(css).toContain('[data-theme="dark"] .route-reasoning');
    expect(css).toContain('[data-theme="dark"] .execution-failure code');
    expect(css).toContain('[data-theme="dark"] .attachment-dropzone');
    expect(css).not.toMatch(/\.route-origin,[^{]*\.route-step > div \{[^}]*background:\s*white/);
  });

  it("shows explicit stored and attached states and passes selected documents to the request", async () => {
    const storedDocument = {
      id: "a".repeat(32), filename: "Guidelines-for-Packaging-Labelling-and-Storage-of-Scheduled-Wastes-in-Malaysia.pdf",
      size_bytes: 745766, media_type: "application/pdf", created_at: 1000, expires_at: 2000,
    };
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ documents: [storedDocument] })));
    const onSubmit = vi.fn();
    const host = document.createElement("div"); document.body.append(host); const root = createRoot(host);
    try {
      await act(async () => root.render(<TaskComposer pending={false} connection="reachable" onSubmit={onSubmit} />));
      await settle();
      expect(host.textContent).toContain(storedDocument.filename);
      expect(host.textContent).toContain("Stored · not attached");
      expect(host.textContent).toContain("PDF");
      expect(host.textContent).toContain("0.75 MB");
      const checkbox = host.querySelector('input[type="checkbox"]') as HTMLInputElement;
      await act(async () => checkbox.click());
      expect(host.textContent).toContain("Attached to current task");
      const textarea = host.querySelector("textarea") as HTMLTextAreaElement;
      await act(async () => {
        const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")!.set!;
        setter.call(textarea, "Review the attached guideline.");
        textarea.dispatchEvent(new Event("input", { bubbles: true }));
      });
      await act(async () => host.querySelector("form")!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true })));
      expect(onSubmit).toHaveBeenCalledWith(expect.objectContaining({ upload_ids: [storedDocument.id] }), {}, [expect.objectContaining({ id: storedDocument.id })]);
    } finally { await act(async () => root.unmount()); host.remove(); }
  });

  it("removes Research Evaluation from primary navigation", () => {
    const host = document.createElement("div"); document.body.append(host); const root = createRoot(host);
    try {
      act(() => root.render(<Sidebar view="overview" onNavigate={() => undefined} onNewTask={() => undefined} recentTasks={[]} recentLoading={false} recentError="" onOpenTask={() => undefined} connection="reachable" mobileOpen={false} onCloseMobile={() => undefined} />));
      expect(host.textContent).not.toContain("Research Evaluation");
      expect(host.textContent).toContain("Intelligence Overview");
      expect(host.textContent).toContain("My Documents");
    } finally { act(() => root.unmount()); host.remove(); }
  });
});
