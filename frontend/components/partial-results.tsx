import type { TaskExecutionResult } from "@/lib/contracts";
import { parseAgentOutput, publicSourceUrl } from "@/lib/agent-output";

function bounded(items: string[] | undefined, limit: number): string[] {
  return (items ?? []).filter((item) => typeof item === "string" && item.trim()).slice(0, limit);
}

export function PartialResults({ result }: { result: TaskExecutionResult }) {
  if (!result.errors.length && result.orchestration_status === "success") return null;

  const outputs = result.agent_results.map(parseAgentOutput).filter(Boolean);
  const document = outputs.find((item) => item?.kind === "document" && item.value.reasoning);
  const research = outputs.find((item) => item?.kind === "research" && item.value.summary);
  const documentValue = document?.kind === "document" ? document.value : null;
  const researchValue = research?.kind === "research" ? research.value : null;
  const hasPartial = !!documentValue || !!researchValue;
  const failedStages = Array.from(new Set(result.errors.map((error) => error.stage)));
  const researchFailed = failedStages.includes("research");
  const draftingFailed = failedStages.includes("drafting");
  const checked = [
    documentValue ? `${documentValue.sources.length} uploaded source document(s) analysed` : null,
    researchValue
      ? `${researchValue.findings?.length ?? 0} validated Research finding(s) across ${researchValue.sources.length} source record(s)`
      : null,
  ].filter((item): item is string => Boolean(item));
  const uncompleted = [
    researchFailed ? "Current external information could not be fully verified." : null,
    draftingFailed ? "The requested drafted memorandum, briefing or other final artifact was not completed." : null,
    !hasPartial ? "No validated intermediate result was retained." : null,
  ].filter((item): item is string => Boolean(item));
  const stillNeeds = [
    ...(documentValue?.reasoning?.missing_information ?? []),
    ...(documentValue?.reasoning?.uncertainties ?? []),
    ...(researchValue?.unresolved_questions ?? []),
  ].filter((item) => item.trim()).slice(0, 8);
  const diagnostic = result.errors[0];

  return (
    <section className="partial-results" aria-labelledby="partial-results-title">
      <header>
        <div>
          <p className="overline">{hasPartial ? "Validated upstream work" : "Workflow incomplete"}</p>
          <h2 id="partial-results-title">{hasPartial ? "Available partial results" : "No validated partial result retained"}</h2>
        </div>
        {hasPartial && <span className="partial-badge">Not the requested final deliverable</span>}
      </header>
      <p className="partial-intro">
        {hasPartial
          ? "A later stage failed. The findings below were produced and validated by earlier agents; they are retained for review but do not make the workflow complete."
          : "A later stage failed before any validated intermediate output was retained. There is no partial finding in this saved record that can be relied upon."}
      </p>
      {hasPartial && (
        <div className="partial-caution" role="note">
          <strong>Partial — Proceed with caution</strong>
          <p>
            {researchFailed
              ? "Your uploaded documents were analysed, but current external information could not be fully verified."
              : draftingFailed
                ? "Validated analysis is retained, but the requested drafted artifact was not completed."
                : "Only validated earlier-stage work is available; the requested workflow did not finish."}
          </p>
        </div>
      )}
      {hasPartial && !!(checked.length || uncompleted.length) && (
        <div className="partial-scope-grid">
          <section>
            <h3>What Weave successfully checked</h3>
            <ul>{checked.length ? checked.map((item) => <li key={item}>{item}</li>) : <li>No validated intermediate finding was retained.</li>}</ul>
          </section>
          <section>
            <h3>What could not be completed</h3>
            <ul>{uncompleted.map((item) => <li key={item}>{item}</li>)}</ul>
          </section>
        </div>
      )}

      {!hasPartial && (
        <div className="partial-missing">
          <strong>No validated intermediate payload is available.</strong>
          <p>This saved record does not contain a validated early-stage result. Weave has not reconstructed one through an unrecorded model call, and nothing here should be treated as a completed or partial deliverable.</p>
        </div>
      )}

      {documentValue && (
        <article className="partial-card">
          <div className="partial-card-heading">
            <span>Document</span>
            <h3>Source-grounded analysis</h3>
            <small>{documentValue.sources.length} source document(s)</small>
          </div>
          {documentValue.reasoning?.summary && <p className="partial-summary">{documentValue.reasoning.summary}</p>}
          {!!documentValue.reasoning?.relevant_facts?.length && (
            <>
              <h4>Findings</h4>
              <ul className="partial-findings">
                {documentValue.reasoning.relevant_facts.slice(0, 8).map((fact, index) => (
                  <li key={index}>
                    <p>{fact.statement}</p>
                    <small>{fact.basis === "inference" ? "Inference from source" : "Source fact"}{fact.source_ids.length ? ` · ${fact.source_ids.join(", ")}` : ""}</small>
                  </li>
                ))}
              </ul>
            </>
          )}
          {!!documentValue.reasoning?.evidence.length && (
            <>
              <h4>Source locations</h4>
              <ul className="partial-locations">
                {documentValue.reasoning.evidence.slice(0, 8).map((item, index) => (
                  <li key={`${item.source_id}-${index}`}>
                    <span>{item.source_name} · {item.locator}</span>
                    <p>{item.fact}</p>
                  </li>
                ))}
              </ul>
            </>
          )}
          {!!bounded(documentValue.reasoning?.uncertainties, 6).length && (
            <div className="partial-limitations">
              <strong>Recorded uncertainty</strong>
              <ul>{bounded(documentValue.reasoning?.uncertainties, 6).map((item, index) => <li key={index}>{item}</li>)}</ul>
            </div>
          )}
        </article>
      )}

      {researchValue && (
        <article className="partial-card">
          <div className="partial-card-heading">
            <span>Research</span>
            <h3>Validated public evidence</h3>
            <small>{researchValue.sources.length} retrieved source record(s)</small>
          </div>
          {researchValue.summary && <p className="partial-summary">{researchValue.summary}</p>}
          {!!researchValue.findings?.length && (
            <>
              <h4>Findings</h4>
              <ul className="partial-findings">
                {researchValue.findings.slice(0, 8).map((finding, index) => (
                  <li key={index}>
                    <p>{finding.statement}</p>
                    <small>{finding.supporting_source_ids.join(", ")}</small>
                  </li>
                ))}
              </ul>
            </>
          )}
          {!!researchValue.evidence.length && (
            <>
              <h4>Public evidence</h4>
              <ul className="partial-locations">
                {researchValue.evidence.slice(0, 8).map((item, index) => (
                  <li key={`${item.source_id}-${index}`}>
                    <span>{item.title || item.source_id}{item.locator ? ` · ${item.locator}` : ""}</span>
                    <p>{item.fact}</p>
                    {publicSourceUrl(item.url) && <a href={publicSourceUrl(item.url)!} target="_blank" rel="noreferrer">Open public source</a>}
                  </li>
                ))}
              </ul>
            </>
          )}
          {!!bounded(researchValue.unresolved_questions, 6).length && (
            <div className="partial-limitations">
              <strong>Unresolved questions</strong>
              <ul>{bounded(researchValue.unresolved_questions, 6).map((item, index) => <li key={index}>{item}</li>)}</ul>
            </div>
          )}
        </article>
      )}

      {!!stillNeeds.length && (
        <div className="partial-limitations partial-next-checks">
          <strong>What still needs checking</strong>
          <ul>{stillNeeds.map((item) => <li key={item}>{item}</li>)}</ul>
        </div>
      )}
      {diagnostic && (
        <p className="partial-diagnostic">
          <strong>Failed stage:</strong> {diagnostic.stage} · {diagnostic.code}
          {diagnostic.diagnostic_id ? <> · <code>{diagnostic.diagnostic_id}</code></> : null}
        </p>
      )}
      <p className="partial-footnote">
        The failed stage did not produce a validated final deliverable. Review the execution failure and limitations below before relying on any partial finding.
      </p>
    </section>
  );
}
