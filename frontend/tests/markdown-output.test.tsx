import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { MarkdownOutput, parseMarkdown } from "@/components/markdown-output";
import { ResultWorkspace } from "@/components/result-workspace";
import { successResult } from "./fixtures";

describe("safe markdown output", () => {
  it("renders a professional comparison table with visible headers and row data", () => {
    const markdown = [
      "## Source-by-source discrepancies",
      "",
      "| Issue | Document A | Document B | Evidence | Recommended action |",
      "| --- | --- | --- | --- | --- |",
      "| Payment date | 1 March 2027 | 31 March 2027 | Offer §1; Agreement §2 | Confirm the intended date before signature. |",
      "| Deposit | RM 3,000 | RM 5,000 | Offer §2; Agreement §3 | Reconcile the deposit with the client. |",
    ].join("\n");
    const html = renderToStaticMarkup(<MarkdownOutput content={markdown} />);
    expect(html).toContain("markdown-table-wrap");
    expect(html).toContain("<table>");
    expect(html).toContain("Document A");
    expect(html).toContain("1 March 2027");
    expect(html).toContain("31 March 2027");
    expect(html).toContain("Confirm the intended date");
    expect(html).toContain('scope="col"');
    expect(html).toContain("Source-by-source discrepancies");
  });

  it("supports headings, paragraphs and bullet lists", () => {
    const html = renderToStaticMarkup(<MarkdownOutput content={"# Findings\n\nIntro paragraph.\n\n- First fact\n- Second **fact**"} />);
    expect(html).toContain("<h1>Findings</h1>");
    expect(html).toContain("<p>Intro paragraph.</p>");
    expect(html).toContain("<ul>");
    expect(html).toContain("<strong>fact</strong>");
  });

  it("renders malformed tables as readable text instead of crashing", () => {
    const markdown = "| Issue | Document A | Document B |\n| --- | --- | --- |\n| Deposit | RM 3,000 |";
    const html = renderToStaticMarkup(<MarkdownOutput content={markdown} />);
    expect(html).toContain("markdown-fallback");
    expect(html).toContain("could not be parsed safely");
    expect(html).toContain("Deposit");
    expect(html).not.toContain("<table>");
  });

  it("never renders raw HTML and refuses unsafe links", () => {
    const markdown = "<script>alert(1)</script>\n\n[unsafe](javascript:alert(1)) [safe](https://example.test/evidence)";
    const html = renderToStaticMarkup(<MarkdownOutput content={markdown} />);
    expect(html).not.toContain("<script>");
    expect(html).toContain("&lt;script&gt;");
    expect(html).not.toContain('href="javascript:');
    expect(html).toContain('href="https://example.test/evidence"');
    expect(html).toContain('rel="noreferrer"');
  });

  it("preserves underscores in filenames instead of treating them as emphasis", () => {
    const html = renderToStaticMarkup(<MarkdownOutput content={"| Issue | Document |\n| --- | --- |\n| Deposit | L01B_Fictional_Tenancy_Offer_Letter.docx |"} />);
    const text = html.replace(/<[^>]+>/g, "");
    expect(text).toContain("L01B_Fictional_Tenancy_Offer_Letter.docx");
    expect(html).not.toContain("<em>");
  });

  it("keeps quoted or code-span pipes inside their table cell", () => {
    const markdown = [
      "| Issue | Document A | Document B | Evidence | Action |",
      "| --- | --- | --- | --- | --- |",
      '| Status | "WEAVE SYNTHETIC | L01" record | `A | B` | Para 1 | Review |',
    ].join("\n");
    const html = renderToStaticMarkup(<MarkdownOutput content={markdown} />);
    expect(html).toContain("markdown-table-wrap");
    expect(html).not.toContain("markdown-fallback");
    expect(html.match(/<tr>/g)).toHaveLength(2);
    expect(html).toContain("WEAVE SYNTHETIC | L01");
    expect(html).toContain("A | B");
  });

  it("parses aligned tables and escaped pipes", () => {
    const blocks = parseMarkdown("| Left | Right |\n| :--- | ---: |\n| a \\| b | c |");
    const table = blocks.find((block) => block.kind === "table");
    expect(table).toBeTruthy();
    if (table?.kind === "table") {
      expect(table.alignments).toEqual(["left", "right"]);
      expect(table.rows[0][0]).toBe("a | b");
    }
  });
});

describe("result workspace formatting and failure transparency", () => {
  it("renders a table in the final output and survives saved-task reload", () => {
    const result = successResult();
    result.final_output = "| Issue | Document A | Document B |\n| --- | --- | --- |\n| Deposit | RM 3,000 | RM 5,000 |";
    result.agent_results = result.agent_results.filter((item) => item.agent === "document").map((item) => ({ ...item, output: null }));
    const html = renderToStaticMarkup(<ResultWorkspace result={result} providedInputs={{}} />);
    expect(html).toContain("markdown-table-wrap");
    expect(html).toContain("Document A");
    expect(html).toContain("RM 5,000");
  });

  it("shows stage, outcome, next step and diagnostic reference for a failed execution", () => {
    const documentOutput = {
      documents_processed: 2,
      sources: [
        { id: "doc-a", kind: "file", format: "docx", filename: "offer.docx", extracted_text: "", truncated: false },
        { id: "doc-b", kind: "file", format: "docx", filename: "agreement.docx", extracted_text: "", truncated: false },
      ],
      extraction_errors: [],
      warnings: [],
      reasoning: null,
      reasoning_metadata: null,
      analysis_error: { code: "output_limit_exceeded", message: "Document reasoning exceeded its configured output limit", retryable: true, diagnostic_id: "doc-abc123", attempts: 2 },
    };
    const result = successResult({
      orchestration_status: "error",
      final_output: null,
      agent_results: [{ agent: "document", status: "error", output: JSON.stringify(documentOutput), error: "Document reasoning exceeded its configured output limit", warnings: [], metadata: {}, duration_ms: 21000 }],
      errors: [{ stage: "document", code: "document_output_limit_exceeded", message: "The Document analysis response exceeded its configured output limit.", retryable: true, agent: "document", next_step: "Split the comparison into smaller groups and retry.", diagnostic_id: "doc-abc123" }],
    });
    const html = renderToStaticMarkup(<ResultWorkspace result={result} providedInputs={{}} />);
    expect(html).toContain("Document analysis output limit reached");
    expect(html).toContain("Failed stage");
    expect(html).toContain("Document");
    expect(html).toContain("2 source document(s) were extracted");
    expect(html).toContain("Split the comparison into smaller groups");
    expect(html).toContain("doc-abc123");
    expect(html).toContain("No final deliverable was returned");
  });
});
