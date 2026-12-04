import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { AgentTimeline } from "@/components/agent-timeline";
import { EvidenceInspector } from "@/components/evidence-inspector";
import { ResultWorkspace } from "@/components/result-workspace";
import { RouteThread } from "@/components/route-thread";
import { TaskComposer } from "@/components/task-composer";
import { successResult } from "./fixtures";

describe("workflow rendering", () => {
  it("separates internal Research references from public sources and labels combined inferences", () => {
    const result = successResult();
    const research = result.agent_results[1];
    const output = JSON.parse(research.output!);
    output.internal_sources = [{ reference_id: "document:inline:company", origin: "document", source_id: "inline:company", facts: ["Fictional company has three directors."] }];
    output.findings = [{ statement: "Review the supplied ownership record against retrieved guidance.", supporting_source_ids: ["document:inline:company", "web-1"], basis: "inference", confidence: "low" }];
    output.finding_provenance = [{ finding_index: 0, kind: "combined_inference", internal_reference_ids: ["document:inline:company"], external_source_ids: ["web-1"] }];
    research.output = JSON.stringify(output);
    const html = renderToStaticMarkup(<EvidenceInspector result={result} providedInputs={{}} />);
    expect(html).toContain("Research record references");
    expect(html).toContain("Supplied records are not regulatory authority");
    expect(html).toContain("Combined inference");
    expect(html).toContain("Internal: document:inline:company");
    expect(html).toContain("External: web-1");
    expect(html).not.toContain('href="document:');
  });
  it("renders all three agents in canonical route order", () => {
    const html = renderToStaticMarkup(<RouteThread result={successResult()} />);
    expect(html.indexOf("Document")).toBeLessThan(html.indexOf("Research"));
    expect(html.indexOf("Research")).toBeLessThan(html.indexOf("Drafting"));
    expect(html).toContain("Router v0.4");
  });

  it("renders a successful reviewable task and human review requirement", () => {
    const html = renderToStaticMarkup(<ResultWorkspace result={successResult()} providedInputs={{ matter: "SYN-1" }} />);
    expect(html).toContain("Synthetic compliance briefing");
    expect(html).toContain("Human review required");
    expect(html).toContain("Copy draft");
    expect(html).toContain("None taken");
    expect(html).not.toContain(">Send<");
  });

  it("renders typed orchestration errors even when transport succeeded", () => {
    const result = successResult({
      orchestration_status: "error",
      final_output: null,
      agent_results: [],
      errors: [{ stage: "routing", code: "routing_failed", message: "Router v0.4 could not produce a route safely", retryable: true, agent: null }],
    });
    const html = renderToStaticMarkup(<ResultWorkspace result={result} providedInputs={{}} />);
    expect(html).toContain("Error");
    expect(html).toContain("Weave could not select a supported workflow");
    expect(html).toContain("No final deliverable was returned");
  });

  it("does not present an empty executable route as completed work", () => {
    const result = successResult({
      orchestration_status: "error",
      route: { agents: [], reasoning: "No capability selected for the invoice.", router_version: "router-v0.4" },
      agent_results: [],
      final_output: null,
      human_review_required: false,
      errors: [{ stage: "routing", code: "invalid_route", message: "Router v0.4 selected no executable capability; the task was not completed", retryable: false, agent: null }],
    });
    const html = renderToStaticMarkup(<ResultWorkspace result={result} providedInputs={{ invoice: { total: 5184 } }} />);
    expect(html).toContain("status-error");
    expect(html).toContain("Weave could not select a supported workflow");
    expect(html).toContain("No final deliverable was returned");
    expect(html).not.toContain("status-success");
  });

  it("handles missing evidence without claiming verification", () => {
    const result = successResult({ agent_results: [], route: { agents: [], reasoning: "No capabilities needed.", router_version: "router-v0.4" } });
    const html = renderToStaticMarkup(<EvidenceInspector result={result} providedInputs={{}} />);
    expect(html).toContain("No evidence details were returned");
    expect(html).toContain("Source lineage, not legal verification");
  });

  it("does not claim classification or routing completed when neither was returned", () => {
    const html = renderToStaticMarkup(<RouteThread result={successResult({ classification: null, route: null, agent_results: [], orchestration_status: "error" })} />);
    expect(html).not.toContain(">Classified<");
    expect(html.match(/>Not returned</g)).toHaveLength(2);
  });

  it("handles null duration and token metadata", () => {
    const result = successResult();
    result.agent_results = result.agent_results.map((item) => ({ ...item, duration_ms: null, metadata: {} }));
    const html = renderToStaticMarkup(<AgentTimeline result={result} />);
    expect(html).toContain("Not reported");
  });

  it("renders Research-only summaries and PDF provenance without treating counts as page labels", () => {
    const result = successResult();
    const research = result.agent_results[1];
    const output = JSON.parse(research.output!);
    output.sources[0] = { ...output.sources[0], content_type: "application/pdf", page_count: 51, pages_extracted: 36, content_truncated: true };
    research.output = JSON.stringify(output);
    result.agent_results = [research];
    result.final_output = research.output;
    const html = renderToStaticMarkup(<ResultWorkspace result={result} providedInputs={{}} />);
    expect(html).toContain('class="draft-paper"');
    expect(html).toContain('Public guidance reviewed.');
    expect(html).toContain("36 pages extracted of 51");
    expect(html).toContain("Fetched text is incomplete");
    expect(html).toContain("context-omission warnings");
  });

  it("shows publisher jurisdiction without claiming legal applicability", () => {
    const result = successResult();
    const research = result.agent_results[1];
    const output = JSON.parse(research.output!);
    output.sources[0] = { ...output.sources[0], publisher_jurisdiction: "Malaysia", publisher_regulator: "NPRA" };
    research.output = JSON.stringify(output);
    const html = renderToStaticMarkup(<EvidenceInspector result={result} providedInputs={{}} />);
    expect(html).toContain("Publisher context: Malaysia");
    expect(html).toContain("NPRA");
    expect(html).toContain("This does not verify legal applicability.");
  });

  it("does not make unsafe source schemes clickable", () => {
    const result = successResult();
    const research = result.agent_results[1];
    const output = JSON.parse(research.output!);
    output.evidence[0].url = "javascript:alert(1)";
    output.sources[0].url = "data:text/html,unsafe";
    research.output = JSON.stringify(output);
    const html = renderToStaticMarkup(<EvidenceInspector result={result} providedInputs={{}} />);
    expect(html).not.toContain('href="javascript:');
    expect(html).not.toContain('href="data:');
  });

  it("uses labelled native controls and disables submission while pending", () => {
    const html = renderToStaticMarkup(<TaskComposer pending connection="reachable" onSubmit={() => undefined} />);
    expect(html).toContain("Operational request");
    expect(html).toContain("Output format");
    expect(html).toContain("Attach documents");
    expect(html).not.toContain("Provided inputs");
    expect(html).not.toContain("Advanced inputs");
    expect(html).not.toContain("Synthetic examples");
    expect(html).toContain("disabled");
    expect(html).toContain("Executing task");
    expect(html).toContain("type=\"submit\"");
  });
});

describe("P6.5 partial results and stage-aware errors", () => {
  it("preserves validated Document findings when Drafting fails", () => {
    const result = successResult();
    const document = result.agent_results.find((item) => item.agent === "document")!;
    result.agent_results = [
      document,
      {
        agent: "drafting",
        status: "error",
        output: null,
        error: "Drafting model failed",
        warnings: [],
        metadata: { reason: "output_limit_exceeded", attempts: 2, validation_category: "completion_truncated" },
        duration_ms: 120,
      },
    ];
    result.final_output = null;
    result.orchestration_status = "error";
    result.human_review_required = false;
    result.errors = [{
      stage: "drafting",
      code: "drafting_output_limit_exceeded",
      message: "Drafting could not finish because the model response exceeded its configured output limit.",
      retryable: true,
      agent: "drafting",
      next_step: "Retry with a shorter deliverable.",
      diagnostic_id: "drafting-abc123def456",
    }];
    const html = renderToStaticMarkup(<ResultWorkspace result={result} providedInputs={{}} />);
    expect(html).toContain("Available partial results");
    expect(html).toContain("Source-grounded analysis");
    expect(html).toContain("Internal facts reviewed.");
    expect(html).toContain("Not the requested final deliverable");
    expect(html).toContain("Drafting response was incomplete");
    expect(html).toContain("drafting-abc123def456");
    expect(html).toContain("No final deliverable was returned");
    expect(html).not.toContain('class="draft-paper"');
  });

  it("states when an intermediate payload was not retained", () => {
    const result = successResult({
      orchestration_status: "error",
      final_output: null,
      agent_results: [],
      errors: [{ stage: "drafting", code: "drafting_invalid_model_response", message: "Drafting returned invalid output", retryable: true, agent: "drafting" }],
    });
    const html = renderToStaticMarkup(<ResultWorkspace result={result} providedInputs={{}} />);
    expect(html).toContain("No validated partial result retained");
    expect(html).toContain("No validated intermediate payload is available.");
    expect(html).not.toContain("Partial — Proceed with caution");
    expect(html).toContain("Drafting response could not be validated");
  });
});

describe("P6.5 warning readability", () => {
  it("groups repetitive per-page PDF notices while preserving counts", async () => {
    const { summarizeWarnings } = await import("@/lib/warnings");
    const summary = summarizeWarnings([
      "PDF page 1 contains image/embedded graphical or annotation content; only extractable text is available. OCR is not implemented.",
      "PDF page 2 contains image/embedded graphical or annotation content; only extractable text is available. OCR is not implemented.",
      "PDF page 3 has no embedded text; OCR is unavailable",
      "Only selected source sections were examined.",
    ]);
    expect(summary[0].text).toContain("PDF pages 1, 2");
    expect(summary[0].count).toBe(2);
    expect(summary[1].text).toContain("no embedded text");
    expect(summary[2].text).toBe("Only selected source sections were examined.");
  });
});
