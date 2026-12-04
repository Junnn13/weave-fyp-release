/** Presentation-only separation of unverified legal details from copy-ready email text. */
export function splitUnsafeEmail(text: string, tokens: string[]): { safe: string; removed: string[] } {
  const unsafe = Array.from(new Set(tokens.map((token) => token.trim().toLowerCase()).filter(Boolean)));
  if (!unsafe.length) return { safe: text, removed: [] };
  const kept: string[] = [];
  const removed: string[] = [];
  for (const paragraph of text.split(/\n{2,}/)) {
    const lines: string[] = [];
    for (const line of paragraph.split("\n")) {
      const sentences = line.split(/(?<=[.!?])\s+/);
      const safe = sentences.filter((sentence) => !unsafe.some((token) => sentence.toLowerCase().includes(token)));
      const withheld = sentences.filter((sentence) => unsafe.some((token) => sentence.toLowerCase().includes(token)));
      if (safe.length) lines.push(safe.join(" ").trim());
      removed.push(...withheld.map((sentence) => sentence.trim()).filter(Boolean));
    }
    if (lines.length) kept.push(lines.join("\n"));
  }
  return { safe: kept.join("\n\n").trim(), removed };
}


/** Replace blanket incident-communication delay advice with prompt-assessment wording. */
export function rewriteIncidentCommunication(text: string): { text: string; rewritten: boolean } {
  let value = text;
  let rewritten = false;
  const safe = "Escalate promptly so legal/compliance and the incident lead can assess any time-sensitive notification obligations using the facts available, and coordinate external communications through them while the assessment continues.";
  const patterns: { pattern: RegExp; replacement: string }[] = [
    { pattern: /Until scope is verified,?\s*I suggest no external communication and no internal circulation of unverified numbers\.?/gi, replacement: safe },
    { pattern: /before any notification or external communication/gi, replacement: "while time-sensitive notification obligations are assessed urgently" },
    { pattern: /until facts are confirmed/gi, replacement: "while facts are being confirmed" },
  ];
  for (const item of patterns) {
    if (item.pattern.test(value)) {
      value = value.replace(item.pattern, item.replacement);
      rewritten = true;
    }
  }
  if (rewritten && !value.toLowerCase().includes("time-sensitive notification obligations")) {
    value = `${value.trim()}\n\n${safe}`;
  }
  return { text: value, rewritten };
}
