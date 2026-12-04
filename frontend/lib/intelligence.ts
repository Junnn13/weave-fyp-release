export interface CountValue { label: string; count: number; percentage?: number | null }
export interface DimensionDistribution { key: string; labels: CountValue[] }
export interface OutcomeCounts { completed: number; partial: number; unable_to_answer: number; failed: number; unverified: number }
export interface RouteCombination { agents: string[]; key: string; count: number; outcomes: OutcomeCounts }
export interface AgentUsage { selected: number; executed: number; success: number; error: number; blocked: number; skipped: number; outcomes: OutcomeCounts }
export interface AttentionItem { task_id: string; created_at: number; task_status: string; execution_status: string | null; outcome: string; stage: string; agent: string | null; category: string; summary: string }
export interface TraceAgent { agent: string; status: string; error: string | null }
export interface TaskTrace {
  task_id: string; created_at: number; task_text: string; task_text_truncated: boolean;
  classification: Record<string, string> | null;
  route: { agents: string[]; reasoning: string | null; router_version: string | null } | null;
  executed_agents: string[]; agent_results: TraceAgent[]; fulfilment: string;
  task_status: string; execution_status: string | null; final_output_available: boolean;
}
export interface IntelligenceOverview {
  generated_at: number;
  range: { since: number | null; until: number | null; timezone: string };
  sample_size: number; truncated: boolean; retention_days: number;
  kpis: {
    tasks_classified: { value: number; denominator: number; missing: number };
    agent_execution_success: {
      value: number; successful: number; attempted: number; rate: number | null;
      errors: number; unknown: number; excluded_blocked: number; excluded_skipped: number;
    };
    multi_agent_workflows: { value: number; executed_workflows: number; proportion: number | null };
    median_execution_time: {
      value: number | null; eligible: number; missing: number;
      excluded_unexecuted: number; excluded_in_progress: number; unit: string;
    };
    tasks_fulfilled: { value: number; denominator: number; unverified: number; partial: number; failed: number; unable_to_answer: number };
    documents_processed: { value: number; accepted: number; extracted: number; retrieved: number; cited: number };
    needs_attention: { value: number; failed: number; partial: number; unable_to_answer: number };
  };
  tribe: { denominator: number; missing: number; dimensions: DimensionDistribution[] };
  fulfilment: { denominator: number; counts: OutcomeCounts };
  routes: { selected_combinations: RouteCombination[]; executed_combinations: RouteCombination[]; agents: Record<string, AgentUsage> };
  attention: AttentionItem[];
  traces: TaskTrace[];
  documents: { accepted: number; extracted: number; retrieved: number; cited: number; units: string; subset_checks: { accepted_not_extracted: number; extracted_not_accepted: number; retrieved_not_extracted: number; cited_not_extracted: number; cumulative_valid: boolean }; current_store_count: number; multi_file_tasks: number; file_types: CountValue[]; processing_failures: CountValue[]; agent_failures: CountValue[] };
  definitions: Record<string, { definition: string; denominator: string; source: string; historical: string }>;
}

const countValue = (value: unknown): value is CountValue => !!value && typeof value === "object" && typeof (value as CountValue).label === "string" && Number.isFinite((value as CountValue).count);
const outcomeCounts = (value: unknown): value is OutcomeCounts => !!value && typeof value === "object" && ["completed", "partial", "unable_to_answer", "failed", "unverified"].every((key) => Number.isFinite((value as unknown as Record<string, unknown>)[key]));

export function readIntelligence(value: unknown): IntelligenceOverview {
  if (!value || typeof value !== "object") throw new Error("Intelligence data could not be read. Refresh the overview.");
  const data = value as IntelligenceOverview;
  if (!Number.isFinite(data.sample_size) || !data.kpis || !data.tribe || !Array.isArray(data.tribe.dimensions) || !data.routes || !Array.isArray(data.routes.selected_combinations) || !Array.isArray(data.attention) || !Array.isArray(data.traces) || !data.documents) throw new Error("Intelligence data could not be read. Refresh the overview.");
  if (!["tasks_classified", "tasks_fulfilled", "documents_processed", "needs_attention"].every((key) => Number.isFinite((data.kpis as unknown as Record<string, { value: number }>)[key]?.value))) throw new Error("Intelligence KPI data could not be read.");
  const success = data.kpis.agent_execution_success;
  if (!success || !Number.isFinite(success.successful) || !Number.isFinite(success.attempted) || !Number.isFinite(success.errors) || !Number.isFinite(success.unknown) || !(success.rate === null || Number.isFinite(success.rate))) throw new Error("Agent execution KPI data could not be read.");
  const multi = data.kpis.multi_agent_workflows;
  if (!multi || !Number.isFinite(multi.value) || !Number.isFinite(multi.executed_workflows) || !(multi.proportion === null || Number.isFinite(multi.proportion))) throw new Error("Multi-agent KPI data could not be read.");
  const medianTime = data.kpis.median_execution_time;
  if (!medianTime || !Number.isFinite(medianTime.eligible) || !Number.isFinite(medianTime.missing) || !(medianTime.value === null || Number.isFinite(medianTime.value))) throw new Error("Median execution-time KPI data could not be read.");
  if (!data.tribe.dimensions.every((dimension) => typeof dimension.key === "string" && Array.isArray(dimension.labels) && dimension.labels.every(countValue))) throw new Error("TRIBE data could not be read.");
  if (!data.routes.selected_combinations.every((item) => Array.isArray(item.agents) && Number.isFinite(item.count) && outcomeCounts(item.outcomes))) throw new Error("Route data could not be read.");
  if (!data.attention.every((item) => typeof item.task_id === "string" && typeof item.category === "string")) throw new Error("Attention data could not be read.");
  if (!data.traces.every((item) => typeof item.task_id === "string" && typeof item.task_text === "string")) throw new Error("Task trace data could not be read.");
  if (![data.documents.accepted, data.documents.extracted, data.documents.retrieved, data.documents.cited].every(Number.isFinite)) throw new Error("Document insight data could not be read.");
  if (typeof data.documents.units !== "string" || !data.documents.subset_checks || typeof data.documents.subset_checks.cumulative_valid !== "boolean") throw new Error("Document coverage definitions could not be read.");
  return data;
}

export const TRIBE_DIMENSIONS: { key: string; label: string }[] = [
  { key: "trigger", label: "Trigger" },
  { key: "recurrence", label: "Recurrence" },
  { key: "information_dependency", label: "Information dependency" },
  { key: "beneficiary", label: "Beneficiary" },
  { key: "execution_complexity", label: "Execution complexity" },
];

export function routeLabel(agents: string[]): string {
  if (!agents.length) return "No executable route";
  return agents.map((agent) => agent.charAt(0).toUpperCase() + agent.slice(1)).join(" → ");
}

export function outcomeLabel(value: string): string {
  return ({ completed: "Completed", partial: "Partially completed", unable_to_answer: "Unable to answer", failed: "Failed", unverified: "Not verified" } as Record<string, string>)[value] ?? value;
}
