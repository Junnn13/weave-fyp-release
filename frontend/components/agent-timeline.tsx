import { executionError } from "@/lib/errors";
import type { AgentName, TaskExecutionResult } from "@/lib/contracts";
import { duration, humanize, tokenSummary } from "@/lib/format";
import { parseAgentOutput } from "@/lib/agent-output";
import { StatusMark } from "@/components/status-mark";

const LABELS: Record<AgentName, { title: string; description: string }> = {
  document: { title: "Document", description: "Internal inputs and source-grounded extraction" },
  research: { title: "Research", description: "Public evidence retrieval and synthesis" },
  drafting: { title: "Drafting", description: "Reviewable written output" },
};

function metadataFor(result: TaskExecutionResult["agent_results"][number]) {
  const parsed = parseAgentOutput(result);
  const detail = parsed && parsed.kind !== "text" ? parsed.value : null;
  const metadata = detail && "metadata" in detail && detail.metadata ? detail.metadata : result.metadata;
  return metadata as Record<string, unknown>;
}

export function AgentTimeline({ result }: { result: TaskExecutionResult }) {
  return (
    <section className="timeline-section" aria-labelledby="timeline-title">
      <div className="section-heading compact">
        <div>
          <p className="overline">Execution record</p>
          <h2 id="timeline-title">Agent outcomes</h2>
        </div>
        <span className="duration-total">Total · {duration(result.safe_execution_metadata.workflow_duration_ms)}</span>
      </div>
      <ol className="agent-timeline">
        {(result.route?.agents ?? []).map((agent, index) => {
          const agentResult = result.agent_results.find((item) => item.agent === agent);
          const metadata = agentResult ? metadataFor(agentResult) : {};
          const tokens = tokenSummary(metadata);
          return (
            <li key={agent}>
              <span className="timeline-index">{String(index + 1).padStart(2, "0")}</span>
              <div className="timeline-copy">
                <strong>{LABELS[agent].title}</strong>
                <p>{LABELS[agent].description}</p>
              </div>
              <div className="timeline-result">
                <StatusMark value={agentResult?.status ?? "not returned"} />
                <span>{duration(agentResult?.duration_ms)}</span>
                {tokens && <span>{tokens}</span>}
                {typeof agentResult?.metadata.output_schema === "string" && (
                  <span>{humanize(agentResult.metadata.output_schema)}</span>
                )}
              </div>
              {agentResult?.error && <p className="agent-error">{executionError(agent, typeof metadata.reason === "string" ? metadata.reason : "")}</p>}
            </li>
          );
        })}
      </ol>
    </section>
  );
}
