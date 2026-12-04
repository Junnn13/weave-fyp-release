"use client";

import { useEffect, useMemo, useState } from "react";
import { taskApi } from "@/lib/tasks";
import { taskTitle } from "@/lib/task-title";
import { duration, humanize } from "@/lib/format";
import { TaskId } from "@/components/task-id";
import {
  outcomeLabel, readIntelligence, routeLabel, TRIBE_DIMENSIONS,
  type AgentUsage, type IntelligenceOverview, type RouteCombination, type TaskTrace,
} from "@/lib/intelligence";

const OUTCOME_KEYS = ["completed", "partial", "unable_to_answer", "failed", "unverified"] as const;
const OUTCOME_LABELS: Record<string, string> = { completed: "Completed", partial: "Partial", unable_to_answer: "Unable", failed: "Failed", unverified: "Unverified" };

function Kpi({ label, value, note, action }: { label: string; value: string; note: string; action?: React.ReactNode }) {
  return <article className="intel-kpi"><span>{label}</span><strong>{value}</strong><p>{note}</p>{action}</article>;
}
const rateLabel = (value: number | null) => value == null ? "—" : `${(value * 100).toFixed(1)}%`;
const proportionLabel = (value: number | null) => value == null ? null : `${(value * 100).toFixed(1)}%`;
function OutcomePills({ values }: { values: Record<string, number> }) {
  return <div className="outcome-pills">{OUTCOME_KEYS.map((key) => values[key] ? <span key={key} className={"outcome-pill outcome-" + key}>{OUTCOME_LABELS[key]} {values[key]}</span> : null)}</div>;
}
function RouteTable({ title, rows }: { title: string; rows: RouteCombination[] }) {
  return <figure className="route-table-card"><figcaption>{title}</figcaption><div className="route-table-wrap"><table>
    <thead><tr><th>Capability combination</th><th>Tasks</th>{OUTCOME_KEYS.map((key) => <th key={key}>{OUTCOME_LABELS[key]}</th>)}</tr></thead>
    <tbody>{rows.map((row) => <tr key={row.key} className={row.count ? "" : "route-zero"}><th scope="row">{routeLabel(row.agents)}</th><td>{row.count}</td>{OUTCOME_KEYS.map((key) => <td key={key}>{row.outcomes[key]}</td>)}</tr>)}</tbody>
  </table></div></figure>;
}
function AgentCard({ name, value }: { name: string; value: AgentUsage }) {
  return <article className="agent-usage-card"><header><h3>{name}</h3><span>{value.selected} selected</span></header>
    <dl><div><dt>Executed</dt><dd>{value.executed}</dd></div><div><dt>Success</dt><dd>{value.success}</dd></div><div><dt>Error</dt><dd>{value.error}</dd></div><div><dt>Blocked</dt><dd>{value.blocked}</dd></div></dl>
    <OutcomePills values={value.outcomes as unknown as Record<string, number>}/>
  </article>;
}
function Trace({ trace, onOpenTask }: { trace: TaskTrace; onOpenTask: (id: string) => void }) {
  const classification = trace.classification;
  return <div className="trace">
    <section><span className="trace-step">1</span><div><h3>Original request</h3><TaskId id={trace.task_id} short compact /><p className="trace-request" title={trace.task_text}>{trace.task_text}{trace.task_text_truncated && <small> Display truncated; open the saved task for the complete request.</small>}</p></div></section>
    <section><span className="trace-step">2</span><div><h3>TRIBE classification</h3>{classification ? <dl className="trace-labels">{TRIBE_DIMENSIONS.map((dimension) => <div key={dimension.key}><dt>{dimension.label}</dt><dd>{classification[dimension.key] ?? "Not recorded"}</dd></div>)}</dl> : <p className="trace-missing">Not recorded for this task.</p>}<small>TRIBE classification is independent of the capability route.</small></div></section>
    <section><span className="trace-step">3</span><div><h3>Capability routing</h3>{trace.route ? <><p><strong>{routeLabel(trace.route.agents)}</strong> <span className="trace-version">{trace.route.router_version ?? "Router version not recorded"}</span></p>{trace.route.reasoning ? <blockquote><span>Recorded routing rationale</span>{trace.route.reasoning}</blockquote> : <p className="trace-missing">No routing rationale was recorded for this task.</p>}</> : <p className="trace-missing">Route not recorded.</p>}</div></section>
    <section><span className="trace-step">4</span><div><h3>Selected and executed agents</h3><div className="trace-agents"><div><span>Selected</span><strong>{trace.route?.agents.length ? trace.route.agents.join(" → ") : "None recorded"}</strong></div><div><span>Executed</span><strong>{trace.executed_agents.length ? trace.executed_agents.join(" → ") : "None recorded"}</strong></div></div>{trace.agent_results.length ? <ul className="trace-agent-results">{trace.agent_results.map((agent, index) => <li key={`${agent.agent}-${index}`}><span className={"agent-status status-" + agent.status}>{humanize(agent.status)}</span><strong>{humanize(agent.agent)}</strong>{agent.error && <small>{agent.error}</small>}</li>)}</ul> : <p className="trace-missing">Agent execution status is not recorded.</p>}</div></section>
    <section><span className="trace-step">5</span><div><h3>Final fulfilment</h3><p><span className={"trace-outcome outcome-" + trace.fulfilment}>{outcomeLabel(trace.fulfilment)}</span></p><p className="trace-missing">Fulfilment describes the recorded task outcome, not the correctness of individual agent output.</p><button type="button" className="secondary-button" onClick={() => onOpenTask(trace.task_id)}>Open complete saved result</button></div></section>
  </div>;
}

export function IntelligenceDashboard({ onOpenTask, onNewTask, refreshKey }: {
  onOpenTask: (id: string) => void; onNewTask: () => void; refreshKey: number;
}) {
  const [since, setSince] = useState(""); const [until, setUntil] = useState("");
  const [data, setData] = useState<IntelligenceOverview | null>(null);
  const [error, setError] = useState(""); const [loading, setLoading] = useState(true);
  const [dimension, setDimension] = useState("trigger");
  const [traceId, setTraceId] = useState("");
  useEffect(() => {
    let active = true; const controller = new AbortController();
    const query = new URLSearchParams(); if (since) query.set("since", since); if (until) query.set("until", until);
    Promise.resolve().then(() => { if (active) { setLoading(true); setError(""); } });
    taskApi<unknown>(`/intelligence?${query}`, { signal: controller.signal }).then((value) => {
      if (!active) return;
      const parsed = readIntelligence(value); setData(parsed); setTraceId((current) => current && parsed.traces.some((trace) => trace.task_id === current) ? current : parsed.traces[0]?.task_id ?? "");
    }).catch((reason) => { if (active) setError(reason instanceof Error ? reason.message : "Intelligence data could not be loaded."); }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; controller.abort(); };
  }, [since, until, refreshKey]);
  const selectedDimension = data?.tribe.dimensions.find((item) => item.key === dimension) ?? data?.tribe.dimensions[0];
  const selectedTrace = data?.traces.find((trace) => trace.task_id === traceId) ?? data?.traces[0];
  const maxTribe = Math.max(1, ...(selectedDimension?.labels.map((item) => item.count) ?? []));
  const kpis = data?.kpis;
  const successKpi = kpis?.agent_execution_success;
  const multiKpi = kpis?.multi_agent_workflows;
  const medianKpi = kpis?.median_execution_time;
  const providerLabels = useMemo(() => Object.fromEntries(TRIBE_DIMENSIONS.map((item) => [item.key, item.label])), []);
  return <section className="intelligence" aria-busy={loading}>
    <div className="operations-heading"><div><p className="overline">Weave intelligence</p><h1>Intelligence Overview</h1><p>Trace natural-language requests through TRIBE classification, independent capability routing, agent execution and recorded fulfilment.</p></div><button className="primary-button" onClick={onNewTask}>New task</button></div>
    <div className="intel-filter"><label>From (UTC)<input type="date" value={since} onChange={(event) => setSince(event.target.value)} /></label><label>Through (UTC)<input type="date" value={until} onChange={(event) => setUntil(event.target.value)} /></label><button type="button" className="secondary-button" onClick={() => { setSince(""); setUntil(""); }}>All retained records</button><span>{data ? `${data.sample_size} task${data.sample_size === 1 ? "" : "s"} in range${data.truncated ? " · showing newest 10,000" : ""}` : "Recorded application data only"}</span></div>
    {error && <div className="state-card" role="alert"><h2>Intelligence data unavailable</h2><p>{error}</p></div>}
    {loading && !data && <p role="status">Loading intelligence overview…</p>}
    {data && <>
      <div className="intel-kpi-grid">
        <Kpi label="Tasks Classified" value={kpis!.tasks_classified.value.toLocaleString()} note={`${kpis!.tasks_classified.denominator} task${kpis!.tasks_classified.denominator === 1 ? "" : "s"} in range · ${kpis!.tasks_classified.missing} missing classification`} />
        <Kpi label="Agent Execution Success Rate" value={rateLabel(successKpi!.rate)} note={`${successKpi!.successful.toLocaleString()} successful · ${successKpi!.attempted.toLocaleString()} attempted agent executions. Skipped and blocked agents that never executed are excluded. Technical execution reliability only, not task fulfilment, output quality or legal correctness.`} />
        <Kpi label="Multi-Agent Workflows" value={multiKpi!.value.toLocaleString()} note={multiKpi!.executed_workflows ? `${proportionLabel(multiKpi!.proportion)} of ${multiKpi!.executed_workflows.toLocaleString()} executed workflow${multiKpi!.executed_workflows === 1 ? "" : "s"} attempted at least two capabilities.` : "No executed workflows in range."} />
        <Kpi label="Median Execution Time" value={medianKpi!.value == null ? "—" : duration(medianKpi!.value)} note={medianKpi!.eligible ? `${medianKpi!.eligible.toLocaleString()} eligible terminal workflow${medianKpi!.eligible === 1 ? "" : "s"} · ${medianKpi!.missing} missing duration. Pending, running and unexecuted tasks excluded.` : "No eligible recorded durations in range."} />
      </div>

      <div className="intel-two-column">
        <section className="intel-panel" aria-labelledby="tribe-title"><div className="panel-heading"><div><p className="overline">TRIBE</p><h2 id="tribe-title">Classification distribution</h2></div><span>{data.tribe.denominator} classified · {data.tribe.missing} missing</span></div>
          <div className="dimension-tabs" role="tablist" aria-label="TRIBE dimensions">{TRIBE_DIMENSIONS.map((item) => <button key={item.key} type="button" role="tab" aria-selected={dimension === item.key} className={dimension === item.key ? "active" : ""} onClick={() => setDimension(item.key)}>{item.label}</button>)}</div>
          {selectedDimension && data.tribe.denominator ? <figure className="tribe-chart"><figcaption>{providerLabels[selectedDimension.key]} · exact stored labels</figcaption><ul>{selectedDimension.labels.map((item) => <li key={item.label}><div><span title={item.label}>{item.label}</span><strong>{item.count}{item.percentage != null ? ` · ${(item.percentage * 100).toFixed(1)}%` : ""}</strong></div><div className="chart-track" role="img" aria-label={`${item.label}: ${item.count} tasks`}><span style={{ width: `${100 * item.count / maxTribe}%` }} /></div></li>)}</ul><p className="panel-note">Denominator: {data.tribe.denominator} tasks with a valid five-dimension classification. Missing/unknown: {data.tribe.missing}.</p></figure> : <p className="panel-empty">No valid TRIBE classifications in this range.</p>}
        </section>
        <section className="intel-panel" aria-labelledby="fulfilment-title"><div className="panel-heading"><div><p className="overline">Outcomes</p><h2 id="fulfilment-title">Recorded fulfilment</h2></div><span>{data.fulfilment.denominator} tasks</span></div>
          <ul className="outcome-bars">{OUTCOME_KEYS.map((key) => { const count = data.fulfilment.counts[key]; const percent = data.fulfilment.denominator ? count / data.fulfilment.denominator * 100 : 0; return <li key={key}><div><span>{outcomeLabel(key)}</span><strong>{count} · {percent.toFixed(1)}%</strong></div><div className="chart-track" role="img" aria-label={`${outcomeLabel(key)}: ${count} tasks`}><span className={"chart-" + key} style={{ width: `${percent}%` }} /></div></li>; })}</ul>
          <p className="panel-note">Completed counts only stored Completed fulfilment. Execution success alone is not treated as fulfilment. Unverified historical records are shown explicitly.</p>
        </section>
      </div>

      <section className="intel-panel" aria-labelledby="routing-title"><div className="panel-heading"><div><p className="overline">Independent routing</p><h2 id="routing-title">Capability routes and execution</h2></div><span>{data.sample_size} tasks · selected vs attempted</span></div>
        <div className="route-grid"><RouteTable title="Selected route combinations" rows={data.routes.selected_combinations}/><RouteTable title="Attempted execution combinations" rows={data.routes.executed_combinations}/></div>
        <div className="agent-usage-grid">{["document", "research", "drafting"].map((agent) => data.routes.agents[agent] ? <AgentCard key={agent} name={humanize(agent)} value={data.routes.agents[agent]} /> : null)}</div>
        <p className="panel-note">Selected routes come from recorded Router v0.4 decisions. Executed routes come from recorded attempted agents. Execution does not prove that the route was correct or that the task was fulfilled.</p>
      </section>

      <section className="intel-panel" aria-labelledby="trace-title"><div className="panel-heading"><div><p className="overline">Task intelligence trace</p><h2 id="trace-title">From request to recorded outcome</h2></div><label className="trace-selector">Saved task<select value={traceId} onChange={(event) => setTraceId(event.target.value)}>{(data.traces ?? []).map((trace) => <option key={trace.task_id} value={trace.task_id}>{taskTitle(trace.task_text)} · {new Date(trace.created_at * 1000).toLocaleDateString()}</option>)}</select></label></div>
        {selectedTrace ? <Trace trace={selectedTrace} onOpenTask={onOpenTask}/> : <p className="panel-empty">No saved tasks are available in this range.</p>}
      </section>

      <section className="intel-panel attention-panel" id="attention-queue" aria-labelledby="attention-title"><div className="panel-heading"><div><p className="overline">Review queue</p><h2 id="attention-title">Tasks requiring attention</h2></div><span>{kpis!.needs_attention.value} task{kpis!.needs_attention.value === 1 ? "" : "s"}</span></div>
        {data.attention.length ? <ul className="attention-list">{data.attention.map((item) => <li key={item.task_id}><div className="attention-main"><strong>{taskTitle((data.traces.find((trace) => trace.task_id === item.task_id)?.task_text) ?? "Saved task")}</strong><span className={"trace-outcome outcome-" + item.outcome}>{outcomeLabel(item.outcome)}</span></div><TaskId id={item.task_id} short compact /><p><span>{humanize(item.stage)}</span>{item.agent && <span> · {humanize(item.agent)}</span>}<code>{humanize(item.category)}</code></p><small>{item.summary}</small><button type="button" className="kpi-link" onClick={() => onOpenTask(item.task_id)}>Open saved task →</button></li>)}</ul> : <p className="panel-empty">No Failed, Partial or Unable to Answer tasks in this range.</p>}
      </section>

      {data.sample_size === 0 && <div className="state-card"><h2>No tasks in this range</h2><p>Submit a task or clear the date filters to populate the intelligence overview.</p><button className="secondary-button" onClick={onNewTask}>New task</button></div>}
    </>}
  </section>;
}
