import { Fragment, type ReactNode } from "react";

type Alignment = "left" | "center" | "right" | null;

type Block =
  | { kind: "heading"; level: number; text: string }
  | { kind: "paragraph"; text: string }
  | { kind: "list"; ordered: boolean; items: string[] }
  | { kind: "quote"; lines: string[] }
  | { kind: "code"; language: string | null; lines: string[] }
  | { kind: "rule" }
  | { kind: "table"; headers: string[]; alignments: Alignment[]; rows: string[][] }
  | { kind: "malformed"; lines: string[] };

const TABLE_SEPARATOR = /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$/;
const HEADING = /^(#{1,6})\s+(.+?)\s*#*\s*$/;
const UNORDERED = /^\s*[-*+]\s+(.+)$/;
const ORDERED = /^\s*\d+[.)]\s+(.+)$/;
const RULE = /^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/;
const FENCE = /^\s*```\s*([A-Za-z0-9_+-]*)\s*$/;

function splitRow(line: string): string[] {
  let value = line.trim();
  if (value.startsWith("|")) value = value.slice(1);
  if (value.endsWith("|") && !value.endsWith("\\|")) value = value.slice(0, -1);
  const balancedQuotes = ((value.match(/"/g) ?? []).length % 2) === 0;
  const cells: string[] = [];
  let current = "";
  let quoted = false;
  let code = false;
  for (let index = 0; index < value.length; index += 1) {
    const character = value[index];
    if (character === "\\" && (value[index + 1] === "|" || value[index + 1] === "\\")) {
      current += value[index + 1];
      index += 1;
      continue;
    }
    if (balancedQuotes && character === '"') { quoted = !quoted; current += character; continue; }
    if (!quoted && character === "`") { code = !code; current += character; continue; }
    if (character === "|" && !quoted && !code) { cells.push(current.trim()); current = ""; continue; }
    current += character;
  }
  cells.push(current.trim());
  return cells;
}

function alignment(cell: string): Alignment {
  const trimmed = cell.trim();
  if (trimmed.startsWith(":") && trimmed.endsWith(":")) return "center";
  if (trimmed.endsWith(":")) return "right";
  if (trimmed.startsWith(":")) return "left";
  return null;
}

function parseTable(lines: string[], start: number): { block: Block; next: number } | null {
  if (start + 1 >= lines.length || !lines[start].includes("|") || !TABLE_SEPARATOR.test(lines[start + 1])) return null;
  const headers = splitRow(lines[start]);
  const separators = splitRow(lines[start + 1]);
  if (!headers.length || headers.length !== separators.length) return null;
  if (!separators.every((cell) => /^:?-{3,}:?$/.test(cell))) return null;
  const rows: string[][] = [];
  let index = start + 2;
  while (index < lines.length && lines[index].trim() && lines[index].includes("|")) {
    const cells = splitRow(lines[index]);
    if (cells.length !== headers.length) {
      return { block: { kind: "malformed", lines: lines.slice(start, index + 1) }, next: index + 1 };
    }
    rows.push(cells);
    index += 1;
  }
  return {
    block: { kind: "table", headers, alignments: separators.map(alignment), rows },
    next: index,
  };
}

export function parseMarkdown(content: string): Block[] {
  const lines = content.replace(/\r\n?/g, "\n").split("\n");
  const blocks: Block[] = [];
  let index = 0;
  while (index < lines.length) {
    const line = lines[index];
    if (!line.trim()) { index += 1; continue; }

    const fence = line.match(FENCE);
    if (fence) {
      const body: string[] = [];
      index += 1;
      while (index < lines.length && !FENCE.test(lines[index])) { body.push(lines[index]); index += 1; }
      if (index < lines.length) index += 1;
      blocks.push({ kind: "code", language: fence[1] || null, lines: body });
      continue;
    }

    const table = parseTable(lines, index);
    if (table) { blocks.push(table.block); index = table.next; continue; }

    const heading = line.match(HEADING);
    if (heading) { blocks.push({ kind: "heading", level: heading[1].length, text: heading[2] }); index += 1; continue; }

    if (RULE.test(line)) { blocks.push({ kind: "rule" }); index += 1; continue; }

    if (UNORDERED.test(line) || ORDERED.test(line)) {
      const ordered = ORDERED.test(line);
      const items: string[] = [];
      while (index < lines.length) {
        const match = ordered ? lines[index].match(ORDERED) : lines[index].match(UNORDERED);
        if (!match) break;
        items.push(match[1]);
        index += 1;
      }
      blocks.push({ kind: "list", ordered, items });
      continue;
    }

    if (/^\s*>\s?/.test(line)) {
      const quote: string[] = [];
      while (index < lines.length && /^\s*>\s?/.test(lines[index])) {
        quote.push(lines[index].replace(/^\s*>\s?/, ""));
        index += 1;
      }
      blocks.push({ kind: "quote", lines: quote });
      continue;
    }

    const paragraph: string[] = [line.trim()];
    index += 1;
    while (index < lines.length && lines[index].trim()) {
      const next = lines[index];
      if (HEADING.test(next) || FENCE.test(next) || RULE.test(next) || UNORDERED.test(next) || ORDERED.test(next) || /^\s*>\s?/.test(next)) break;
      if (next.includes("|") && index + 1 < lines.length && TABLE_SEPARATOR.test(lines[index + 1])) break;
      paragraph.push(next.trim());
      index += 1;
    }
    blocks.push({ kind: "paragraph", text: paragraph.join(" ") });
  }
  return blocks;
}

function safeLink(url: string): string | null {
  try {
    const parsed = new URL(url);
    return ["http:", "https:"].includes(parsed.protocol) && !parsed.username && !parsed.password ? parsed.href : null;
  } catch { return null; }
}

function breakable(text: string, keyPrefix: string): ReactNode[] {
  // Only long filename/path-like tokens need soft break opportunities. Normal
  // prose is left untouched so copied and displayed text stays exact.
  return text.split(/(\s+)/).flatMap((token, tokenIndex) => {
    if (!token.trim() || token.length <= 28 || !/[_.\/\\]/.test(token)) return token;
    return token.split(/([_.\/\\])/).map((part, index) =>
      /^[_.\/\\]$/.test(part)
        ? <Fragment key={`${keyPrefix}-b${tokenIndex}-${index}`}>{part}<wbr /></Fragment>
        : part,
    );
  });
}

function inline(text: string, keyPrefix: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  const pattern = /(\*\*[^*]+\*\*|(?<![A-Za-z0-9])__[^_]+__(?![A-Za-z0-9])|\*[^*\s][^*]*\*|(?<![A-Za-z0-9])_[^_\s][^_]*_(?![A-Za-z0-9])|`[^`]+`|\[[^\]]+\]\([^)]+\))/g;
  let last = 0;
  let match: RegExpExecArray | null;
  let index = 0;
  while ((match = pattern.exec(text)) !== null) {
    if (match.index > last) nodes.push(...breakable(text.slice(last, match.index), `${keyPrefix}-t${index}`));
    const token = match[0];
    const key = `${keyPrefix}-i${index++}`;
    if (token.startsWith("**") || token.startsWith("__")) nodes.push(<strong key={key}>{token.slice(2, -2)}</strong>);
    else if (token.startsWith("`")) nodes.push(<code key={key}>{token.slice(1, -1)}</code>);
    else if (token.startsWith("[")) {
      const link = token.match(/^\[([^\]]+)\]\(([^)]+)\)$/);
      const href = link ? safeLink(link[2]) : null;
      nodes.push(href ? <a key={key} href={href} target="_blank" rel="noreferrer">{link![1]}</a> : token);
    } else nodes.push(<em key={key}>{token.slice(1, -1)}</em>);
    last = match.index + token.length;
  }
  if (last < text.length) nodes.push(...breakable(text.slice(last), `${keyPrefix}-t-end`));
  return nodes;
}

function renderBlocks(blocks: Block[]): ReactNode[] {
  return blocks.map((block, index) => {
    const key = `block-${index}`;
    switch (block.kind) {
      case "heading": {
        const content = inline(block.text, key);
        if (block.level === 1) return <h1 key={key}>{content}</h1>;
        if (block.level === 2) return <h2 key={key}>{content}</h2>;
        if (block.level === 3) return <h3 key={key}>{content}</h3>;
        if (block.level === 4) return <h4 key={key}>{content}</h4>;
        if (block.level === 5) return <h5 key={key}>{content}</h5>;
        return <h6 key={key}>{content}</h6>;
      }
      case "paragraph": return <p key={key}>{inline(block.text, key)}</p>;
      case "list": {
        const items = block.items.map((item, itemIndex) => <li key={`${key}-${itemIndex}`}>{inline(item, `${key}-${itemIndex}`)}</li>);
        return block.ordered ? <ol key={key}>{items}</ol> : <ul key={key}>{items}</ul>;
      }
      case "quote": return <blockquote key={key}>{block.lines.map((line, lineIndex) => <p key={`${key}-${lineIndex}`}>{inline(line, `${key}-${lineIndex}`)}</p>)}</blockquote>;
      case "code": return <pre key={key} className="markdown-code" data-language={block.language ?? undefined}><code>{block.lines.join("\n")}</code></pre>;
      case "rule": return <hr key={key} />;
      case "malformed": return <div key={key} className="markdown-fallback" role="note"><p>This table could not be parsed safely. The original text is shown below.</p><pre>{block.lines.join("\n")}</pre></div>;
      case "table": {
        const headers = block.headers.map((header, cellIndex) => <th key={`${key}-h${cellIndex}`} scope="col" style={block.alignments[cellIndex] ? { textAlign: block.alignments[cellIndex]! } : undefined}>{inline(header, `${key}-h${cellIndex}`)}</th>);
        const rows = block.rows.map((row, rowIndex) => <tr key={`${key}-r${rowIndex}`}>{row.map((cell, cellIndex) => <td key={`${key}-r${rowIndex}c${cellIndex}`} style={block.alignments[cellIndex] ? { textAlign: block.alignments[cellIndex]! } : undefined}>{inline(cell, `${key}-r${rowIndex}c${cellIndex}`)}</td>)}</tr>);
        return <div key={key} className="markdown-table-wrap" tabIndex={0} role="region" aria-label="Comparison table"><table><thead><tr>{headers}</tr></thead><tbody>{rows}</tbody></table></div>;
      }
    }
  });
}

export function MarkdownOutput({ content }: { content: string }) {
  if (!content.trim()) return null;
  return <div className="markdown-output">{renderBlocks(parseMarkdown(content))}</div>;
}
