import { safeErrorMessage } from "@/lib/errors";
import type { TaskExecutionResult } from "@/lib/contracts";
import { humanize } from "@/lib/format";
import { summarizeWarnings } from "@/lib/warnings";

export function Diagnostics({ result }: { result: TaskExecutionResult }) {
  const hasIssues = result.errors.length > 0 || result.warnings.length > 0;
  return (
    <section className="diagnostics-section" aria-labelledby="diagnostics-title">
      <div className="section-heading compact">
        <div>
          <p className="overline">Review notes</p>
          <h2 id="diagnostics-title">Warnings and diagnostics</h2>
        </div>
      </div>

      {!hasIssues && <p className="quiet-note">No controlled errors or workflow warnings were returned.</p>}

      {result.errors.length > 0 && (
        <div className="diagnostic-list error-list">
          {result.errors.map((error, index) => (
            <article key={`${error.code}-${index}`}>
              <span>{humanize(error.stage)} · {humanize(error.code)}</span>
              <strong>{safeErrorMessage(error.stage,error.code,error.message)}</strong>
              {error.next_step && <small>Next step: {error.next_step}</small>}
              <small>{error.retryable ? "This failure category may be transient; a later retry may succeed." : "Review the request or returned evidence before retrying."}</small>
              {error.diagnostic_id && <small>Diagnostic reference: <code>{error.diagnostic_id}</code></small>}
            </article>
          ))}
        </div>
      )}

      {result.warnings.length > 0 && (
        <div className="diagnostic-list warning-list">
          {summarizeWarnings(result.warnings).slice(0, 20).map((warning, index) => {
            const detail = result.warning_details.find((item) => item.message === warning.text);
            return (
              <article key={`${warning.text}-${index}`}>
                <span>{detail ? `Origin · ${humanize(detail.origin)}` : "Workflow warning"}</span>
                <strong>{warning.text}</strong>
                {warning.count > 1 && <small>{warning.count} matching notices.</small>}
                {detail?.reported_by.length ? (
                  <small>Also reported by {detail.reported_by.map(humanize).join(", ")}.</small>
                ) : null}
              </article>
            );
          })}
          {summarizeWarnings(result.warnings).length > 20 && <p className="quiet-note">Additional distinct warnings remain in the saved task record.</p>}
        </div>
      )}

      <div className="safety-ledger">
        <div><span>External action</span><strong>{result.safe_execution_metadata.external_action_taken ? "Reported as taken" : "None taken"}</strong></div>
        <div><span>State scope</span><strong>{humanize(result.safe_execution_metadata.state_scope)}</strong></div>
        <div><span>Request reference</span><code>{result.task_reference}</code></div>
      </div>
      <p className="safety-note">Weave prepares reviewable outputs only. It does not send, publish, file, or update an external system.</p>
    </section>
  );
}
