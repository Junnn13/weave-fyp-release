const LEADING = /^(?:please\s+|can you\s+|could you\s+|i need you to\s+|i want you to\s+|i would like you to\s+|help me\s+|kindly\s+)+/i;

/** Concise deterministic title based only on the original request text. */
export function taskTitle(text: string): string {
  const cleaned = text.replace(/\s+/g, " ").trim().replace(LEADING, "");
  if (!cleaned) return "Untitled task";
  const words = cleaned.split(" ");
  const selected = words.slice(0, 7).join(" ").replace(/[,:;.!?]+$/, "");
  const title = selected ? selected.charAt(0).toUpperCase() + selected.slice(1) : "Untitled task";
  return words.length > 7 ? `${title}…` : title;
}
