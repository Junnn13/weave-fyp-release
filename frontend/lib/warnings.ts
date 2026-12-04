export interface WarningSummary {
  text: string;
  count: number;
}

function pageList(pages: number[], visible = 8): string {
  const unique = Array.from(new Set(pages)).sort((a, b) => a - b);
  const shown = unique.slice(0, visible).join(", ");
  return unique.length > visible ? `${shown} and ${unique.length - visible} more` : shown;
}

/** Group repetitive per-page parser notices without discarding their count. */
export function summarizeWarnings(warnings: string[]): WarningSummary[] {
  const graphical: number[] = [];
  const noText: number[] = [];
  const other = new Map<string, number>();
  for (const warning of warnings) {
    const graph = /^PDF page (\d+) contains image\/embedded graphical or annotation content/i.exec(warning);
    const empty = /^PDF page (\d+) has no embedded text/i.exec(warning);
    if (graph) graphical.push(Number(graph[1]));
    else if (empty) noText.push(Number(empty[1]));
    else if (warning.trim()) other.set(warning, (other.get(warning) ?? 0) + 1);
  }
  const result: WarningSummary[] = [];
  if (graphical.length) {
    result.push({
      text: `PDF pages ${pageList(graphical)} contain image, embedded graphical or annotation content; only extractable text is available. OCR is not implemented.`,
      count: graphical.length,
    });
  }
  if (noText.length) {
    result.push({
      text: `PDF pages ${pageList(noText)} have no embedded text; OCR is unavailable for those pages.`,
      count: noText.length,
    });
  }
  other.forEach((count, text) => result.push({ text, count }));
  return result;
}
