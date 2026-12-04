import { parseAgentOutput } from "@/lib/agent-output";
import type { TaskExecutionError, TaskExecutionResult } from "@/lib/contracts";
import { safeErrorMessage } from "@/lib/errors";
import { humanize } from "@/lib/format";

const HEADLINES: Record<string, string> = {
  document_extraction_failed: "No readable document content",
  document_retrieval_failed: "Document sections could not be assembled",
  document_context_preparation_failed: "Document context could not be prepared",
  document_provider_authentication: "Document provider authentication failed",
  document_provider_rate_limit: "Document provider rate limit reached",
  document_provider_timeout: "Document provider timed out",
  document_provider_unavailable: "Document provider unavailable",
  document_output_limit_exceeded: "Document analysis output limit reached",
  document_invalid_model_response: "Document analysis could not be validated",
  document_internal_error: "Internal document error",
  document_failed: "Document analysis did not complete",
  research_failed: "Research did not complete",
  research_provider_authentication: "Research provider authentication failed",
  research_provider_rate_limit: "Research provider rate limit reached",
  research_provider_timeout: "Research provider timed out",
  research_provider_unavailable: "Research provider unavailable",
  research_evidence_unavailable: "No usable public research evidence",
  research_output_limit_exceeded: "Research response was cut off at the output limit",
  research_json_parse_failed: "Research response was not valid JSON",
  research_schema_validation_failed: "Research response did not match the required schema",
  research_evidence_validation_failed: "Research citations failed evidence validation",
  research_partial_evidence: "Research retained only validated partial evidence",
  research_invalid_model_response: "Research evidence could not be validated",
  research_context_preparation_failed: "Research context could not be prepared",
  research_internal_error: "Internal research error",
  drafting_failed: "Drafting did not complete",
  drafting_context_preparation_failed: "Drafting context could not be prepared",
  drafting_provider_authentication: "Drafting provider authentication failed",
  drafting_provider_rate_limit: "Drafting provider rate limit reached",
  drafting_provider_timeout: "Drafting provider timed out",
  drafting_provider_unavailable: "Drafting provider unavailable",
  drafting_output_limit_exceeded: "Drafting response was incomplete",
  drafting_invalid_model_response: "Drafting response could not be validated",
  drafting_internal_error: "Internal drafting error",
  routing_failed: "Weave could not select a supported workflow",
  invalid_route: "Weave could not select a supported workflow",
  classification_failed: "Weave could not classify the request",
  unexpected_orchestration_error: "Workflow orchestration failed",
};

function producedResult(result: TaskExecutionResult): string {
  const document = result.agent_results
    .map((item) => (item.agent === "document" ? parseAgentOutput(item) : null))
    .find((item) => item?.kind === "document");
  if (document?.kind === "document") {
    const sources = document.value.sources.length;
    const failed = document.value.extraction_errors.length;
    if (sources && document.value.reasoning) {
      return `${sources} source document(s) were extracted and a partial structured analysis exists, but execution still reported an error. Check the evidence and limitations before relying on it.`;
    }
    if (sources) {
      return `${sources} source document(s) were extracted${failed ? `; ${failed} attachment(s) failed extraction` : ""}. No validated final analysis was produced. The extracted evidence is preserved below.`;
    }
  }
  return "No validated final result was produced.";
}

function nextStep(error: TaskExecutionError): string {
  if (error.next_step) return error.next_step;
  if (error.code.includes("provider")) return "Retry the task. If the failure repeats, check the provider configuration and connection.";
  if (error.stage === "document") return "Check the attachment and extracted evidence, then retry with a readable document.";
  return "Review the workflow diagnostics before retrying.";
}

export function ExecutionFailure({ result }: { result: TaskExecutionResult }) {
  if (!result.errors.length) return null;
  const primary = result.errors[0];
  const headline = HEADLINES[primary.code] ?? "Workflow did not complete";
  return (
    <section className="execution-failure" aria-labelledby="execution-failure-title" role="alert">
      <p className="overline">Execution failure</p>
      <h2 id="execution-failure-title">{headline}</h2>
      <p className="failure-summary">{safeErrorMessage(primary.stage, primary.code, primary.message)}</p>
      <dl>
        <div><dt>Failed stage</dt><dd>{humanize(primary.stage)}</dd></div>
        <div><dt>Result produced</dt><dd>{producedResult(result)}</dd></div>
        <div><dt>Next step</dt><dd>{nextStep(primary)}</dd></div>
        <div><dt>Diagnostic reference</dt><dd>{primary.diagnostic_id ? <code>{primary.diagnostic_id}</code> : "Not issued for this failure category"}</dd></div>
      </dl>
      {primary.retryable && <p className="failure-retry">This failure category may be transient. Check task history before resubmitting to avoid duplicate work.</p>}
      {result.errors.length > 1 && (
        <details>
          <summary>Additional failure records</summary>
          <ul>{result.errors.slice(1).map((error, index) => <li key={`${error.code}-${index}`}><strong>{humanize(error.stage)} · {humanize(error.code)}</strong><span>{safeErrorMessage(error.stage, error.code, error.message)}</span></li>)}</ul>
        </details>
      )}
    </section>
  );
}
