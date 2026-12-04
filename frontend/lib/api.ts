import { operationError, responseFailure } from "@/lib/errors";
import type { TaskExecutionResult, TaskRequest } from "@/lib/contracts";

export type ApiFailureKind =
  | "authentication"
  | "gateway"
  | "boundary"
  | "validation"
  | "overloaded"
  | "server"
  | "network"
  | "cancelled"
  | "malformed";

export class ApiFailure extends Error {
  constructor(
    public readonly kind: ApiFailureKind,
    message: string,
    public readonly retryAfterSeconds: number | null = null,
  ) {
    super(message);
    this.name = "ApiFailure";
  }
}

export function buildTaskRequest(input: {
  taskId: string;
  taskText: string;
  providedInputs: Record<string, unknown>;
  uploadIds?: string[];
  outputFormat?: import("@/lib/artifacts").OutputFormat;
}): TaskRequest {
  return {
    ...(input.outputFormat ? {output_format:input.outputFormat} : {}),
    task_id: input.taskId.trim(),
    task_text: input.taskText.trim(),
    execution_mode: "executable_now",
    provided_inputs: input.providedInputs,
    provided_files: [],
    ...(input.uploadIds?.length ? { upload_ids: input.uploadIds } : {}),
    metadata: { source: "weave-browser-workspace" },
  };
}

export function isTaskExecutionResult(value: unknown): value is TaskExecutionResult {
  if (!value || typeof value !== "object") return false;
  const candidate = value as Record<string, unknown>;
  const statuses = ["success", "blocked", "error", "outside_scope"];
  const agentNames = ["document", "research", "drafting"];
  const agentStatuses = ["success", "skipped", "blocked", "error"];
  const classification = candidate.classification;
  const validClassification = classification === null || (
    !!classification &&
    typeof classification === "object" &&
    ["trigger", "recurrence", "information_dependency", "beneficiary", "execution_complexity"]
      .every((key) => typeof (classification as Record<string, unknown>)[key] === "string")
  );
  const route = candidate.route;
  const validRoute = route === null || (
    !!route &&
    typeof route === "object" &&
    Array.isArray((route as Record<string, unknown>).agents) &&
    ((route as Record<string, unknown>).agents as unknown[]).every((agent) => agentNames.includes(String(agent))) &&
    typeof (route as Record<string, unknown>).reasoning === "string" &&
    (["string", "undefined"].includes(typeof (route as Record<string, unknown>).router_version) ||
      (route as Record<string, unknown>).router_version === null)
  );
  const agents = candidate.agent_results;
  const validAgents = Array.isArray(agents) && agents.every((item) => {
    if (!item || typeof item !== "object") return false;
    const result = item as Record<string, unknown>;
    return (
      agentNames.includes(String(result.agent)) &&
      agentStatuses.includes(String(result.status)) &&
      (result.output === null || typeof result.output === "string") &&
      (result.error === null || typeof result.error === "string") &&
      Array.isArray(result.warnings) &&
      !!result.metadata && typeof result.metadata === "object" &&
      (result.duration_ms === null || typeof result.duration_ms === "number")
    );
  });
  const metadata = candidate.safe_execution_metadata;
  const validMetadata = !!metadata && typeof metadata === "object" &&
    typeof (metadata as Record<string, unknown>).external_action_taken === "boolean" &&
    typeof (metadata as Record<string, unknown>).state_scope === "string" &&
    ((metadata as Record<string, unknown>).workflow_duration_ms === null ||
      typeof (metadata as Record<string, unknown>).workflow_duration_ms === "number") &&
    ["selected_agents", "executed_agents", "supported_agents"].every((key) =>
      Array.isArray((metadata as Record<string, unknown>)[key]),
    );
  const warningDetails = candidate.warning_details;
  const validWarningDetails = Array.isArray(warningDetails) && warningDetails.every((item) => {
    if (!item || typeof item !== "object") return false;
    const detail = item as Record<string, unknown>;
    return typeof detail.message === "string" && typeof detail.origin === "string" && Array.isArray(detail.reported_by);
  });
  const errors = candidate.errors;
  const validErrors = Array.isArray(errors) && errors.every((item) => {
    if (!item || typeof item !== "object") return false;
    const error = item as Record<string, unknown>;
    return typeof error.stage === "string" && typeof error.code === "string" &&
      typeof error.message === "string" && typeof error.retryable === "boolean";
  });
  return (
    typeof candidate.task_id === "string" &&
    typeof candidate.task_reference === "string" &&
    typeof candidate.router_version === "string" &&
    statuses.includes(String(candidate.orchestration_status)) &&
    validClassification &&
    validRoute &&
    validAgents &&
    Array.isArray(candidate.warnings) && candidate.warnings.every((warning) => typeof warning === "string") &&
    validWarningDetails &&
    validErrors &&
    (candidate.final_output === null || typeof candidate.final_output === "string") &&
    typeof candidate.human_review_required === "boolean" &&
    validMetadata
  );
}

export async function executeTask(
  request: TaskRequest,
  fetcher: typeof fetch = fetch,
  signal?: AbortSignal,
  endpoint = "/api/weave/execute",
): Promise<TaskExecutionResult> {
  let response: Response;
  try {
    response = await fetcher(endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(request),
      signal,
      redirect:"manual",
    });
  } catch (error) {
    if ((error instanceof DOMException && error.name === "AbortError") || signal?.aborted) {
      throw new ApiFailure("cancelled", "The browser request was cancelled.");
    }
    throw new ApiFailure(
      "network",
      "Weave could not connect to the task service. Check your connection and task history before retrying, as submitted work may still be running.",
    );
  }

  const failure=await responseFailure(response,"task");
  if(["authentication","gateway","boundary","network"].includes(failure.kind))throw new ApiFailure(failure.kind,failure.message);

  let body: unknown;
  try {
    body = await response.json();
  } catch {
    if (signal?.aborted) throw new ApiFailure("cancelled", "The browser request was cancelled.");
    if (!response.ok && ![422, 503, 502].includes(response.status)) {
      throw new ApiFailure("server", "The backend could not complete the request safely.");
    }
    throw new ApiFailure("malformed", "The backend returned an unreadable response.");
  }

  if (response.status === 422) {
    throw new ApiFailure("validation", operationError(response.status, "task"));
  }
  if (response.status === 503) {
    const retryAfter = Number.parseInt(response.headers.get("Retry-After") ?? "", 10);
    throw new ApiFailure(
      "overloaded",
      operationError(response.status, "task"),
      Number.isFinite(retryAfter) ? retryAfter : null,
    );
  }
  if (response.status === 502) {
    throw new ApiFailure(
      "network",
      "Weave could not connect to the task service. Check your connection and task history before retrying, as submitted work may still be running.",
    );
  }
  if (!response.ok) {
    throw new ApiFailure("server", "The backend could not complete the request safely.");
  }
  if (!isTaskExecutionResult(body)) {
    throw new ApiFailure("malformed", "The backend response did not match the Weave result contract.");
  }
  return body;
}

export async function checkBackend(fetcher: typeof fetch = fetch): Promise<boolean> {
  try {
    const response = await fetcher("/api/weave/health", { cache: "no-store" });
    if (!response.ok) return false;
    const body = (await response.json()) as { status?: unknown };
    return body.status === "ok";
  } catch {
    return false;
  }
}
