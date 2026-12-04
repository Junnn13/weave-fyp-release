import { executionError } from "@/lib/errors";
import type { TaskExecutionResult } from "@/lib/contracts";
import { parseAgentOutput, publicSourceUrl } from "@/lib/agent-output";
import { humanize } from "@/lib/format";
import { summarizeWarnings } from "@/lib/warnings";

export function EvidenceInspector({
  result,
  providedInputs,
}: {
  result: TaskExecutionResult;
  providedInputs: Record<string, unknown>;
}) {
  const outputs = result.agent_results.map(parseAgentOutput).filter(Boolean);
  const document = outputs.find((item) => item?.kind === "document");
  const research = outputs.find((item) => item?.kind === "research");
  const drafting = outputs.find((item) => item?.kind === "drafting");
  const documentValue = document?.kind === "document" ? document.value : null;
  const researchValue = research?.kind === "research" ? research.value : null;
  const draftingValue = drafting?.kind === "drafting" ? drafting.value : null;

  const hasEvidence =
    Object.keys(providedInputs).length > 0 ||
    !!documentValue?.reasoning?.evidence.length ||
    !!documentValue?.sources.length ||
    !!researchValue?.evidence.length ||
    !!researchValue?.sources.length ||
    !!researchValue?.internal_sources?.length ||
    !!draftingValue?.evidence_used.length;

  return (
    <section className="evidence-section" aria-labelledby="evidence-title">
      <div className="section-heading compact">
        <div>
          <p className="overline">Evidence</p>
          <h2 id="evidence-title">Provenance record</h2>
        </div>
        <span className="evidence-caveat">Source lineage, not legal verification</span>
      </div>

      {!hasEvidence && (
        <div className="empty-evidence">
          <strong>No evidence details were returned.</strong>
          <p>The result may still contain an outcome, but there are no source records to inspect.</p>
        </div>
      )}

      <div className="evidence-groups">
        {documentValue && <article className="evidence-group"><header><span>Document</span><h3>Extracted source text</h3></header>
          {documentValue.sources.map((source) => <details key={source.id}><summary>{source.filename ?? source.id} · {source.format}{source.truncated ? " · Truncated" : ""}</summary><p>Source ID: {source.id}</p><pre className="extracted-source-text">{source.extracted_text || "Full extracted source text was not retained in task history. Review the saved evidence excerpts below."}</pre></details>)}
          {documentValue.extraction_errors.map((error) => <p role="alert" key={error.id}>{error.id}: {executionError("document",error.code)}</p>)}
          {summarizeWarnings(documentValue.warnings).map((warning, index) => <p key={index}>{warning.text}{warning.count > 1 ? ` (${warning.count} page notices)` : ""}</p>)}
        </article>}
        {Object.keys(providedInputs).length > 0 && (
          <article className="evidence-group">
            <header><span>Internal</span><h3>Provided inputs</h3></header>
            <dl className="input-records">
              {Object.entries(providedInputs).map(([key, value]) => (
                <div key={key}>
                  <dt>{humanize(key)}</dt>
                  <dd>{typeof value === "string" ? value : JSON.stringify(value)}</dd>
                </div>
              ))}
            </dl>
          </article>
        )}

        {documentValue?.reasoning && (
          <article className="evidence-group">
            <header><span>Document</span><h3>Extracted evidence</h3></header>
            <ul className="evidence-list">
              {documentValue.reasoning.evidence.map((item, index) => (
                <li key={`${item.source_id}-${index}`}>
                  <div><strong>{item.source_name}</strong><span>{item.source_id} · {item.locator}</span></div>
                  <p>{item.fact}</p>
                  <small>{item.basis === "inference" ? "Inference from source" : "Source fact"}</small>
                </li>
              ))}
            </ul>
          </article>
        )}

        {researchValue && (
          <article className="evidence-group">
            <header><span>Research</span><h3>Public evidence</h3></header>
            <ul className="evidence-list">
              {researchValue.evidence.map((item, index) => (
                <li key={`${item.source_id}-${index}`}>
                  <div>
                    <strong>{item.title}</strong>
                    <span>{item.source_id}{item.locator ? ` · ${item.locator}` : ""}</span>
                  </div>
                  <p>{item.fact}</p>
                  {publicSourceUrl(item.url) && <a href={publicSourceUrl(item.url)!} target="_blank" rel="noreferrer">Open public source <span aria-hidden="true">↗</span></a>}
                </li>
              ))}
            </ul>
            <h3>Retrieved source records</h3>
            <ul className="evidence-list">
              {researchValue.sources.map((source) => <li key={source.source_id}>
                <div><strong>{source.title}</strong><span>{source.source_id} · {humanize(source.quality_hint)}</span></div>
                <p>{source.fetched ? "Fetched" : "Unavailable or omitted"}{source.fetch_error ? " · Retrieval failed; check the source link or retry research later" : ""} · {source.content_type ?? "Content type not reported"}</p>
                {source.publisher_jurisdiction && <p>Publisher context: {source.publisher_jurisdiction}{source.publisher_regulator ? ` · ${source.publisher_regulator}` : ""}. This does not verify legal applicability.</p>}
                {source.page_count != null && <p>PDF: {source.pages_extracted ?? "Unknown"} pages extracted of {source.page_count}. {source.content_truncated ? "Fetched text is incomplete." : ""}</p>}
                {source.content_type === "application/pdf" && <p>Extraction counts do not show which pages reached synthesis. Inspect returned locators and context-omission warnings.</p>}
                {publicSourceUrl(source.url) && <a href={publicSourceUrl(source.url)!} target="_blank" rel="noreferrer">{source.url}</a>}
                {source.search_url && source.search_url !== source.url && <p>Search URL: {source.search_url}</p>}
              </li>)}
            </ul>
          </article>
        )}

        {!!researchValue?.internal_sources?.length && (
          <article className="evidence-group">
            <header><span>Internal</span><h3>Research record references</h3></header>
            <p>Supplied records are not regulatory authority.</p>
            <ul className="evidence-list">
              {researchValue.internal_sources.map((source) => <li key={source.reference_id}>
                <div><strong>{source.reference_id}</strong><span>{humanize(source.origin)} · {source.source_id}</span></div>
                {source.facts.map((fact, index) => <p key={index}>{fact}</p>)}
              </li>)}
            </ul>
          </article>
        )}

        {!!researchValue?.finding_provenance?.length && (
          <article className="evidence-group">
            <header><span>Research</span><h3>Finding origins</h3></header>
            <p>Combined conclusions are inferences requiring human review.</p>
            <ul className="evidence-list">
              {researchValue.finding_provenance.map((item) => <li key={item.finding_index}>
                <strong>{humanize(item.kind)}</strong>
                <p>{researchValue.findings?.[item.finding_index]?.statement}</p>
                {item.internal_reference_ids.length > 0 && <p>Internal: {item.internal_reference_ids.join(", ")}</p>}
                {item.external_source_ids.length > 0 && <p>External: {item.external_source_ids.join(", ")}</p>}
              </li>)}
            </ul>
          </article>
        )}

        {draftingValue?.evidence_used.length ? (
          <article className="evidence-group">
            <header><span>Draft</span><h3>Claims used</h3></header>
            <ul className="claim-list">
              {draftingValue.evidence_used.map((item, index) => (
                <li key={`${item.source_id}-${index}`}>
                  <span>{humanize(item.origin)} · {item.source_id}</span>
                  <p>{item.claim}</p>
                </li>
              ))}
            </ul>
          </article>
        ) : null}
      </div>

      {(documentValue?.reasoning?.missing_information.length ||
        documentValue?.reasoning?.uncertainties.length ||
        researchValue?.unresolved_questions.length ||
        draftingValue?.unresolved_items.length) ? (
        <div className="open-questions">
          <h3>Uncertainty and missing information</h3>
          <ul>
            {documentValue?.reasoning?.missing_information.map((item) => <li key={`missing-${item}`}>{item}</li>)}
            {documentValue?.reasoning?.uncertainties.map((item) => <li key={`uncertain-${item}`}>{item}</li>)}
            {researchValue?.unresolved_questions.map((item) => <li key={`question-${item}`}>{item}</li>)}
            {draftingValue?.unresolved_items.map((item) => <li key={`draft-${item}`}>{item}</li>)}
          </ul>
        </div>
      ) : null}
    </section>
  );
}
