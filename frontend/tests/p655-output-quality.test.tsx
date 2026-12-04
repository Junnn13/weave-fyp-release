import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ResultWorkspace } from "@/components/result-workspace";
import { TaskId } from "@/components/task-id";
import { rewriteIncidentCommunication } from "@/lib/email-safety";
import { successResult } from "./fixtures";
import type { Fulfilment } from "@/lib/tasks";

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
let root: Root | undefined;
let host: HTMLDivElement | undefined;
afterEach(async () => {
  if (root) await act(async () => root?.unmount());
  root = undefined; host?.remove(); vi.unstubAllGlobals();
});

const TASK_ID = "0123456789abcdef0123456789abcdef";

describe("P6.5.5 reader-facing output quality", () => {
  it("shows a compact Task ID while copying the complete canonical value", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
    host = document.createElement("div"); document.body.append(host); root = createRoot(host);
    await act(async () => { root!.render(<TaskId id={TASK_ID} short />); });
    expect(host.textContent).toContain(`#${TASK_ID.slice(0, 8)}`);
    expect(host.textContent).not.toContain(TASK_ID);
    expect(host.querySelector(".task-id-control")?.getAttribute("title")).toContain(TASK_ID);
    await act(async () => {
      (host!.querySelector(".task-id-copy") as HTMLButtonElement).click();
      await Promise.resolve();
    });
    expect(writeText).toHaveBeenCalledWith(TASK_ID);
  });

  it("surfaces request-shape and legal-verification issues above the technical evidence", () => {
    const fulfilment: Fulfilment = {
      status: "partial",
      issues: ["The requested external verification is incomplete."],
      next_steps: ["Verify the cited sources."],
      query_fulfilment: {
        requested_format: "email", delivered_format: "email", status: "partial",
        checks: [{ id: "legal_specifics", status: "fail", detail: "A deadline is unverified." }],
        issues: ["The email draft contains unverified legal details that should be removed or verified before sending."],
        official_sources_retrieved: 0,
        legal_specifics: [{ kind: "deadline", text: "72 hours", verification: "secondary" }],
        copy_ready_email_safe: false,
        contradictions: [],
        stage_summary: { document: "Document checked 1 uploaded source.", drafting: "Drafting produced an email." },
      },
    };
    const html = renderToStaticMarkup(
      <ResultWorkspace result={successResult({ task_id: TASK_ID })} fulfilment={fulfilment} providedInputs={{}} />,
    );
    expect(html).toContain("Request check");
    expect(html).toContain("What this output covers");
    expect(html).toContain("unverified legal details");
    expect(html).toContain("What each stage checked");
    expect(html.indexOf("Request check")).toBeLessThan(html.indexOf("Issues requiring review"));
  });

  it("uses compact history and recent-task identifiers", () => {
    const html = renderToStaticMarkup(<TaskId id={TASK_ID} short compact className="recent-task-id" />);
    expect(html).toContain(`#${TASK_ID.slice(0, 8)}`);
    expect(html).toContain(TASK_ID);
    expect(html).toContain("Copy full Task ID");
    expect(html).not.toContain("task-id-label");
  });
});

describe("P6.5.5 email safety presentation", () => {
  it("withholds unverified legal details from the copy-ready email body", async () => {
    const draft = {
      title: "Synthetic breach email", draft_type: "email", audience: "Manager",
      draft: "Subject: Possible breach\n\nDear Manager,\n\nWe should contain the exposure now. Public summaries mention 72 hours.\n\nKind regards,\n[Your name]",
      key_points: [], evidence_used: [], assumptions: [], unresolved_items: [], warnings: [],
      human_review_required: true, external_action_taken: false, metadata: {},
    };
    const result = successResult({
      agent_results: [{ agent: "drafting", status: "success", output: JSON.stringify(draft), error: null, warnings: [], metadata: {}, duration_ms: 1 }],
      final_output: JSON.stringify(draft),
    });
    const fulfilment: Fulfilment = {
      status: "partial", issues: [], next_steps: [], query_fulfilment: {
        requested_format: "email", delivered_format: "email", status: "partial", checks: [],
        issues: ["The email draft contains unverified legal details."], official_sources_retrieved: 0,
        legal_specifics: [{ kind: "deadline", text: "72 hours", verification: "secondary" }],
        copy_ready_email_safe: false, contradictions: [], stage_summary: {},
      },
    };
    host = document.createElement("div"); document.body.append(host); root = createRoot(host);
    await act(async () => { root!.render(<ResultWorkspace result={result} fulfilment={fulfilment} providedInputs={{}} />); });
    expect(host.querySelector(".draft-paper")?.textContent).not.toContain("72 hours");
    expect(host.querySelector(".email-safety-note")?.textContent).toContain("72 hours");
  });
});

describe("P6.5.5 outcome Task ID coverage", () => {
  it("shows a compact ID for an Unable to answer result while retaining the full ID", () => {
    const fulfilment: Fulfilment = { status: "unable_to_answer", issues: ["No validated answer."], next_steps: ["Review the saved record."] };
    const html = renderToStaticMarkup(<ResultWorkspace result={successResult({ task_id: TASK_ID })} fulfilment={fulfilment} providedInputs={{}} />);
    expect(html).toContain("Unable to answer");
    expect(html).toContain(`#${TASK_ID.slice(0, 8)}`);
    expect(html).toContain(TASK_ID);
  });
});


describe("P6.5.5.1 incident-communication correction", () => {
  it("removes blanket external-communication delay wording", () => {
    const result = rewriteIncidentCommunication("Until scope is verified, I suggest no external communication and no internal circulation of unverified numbers.");
    expect(result.rewritten).toBe(true);
    expect(result.text.toLowerCase()).not.toContain("no external communication");
    expect(result.text.toLowerCase()).toContain("time-sensitive notification obligations");
  });
});
