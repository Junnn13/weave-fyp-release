export type AgentName = "document" | "research" | "drafting";
export type AgentStatus = "success" | "skipped" | "blocked" | "error";
export type ExecutionMode =
  | "executable_now"
  | "integration_required"
  | "human_required"
  | "outside_scope";
export type OrchestrationStatus = "success" | "blocked" | "error" | "outside_scope";
export type WarningOrigin = "orchestration" | AgentName;

export interface TaskRequest {
  output_format?: import("@/lib/artifacts").OutputFormat;
  task_id: string;
  task_text: string;
  execution_mode: ExecutionMode;
  provided_inputs: Record<string, unknown>;
  provided_files: [];
  upload_ids?: string[];
  metadata: Record<string, unknown>;
}

export interface UploadedDocument {
  id: string;
  filename: string;
  size_bytes: number;
  media_type: string;
  created_at: number;
  expires_at: number;
  associated_task_count?: number;
  processing?: {
    status: "extracted" | "failed" | "accepted_not_processed";
    extracted: boolean;
    retrieved: boolean;
    cited: boolean;
    extraction_error_codes: string[];
  };
}

export interface ClassificationResult {
  trigger: "external" | "internal";
  recurrence: "one_time" | "recurring" | "ad_hoc_recurring";
  information_dependency: "external_only" | "internal_only" | "hybrid";
  beneficiary: "client_facing" | "internal" | "regulatory_facing";
  execution_complexity: "atomic" | "sequential" | "conditional";
}

export interface RouteDecision {
  agents: AgentName[];
  reasoning: string;
  router_version: string | null;
}

export interface AgentResult {
  agent: AgentName;
  status: AgentStatus;
  output: string | null;
  error: string | null;
  warnings: string[];
  metadata: Record<string, unknown>;
  duration_ms: number | null;
}

export interface WarningAttribution {
  message: string;
  origin: WarningOrigin;
  reported_by: WarningOrigin[];
}

export interface TaskExecutionError {
  stage: "validation" | "classification" | "routing" | "orchestration" | AgentName;
  code: string;
  message: string;
  retryable: boolean;
  agent: AgentName | null;
  next_step?: string | null;
  diagnostic_id?: string | null;
}

export interface SafeExecutionMetadata {
  task_sha256: string;
  selected_agents: AgentName[];
  executed_agents: AgentName[];
  supported_agents: AgentName[];
  provided_input_count: number;
  provided_file_count: number;
  external_action_taken: boolean;
  state_scope: string;
  workflow_duration_ms: number | null;
}

export interface TaskExecutionResult {
  task_id: string;
  task_reference: string;
  classification: ClassificationResult | null;
  route: RouteDecision | null;
  router_version: string;
  execution_mode: ExecutionMode;
  orchestration_status: OrchestrationStatus;
  agent_results: AgentResult[];
  final_output: string | null;
  human_review_required: boolean;
  warnings: string[];
  warning_details: WarningAttribution[];
  errors: TaskExecutionError[];
  safe_execution_metadata: SafeExecutionMetadata;
}

export interface DocumentOutput {
  documents_processed: number;
  sources: Array<{
    id: string;
    kind: "inline" | "file";
    format: string;
    filename: string | null;
    extracted_text: string;
    truncated: boolean;
  }>;
  warnings: string[];
  extraction_errors: Array<{ id: string; code: string; message: string }>;
  analysis_error?: null | {
    code: string;
    message: string;
    retryable: boolean;
    diagnostic_id?: string | null;
    attempts?: number | null;
  };
  reasoning: null | {
    summary: string;
    relevant_facts?: Array<{
      statement: string;
      basis: "source" | "inference";
      source_ids: string[];
    }>;
    evidence: Array<{
      source_id: string;
      source_name: string;
      source_type: "inline" | "file";
      locator: string;
      fact: string;
      basis: "source" | "inference";
    }>;
    missing_information: string[];
    uncertainties: string[];
    warnings: string[];
  };
  reasoning_metadata: null | Record<string, unknown>;
}

export interface ResearchOutput {
  summary: string;
  findings?: Array<{ statement: string; supporting_source_ids: string[]; basis: "source_fact" | "inference"; confidence: string }>;
  internal_sources?: Array<{ reference_id: string; origin: "document" | "provided_input"; source_id: string; facts: string[] }>;
  finding_provenance?: Array<{
    finding_index: number;
    kind: "internal_fact" | "external_fact" | "combined_inference" | "external_inference" | "unreferenced_inference";
    internal_reference_ids: string[];
    external_source_ids: string[];
  }>;
  evidence: Array<{
    source_id: string;
    title: string;
    url: string;
    locator: string | null;
    fact: string;
    basis: "source_fact" | "inference";
  }>;
  sources: Array<{
    source_id: string;
    title: string;
    url: string;
    quality_hint: string;
    fetched: boolean;
    search_title?: string | null;
    search_url?: string | null;
    retrieved_url?: string | null;
    fetch_error?: string | null;
    content_type?: string | null;
    content_truncated?: boolean;
    page_count?: number | null;
    pages_extracted?: number | null;
    publisher_jurisdiction?: string | null;
    publisher_regulator?: string | null;
    jurisdiction_basis?: string | null;
  }>;
  unresolved_questions: string[];
  conflicting_information: Array<{ description: string; source_ids: string[] }>;
  warnings: string[];
  metadata: Record<string, unknown>;
}

export interface DraftingOutput {
  title: string;
  draft_type: string;
  audience: string;
  draft: string;
  key_points: string[];
  evidence_used: Array<{
    origin: "task" | "provided_input" | "document" | "research";
    source_id: string;
    claim: string;
  }>;
  assumptions: string[];
  unresolved_items: string[];
  warnings: string[];
  human_review_required: true;
  external_action_taken: false;
  metadata: Record<string, unknown>;
}

export type ParsedAgentOutput =
  | { kind: "document"; value: DocumentOutput }
  | { kind: "research"; value: ResearchOutput }
  | { kind: "drafting"; value: DraftingOutput }
  | { kind: "text"; value: string };
