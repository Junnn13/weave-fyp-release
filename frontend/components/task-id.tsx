"use client";

import { useEffect, useRef, useState } from "react";

/**
 * Compact canonical identity. The short label is display-only; Copy always
 * writes the complete server-issued identifier.
 */
export function TaskId({
  id,
  label = "Task ID",
  compact = false,
  short = false,
  className = "",
}: {
  id: string;
  label?: string;
  compact?: boolean;
  short?: boolean;
  className?: string;
}) {
  const [copied, setCopied] = useState(false);
  const [copyError, setCopyError] = useState(false);
  const timer = useRef<number | null>(null);
  const display = short && id.length > 9 ? `#${id.slice(0, 8)}` : id;

  useEffect(() => () => {
    if (timer.current !== null) window.clearTimeout(timer.current);
  }, []);

  async function copy() {
    try {
      if (!navigator.clipboard?.writeText) throw new Error("Clipboard unavailable");
      await navigator.clipboard.writeText(id);
      setCopyError(false);
      setCopied(true);
      if (timer.current !== null) window.clearTimeout(timer.current);
      timer.current = window.setTimeout(() => setCopied(false), 1600);
    } catch {
      setCopied(false);
      setCopyError(true);
    }
  }

  return (
    <span className={`task-id-control${compact ? " is-compact" : ""}${short ? " is-short" : ""}${className ? ` ${className}` : ""}`} title={`${label}: ${id}`}>
      <span className="sr-only">{label}</span>
      <code className="task-id-value" aria-label={`${label} ${id}`}>{display}</code>
      <button type="button" className="task-id-copy" onClick={() => void copy()} aria-label={`Copy full ${label} ${id}`} title={`Copy full ${label} ${id}`}>
        {copied ? <span aria-hidden="true">✓</span> : <svg aria-hidden="true" viewBox="0 0 16 16" width="12" height="12" fill="none" stroke="currentColor" strokeWidth="1.4"><rect x="5.5" y="5.5" width="8" height="8" rx="1.4" /><path d="M10.5 5.5V3.9A1.4 1.4 0 0 0 9.1 2.5H3.9A1.4 1.4 0 0 0 2.5 3.9v5.2a1.4 1.4 0 0 0 1.4 1.4h1.6" /></svg>}
        <span className="sr-only">{copied ? "Copied" : "Copy"}</span>
      </button>
      {copyError && <span className="task-id-copy-error" role="status">Copy unavailable; select the ID manually.</span>}
    </span>
  );
}
