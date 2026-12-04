export function humanize(value: string): string {
  return value.replaceAll("_", " ").replace(/^./, (character) => character.toUpperCase());
}

export function duration(value: number | null | undefined): string {
  if (value == null) return "Not reported";
  return value >= 1000 ? `${(value / 1000).toFixed(2)} s` : `${value.toFixed(0)} ms`;
}

export function tokenSummary(metadata: Record<string, unknown>): string | null {
  const direct = metadata.total_tokens;
  if (typeof direct === "number") return `${direct.toLocaleString()} total tokens`;
  const planner = metadata.planner_total_tokens;
  const reasoning = metadata.reasoning_total_tokens;
  if (typeof planner === "number" && typeof reasoning === "number") {
    return `${(planner + reasoning).toLocaleString()} total tokens`;
  }
  if (typeof planner === "number") return `${planner.toLocaleString()} planner tokens`;
  if (typeof reasoning === "number") return `${reasoning.toLocaleString()} synthesis tokens`;
  return null;
}
