import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { ExecutionFailure } from "@/components/execution-failure";
import { ResultWorkspace } from "@/components/result-workspace";
import { executionError } from "@/lib/errors";
import { tokenSummary } from "@/lib/format";
import { successResult } from "./fixtures";

describe("P6.5.2 Research output metrics and failure explanations", () => {
  it("labels planner-only counts instead of implying synthesis completion", () => {
    expect(tokenSummary({ planner_total_tokens: 6430 })).toBe("6,430 planner tokens");
  });

  it("labels combined planner and synthesis usage as total tokens", () => {
    expect(tokenSummary({ planner_total_tokens: 6430, reasoning_total_tokens: 12000 }))
      .toBe("18,430 total tokens");
    expect(tokenSummary({ total_tokens: 42 })).toBe("42 total tokens");
  });

  it("labels a synthesis-only count explicitly", () => {
    expect(tokenSummary({ reasoning_total_tokens: 8000 })).toBe("8,000 synthesis tokens");
  });

  it("distinguishes Research truncation, malformed JSON, schema and provenance failures", () => {
    expect(executionError("research", "research_output_limit_exceeded"))
      .toContain("cut off at the output limit");
    expect(executionError("research", "research_json_parse_failed"))
      .toContain("malformed JSON");
    expect(executionError("research", "research_schema_validation_failed"))
      .toContain("did not match the required schema");
    expect(executionError("research", "research_evidence_validation_failed"))
      .toContain("citations that did not match the retrieved sources");
    expect(executionError("research", "research_provider_timeout"))
      .toContain("provider timed out");
  });

  it("keeps validated Document findings when Research fails and Drafting stays blocked", () => {
    const base = successResult();
    const document = base.agent_results.find((item) => item.agent === "document")!;
    const result = successResult({
      orchestration_status: "error",
      final_output: null,
      human_review_required: false,
      agent_results: [
        document,
        {
          agent: "research",
          status: "error",
          output: null,
          error: "Research evidence reasoning failed",
          warnings: [],
          metadata: {
            reason: "reasoning_invalid_model_response",
            validation_category: "completion_truncated",
            attempts: 2,
          },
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
        code: "research_output_limit_exceeded",
        message: "Research synthesis was cut off at the output limit before a complete structured result was available.",
        retryable: true,
        agent: "research",
        next_step: "Retry later or narrow the research question; the validated Document result is preserved.",
        diagnostic_id: "research-746714e93a0b",
      }],
    });
    const html = renderToStaticMarkup(<ResultWorkspace result={result} providedInputs={{}} />);
    expect(html).toContain("Available partial results");
    expect(html).toContain("Source-grounded analysis");
    expect(html).toContain("Research response was cut off at the output limit");
    expect(html).toContain("No final deliverable was returned");
    expect(html).not.toContain("Copy draft");
  });

  it("renders a specific Research truncation headline", () => {
    const result = successResult({
      orchestration_status: "error",
      final_output: null,
      errors: [{
        stage: "research",
        code: "research_output_limit_exceeded",
        message: "Research synthesis was cut off at the output limit before a complete structured result was available.",
        retryable: true,
        agent: "research",
        next_step: "Retry later or narrow the research question; the validated Document result is preserved.",
        diagnostic_id: "research-746714e93a0b",
      }],
    });
    const html = renderToStaticMarkup(<ExecutionFailure result={result} />);
    expect(html).toContain("Research response was cut off at the output limit");
    expect(html).toContain("research-746714e93a0b");
    expect(html).toContain("partial structured analysis exists");
    expect(html).toContain("validated Document result is preserved");
  });
});
