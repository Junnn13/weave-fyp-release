import { readFileSync } from "node:fs";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { ResultWorkspace } from "@/components/result-workspace";
import { successResult } from "./fixtures";

function researchFailureResult() {
  const base = successResult();
  const document = base.agent_results.find((item) => item.agent === "document")!;
  return successResult({
    orchestration_status: "error",
    final_output: null,
    human_review_required: false,
    agent_results: [
      document,
      {
        agent: "research",
        status: "error",
        output: null,
        error: "No usable public webpage evidence could be retrieved",
        warnings: ["Source web-1 could not be fetched (http_forbidden)"],
        metadata: { reason: "no_usable_web_evidence" },
        duration_ms: 120,
      },
      {
        agent: "drafting",
        status: "blocked",
        output: null,
        error: "Blocked because required upstream agent 'research' did not complete successfully",
        warnings: [],
        metadata: { blocked_by: "research" },
        duration_ms: null,
      },
    ],
    errors: [{
      stage: "research",
      code: "research_evidence_unavailable",
      message: "External research could not retrieve usable public evidence.",
      retryable: true,
      agent: "research",
      next_step: "Retry later or check the search provider. The validated Document result is preserved.",
      diagnostic_id: "research-c4a96e08e420",
    }],
  });
}

describe("P6.5.3 evidence-aware partial completion", () => {
  it("labels a Research failure as partial and explains what remains unverified", () => {
    const html = renderToStaticMarkup(
      <ResultWorkspace
        result={researchFailureResult()}
        providedInputs={{}}
        fulfilment={{ status: "partial", issues: ["Current external verification is incomplete."], next_steps: ["Review partial findings."] }}
      />,
    );
    expect(html).toContain("Partially completed");
    expect(html).toContain("Partial — Proceed with caution");
    expect(html).toContain("Your uploaded documents were analysed, but current external information could not be fully verified.");
    expect(html).toContain("What Weave successfully checked");
    expect(html).toContain("What could not be completed");
    expect(html).toContain("Failed stage:");
    expect(html).toContain("research_evidence_unavailable");
    expect(html).toContain("research-c4a96e08e420");
    expect(html).toContain("Available partial results");
    expect(html).toContain("No final deliverable was returned");
    expect(html).not.toContain(">Completed<");
  });

  it("states that no partial result was retained when there is no validated payload", () => {
    const html = renderToStaticMarkup(
      <ResultWorkspace
        result={successResult({
          orchestration_status: "error",
          final_output: null,
          agent_results: [],
          errors: [{
            stage: "research",
            code: "research_evidence_unavailable",
            message: "External research could not retrieve usable public evidence.",
            retryable: true,
            agent: "research",
          }],
        })}
        providedInputs={{}}
        fulfilment={{ status: "failed", issues: ["No usable research evidence."], next_steps: ["Retry."] }}
      />,
    );
    expect(html).not.toContain("Partial — Proceed with caution");
    expect(html).toContain("No validated partial result retained");
    expect(html).toContain("No validated intermediate payload is available.");
    expect(html).not.toContain("Available partial results");
  });

  it("defines responsive, theme-aware partial warning styles", () => {
    const css = readFileSync("app/globals.css", "utf8");
    expect(css).toContain(".partial-caution");
    expect(css).toMatch(/\.partial-caution \{[^}]*background: var\(--surface-soft\)/);
    expect(css).toMatch(/\.partial-scope-grid \{[^}]*grid-template-columns: repeat\(2,minmax\(0,1fr\)\)/);
    expect(css).toMatch(/@media \(max-width: 640px\)[^{]*\{[^}]*\.partial-scope-grid \{ grid-template-columns: 1fr; \}/s);
  });
});
