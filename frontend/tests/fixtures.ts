import type { AgentResult, TaskExecutionResult } from "@/lib/contracts";

const agent = (name: AgentResult["agent"], output: unknown, durationMs: number | null = 12): AgentResult => ({
  agent: name,
  status: "success",
  output: JSON.stringify(output),
  error: null,
  warnings: [],
  metadata: { output_schema: `${name[0].toUpperCase()}${name.slice(1)}Output` },
  duration_ms: durationMs,
});

export function successResult(overrides: Partial<TaskExecutionResult> = {}): TaskExecutionResult {
  const documentOutput = {
    documents_processed: 1,
    sources: [{ id: "input-1", kind: "inline", format: "json", filename: null, extracted_text: "Synthetic fact", truncated: false }],
    warnings: [],
    extraction_errors: [],
    reasoning: {
      summary: "Internal facts reviewed.",
      evidence: [{ source_id: "input-1", source_name: "Provided inputs", source_type: "inline", locator: "facts[0]", fact: "Synthetic fact", basis: "source" }],
      missing_information: ["Approval date"],
      uncertainties: [],
      warnings: [],
    },
    reasoning_metadata: { total_tokens: 21 },
  };
  const researchOutput = {
    summary: "Public guidance reviewed.",
    evidence: [{ source_id: "web-1", title: "Synthetic regulator guidance", url: "https://example.test/guidance", locator: null, fact: "A review is required.", basis: "source_fact" }],
    sources: [{ source_id: "web-1", title: "Synthetic regulator guidance", url: "https://example.test/guidance", quality_hint: "official", fetched: true }],
    unresolved_questions: [],
    conflicting_information: [],
    warnings: [],
    metadata: { planner_total_tokens: 10, reasoning_total_tokens: 20 },
  };
  const draftingOutput = {
    title: "Synthetic compliance briefing",
    draft_type: "briefing",
    audience: "Engagement lead",
    draft: "Review the outstanding ownership confirmation before approval.",
    key_points: ["Ownership confirmation remains outstanding."],
    evidence_used: [{ origin: "document", source_id: "input-1", claim: "Ownership confirmation is outstanding." }],
    assumptions: [],
    unresolved_items: ["Confirm approval date."],
    warnings: [],
    human_review_required: true,
    external_action_taken: false,
    metadata: { total_tokens: 42 },
  };
  return {
    task_id: "test-task",
    task_reference: `sha256:${"a".repeat(64)}`,
    classification: {
      trigger: "internal",
      recurrence: "one_time",
      information_dependency: "hybrid",
      beneficiary: "regulatory_facing",
      execution_complexity: "sequential",
    },
    route: {
      agents: ["document", "research", "drafting"],
      reasoning: "Internal records, public guidance and a written briefing are required.",
      router_version: "router-v0.4",
    },
    router_version: "router-v0.4",
    execution_mode: "executable_now",
    orchestration_status: "success",
    agent_results: [
      agent("document", documentOutput),
      agent("research", researchOutput, null),
      agent("drafting", draftingOutput),
    ],
    final_output: JSON.stringify(draftingOutput),
    human_review_required: true,
    warnings: [],
    warning_details: [],
    errors: [],
    safe_execution_metadata: {
      task_sha256: "a".repeat(64),
      selected_agents: ["document", "research", "drafting"],
      executed_agents: ["document", "research", "drafting"],
      supported_agents: ["document", "research", "drafting"],
      provided_input_count: 1,
      provided_file_count: 0,
      external_action_taken: false,
      state_scope: "request",
      workflow_duration_ms: null,
    },
    ...overrides,
  };
}
