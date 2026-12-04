import type {
  AgentResult,
  DocumentOutput,
  DraftingOutput,
  ParsedAgentOutput,
  ResearchOutput,
} from "@/lib/contracts";

function record(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

export function parseAgentOutput(result: AgentResult): ParsedAgentOutput | null {
  if (!result.output) return null;
  let value: unknown;
  try {
    value = JSON.parse(result.output);
  } catch {
    return { kind: "text", value: result.output };
  }
  const data = record(value);
  if (!data) return { kind: "text", value: result.output };

  if (
    result.agent === "document" &&
    Array.isArray(data.sources) &&
    Array.isArray(data.warnings) &&
    Array.isArray(data.extraction_errors) &&
    (data.reasoning === null || (
      !!data.reasoning && typeof data.reasoning === "object" &&
      Array.isArray((data.reasoning as Record<string, unknown>).evidence) &&
      Array.isArray((data.reasoning as Record<string, unknown>).missing_information) &&
      Array.isArray((data.reasoning as Record<string, unknown>).uncertainties)
    ))
  ) {
    return { kind: "document", value: data as unknown as DocumentOutput };
  }
  if (
    result.agent === "research" &&
    Array.isArray(data.sources) &&
    Array.isArray(data.evidence) &&
    Array.isArray(data.unresolved_questions) &&
    Array.isArray(data.conflicting_information) &&
    Array.isArray(data.warnings) &&
    !!data.metadata && typeof data.metadata === "object"
  ) {
    return { kind: "research", value: data as unknown as ResearchOutput };
  }
  if (
    result.agent === "drafting" &&
    typeof data.draft === "string" &&
    Array.isArray(data.evidence_used) &&
    Array.isArray(data.unresolved_items) &&
    Array.isArray(data.warnings) &&
    !!data.metadata && typeof data.metadata === "object"
  ) {
    return { kind: "drafting", value: data as unknown as DraftingOutput };
  }
  return { kind: "text", value: result.output };
}

export function displayFinalOutput(results: AgentResult[], fallback: string | null): string | null {
  const drafting = results.find((item) => item.agent === "drafting" && item.status === "success");
  if (drafting) {
    const parsed = parseAgentOutput(drafting);
    if (parsed?.kind === "drafting") return parsed.value.draft;
  }
  const last = results.filter((item) => item.status === "success").at(-1);
  if (last && last.output === fallback) {
    const parsed = parseAgentOutput(last);
    if (parsed?.kind === "research") return parsed.value.summary;
    if (parsed?.kind === "document") return parsed.value.reasoning?.summary ?? fallback;
  }
  return fallback;
}

export function publicSourceUrl(value: string): string | null {
  try {
    const url = new URL(value);
    return ["http:", "https:"].includes(url.protocol) && !url.username && !url.password ? url.href : null;
  } catch { return null; }
}
