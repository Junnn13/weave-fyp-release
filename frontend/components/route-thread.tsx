import type { AgentName, TaskExecutionResult } from "@/lib/contracts";
import { humanize } from "@/lib/format";

const LABELS: Record<AgentName, string> = { document: "Document", research: "Research", drafting: "Drafting" };

export function RouteThread({ result }: { result: TaskExecutionResult | null }) {
  if (!result) return null;
  const classification = result.classification;
  const route = result.route?.agents ?? [];
  const tribe = classification ? [
    ["T", "Trigger", classification.trigger],
    ["R", "Recurrence", classification.recurrence],
    ["I", "Information", classification.information_dependency],
    ["B", "Beneficiary", classification.beneficiary],
    ["E", "Complexity", classification.execution_complexity],
  ] : [];

  return <section className="route-section" aria-labelledby="route-title">
    <div className="section-heading"><div><span className="overline">Classification and route</span><h2 id="route-title">Decision path</h2></div><span className="router-lock">Router v0.4 · frozen</span></div>
    {tribe.length > 0 && <dl className="tribe-grid" aria-label="TRIBE classification">{tribe.map(([letter, label, value]) => <div key={letter}><dt><b>{letter}</b>{label}</dt><dd>{humanize(value)}</dd></div>)}</dl>}
    <div className="weave-route" aria-label="Selected agent route">
      <div className="route-origin"><span>TRIBE</span><small>{classification ? "Classified" : "Not returned"}</small></div>
      <span className="route-line" aria-hidden="true" />
      <div className="route-router"><span>Router</span><small>{result.route ? "v0.4" : "Not returned"}</small></div>
      {route.map((agent, index) => {
        const outcome = result.agent_results.find((item) => item.agent === agent);
        return <div className="route-step" key={agent}><span className="route-line" aria-hidden="true" /><div><b>{index + 1}</b><span>{LABELS[agent]}</span><small>{humanize(outcome?.status ?? "not returned")}</small></div></div>;
      })}
    </div>
    {result.route?.reasoning && <div className="route-reasoning"><span>Why this route</span><p>{result.route.reasoning}</p></div>}
  </section>;
}
