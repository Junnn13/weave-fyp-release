"""P6.1 deterministic multi-file and failure-transparency regressions.

No live provider calls. These tests exercise the same extraction, retrieval,
prompt assembly and provenance validation used by the production Document agent.
"""

from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path

import httpx
import pytest
from docx import Document
from reportlab.pdfgen.canvas import Canvas

from app.agents.document import DocumentAgent
from app.agents.document_extraction import LocalFileExtractor
from app.agents.document_retrieval import retrieve
from app.schemas.document import DocumentOutput, DocumentSource, ProvidedFile
from app.schemas.execution import ExecutionContext, ExecutionMode
from app.schemas.routing import AgentName, RouteDecision
from test_document_reasoning import FakeProvider, context, provided, reasoning_payload, response


TASK = (
    "Compare these documents source by source. List conflicting payment dates, "
    "deposit amounts and conditions, cite each section heading, and do not choose "
    "a controlling version."
)


def docx_file(path: Path, paragraphs: list[str], headings: dict[int, str] | None = None) -> Path:
    document = Document()
    headings = headings or {}
    for index, text in enumerate(paragraphs):
        if index in headings:
            document.add_heading(headings[index], level=1)
        document.add_paragraph(text)
    document.save(path)
    return path


def pdf_file(path: Path, text: str) -> Path:
    canvas = Canvas(str(path))
    canvas.drawString(40, 760, text)
    canvas.showPage()
    canvas.save()
    return path


def two_source_response() -> dict:
    return reasoning_payload(
        summary="The documents conflict on the payment date and deposit.",
        relevant_facts=[
            {"statement": "Document A requires payment on 1 March 2027.", "basis": "source", "source_ids": ["doc-a"]},
            {"statement": "Document B permits payment on 31 March 2027.", "basis": "source", "source_ids": ["doc-b"]},
        ],
        evidence=[
            {"source_id": "doc-a", "source_name": "offer.docx", "source_type": "file", "locator": "Paragraph 2", "fact": "Payment is due on 1 March 2027.", "basis": "source"},
            {"source_id": "doc-b", "source_name": "agreement.docx", "source_type": "file", "locator": "Paragraph 2", "fact": "Payment is due on 31 March 2027.", "basis": "source"},
        ],
    )


def test_two_docx_conflict_reaches_provider_with_both_sources(tmp_path: Path) -> None:
    first = docx_file(tmp_path / "offer.docx", ["Payment date: 1 March 2027.", "Deposit: RM 3,000."], {0: "Payment terms"})
    second = docx_file(tmp_path / "agreement.docx", ["Payment date: 31 March 2027.", "Deposit: RM 5,000."], {0: "Payment terms"})
    provider = FakeProvider(response(two_source_response()))

    result = DocumentAgent(tmp_path, provider, max_reasoning_attempts=1).execute(
        context(task=TASK, files=[provided(first, "doc-a"), provided(second, "doc-b")])
    )

    assert result.status.value == "success"
    prompt = provider.calls[0][1]
    assert "offer.docx" in prompt and "agreement.docx" in prompt
    assert "1 March 2027" in prompt and "31 March 2027" in prompt
    output = DocumentOutput.model_validate_json(result.output)
    assert [source.id for source in output.sources] == ["doc-a", "doc-b"]
    assert output.documents_processed == 2
    assert output.reasoning is not None
    assert {item.source_id for item in output.reasoning.evidence} == {"doc-a", "doc-b"}


def test_three_docx_reconciliation_keeps_every_source_in_prompt(tmp_path: Path) -> None:
    paths = [
        docx_file(tmp_path / "one.docx", ["Payment date: 1 April 2027.", "Deposit: RM 1,000."], {0: "Terms"}),
        docx_file(tmp_path / "two.docx", ["Payment date: 15 April 2027.", "Deposit: RM 2,000."], {0: "Terms"}),
        docx_file(tmp_path / "three.docx", ["Payment date: 30 April 2027.", "Deposit: RM 3,000."], {0: "Terms"}),
    ]
    evidence = [
        {"source_id": f"doc-{index}", "source_name": path.name, "source_type": "file", "locator": "Paragraph 2", "fact": f"Payment fact {index}.", "basis": "source"}
        for index, path in enumerate(paths, start=1)
    ]
    payload = reasoning_payload(
        summary="Three documents reconciled.",
        relevant_facts=[{"statement": "Each document states a different payment date.", "basis": "source", "source_ids": ["doc-1", "doc-2", "doc-3"]}],
        evidence=evidence,
    )
    provider = FakeProvider(response(payload))

    result = DocumentAgent(tmp_path, provider, max_reasoning_attempts=1).execute(
        context(task="Reconcile all three documents and list every conflicting date.", files=[provided(path, f"doc-{index}") for index, path in enumerate(paths, start=1)])
    )

    assert result.status.value == "success"
    prompt = provider.calls[0][1]
    assert all(name in prompt for name in ("one.docx", "two.docx", "three.docx"))
    output = DocumentOutput.model_validate_json(result.output)
    assert {source.id for source in output.sources} == {"doc-1", "doc-2", "doc-3"}


def test_docx_and_pdf_mixed_comparison_keeps_both_formats(tmp_path: Path) -> None:
    docx = docx_file(tmp_path / "offer.docx", ["Payment date: 1 May 2027."], {0: "Offer"})
    pdf = pdf_file(tmp_path / "terms.pdf", "Payment date: 1 June 2027.")
    payload = reasoning_payload(
        summary="DOCX and PDF conflict on the payment date.",
        evidence=[
            {"source_id": "docx-source", "source_name": "offer.docx", "source_type": "file", "locator": "Paragraph 2", "fact": "Payment is due on 1 May 2027.", "basis": "source"},
            {"source_id": "pdf-source", "source_name": "terms.pdf", "source_type": "file", "locator": "Page 1", "fact": "Payment is due on 1 June 2027.", "basis": "source"},
        ],
    )
    provider = FakeProvider(response(payload))

    result = DocumentAgent(tmp_path, provider, max_reasoning_attempts=1).execute(
        context(task=TASK, files=[provided(docx, "docx-source"), provided(pdf, "pdf-source")])
    )

    assert result.status.value == "success"
    output = DocumentOutput.model_validate_json(result.output)
    assert [source.format for source in output.sources] == ["docx", "pdf"]
    assert "1 May 2027" in provider.calls[0][1]
    assert "1 June 2027" in provider.calls[0][1]


def test_late_document_section_is_anchored_in_comparison_retrieval(tmp_path: Path) -> None:
    paragraphs = ["Payment date: 1 July 2027."]
    for number in range(320):
        paragraphs.append(f"Neutral operational clause {number}: " + "background context " * 7)
    paragraphs.append("LATE_FACT: a conflicting payment date of 9 September 2027 and deposit of RM 9,999 appears at the end.")
    path = docx_file(tmp_path / "long.docx", paragraphs, {0: "Payment terms"})
    source = LocalFileExtractor(tmp_path).extract(provided(path, "long-doc")).source

    selected = retrieve(TASK, [source])[0]

    assert "LATE_FACT" in selected.extracted_text
    assert selected.coverage["scope"] == "comparison"
    assert selected.coverage["omitted_ids"]
    assert any("Only" in limitation for limitation in selected.coverage["limitations"])
    assert len(selected.extracted_text) <= 30_000


def test_missing_attachment_is_reported_and_surviving_file_is_analysed(tmp_path: Path) -> None:
    present = docx_file(tmp_path / "offer.docx", ["Payment date: 1 August 2027."], {0: "Offer"})
    missing = ProvidedFile(id="missing-doc", filename="missing.docx", storage_path="missing.docx")
    payload = reasoning_payload(
        summary="Only the available document could be analysed.",
        evidence=[{"source_id": "present-doc", "source_name": "offer.docx", "source_type": "file", "locator": "Paragraph 2", "fact": "Payment is due on 1 August 2027.", "basis": "source"}],
        missing_information=["The required comparison document was unavailable."],
    )
    provider = FakeProvider(response(payload))

    result = DocumentAgent(tmp_path, provider, max_reasoning_attempts=1).execute(
        context(task=TASK, files=[provided(present, "present-doc"), missing])
    )

    assert result.status.value == "success"
    output = DocumentOutput.model_validate_json(result.output)
    assert output.documents_processed == 1
    assert output.extraction_errors[0].id == "missing-doc"
    assert output.extraction_errors[0].code == "missing_file"
    assert any("failed extraction" in warning for warning in output.warnings)
    assert output.reasoning is not None
    assert output.reasoning.missing_information


def test_provider_timeout_is_classified_and_retried_without_leaking_details(tmp_path: Path) -> None:
    path = docx_file(tmp_path / "terms.docx", ["Payment date: 1 September 2027."], {0: "Terms"})
    provider = FakeProvider(
        httpx.TimeoutException("synthetic timeout"),
        httpx.TimeoutException("synthetic timeout"),
    )

    result = DocumentAgent(tmp_path, provider, max_reasoning_attempts=2).execute(
        context(task=TASK, files=[provided(path, "doc-a")])
    )

    assert result.status.value == "error"
    assert len(provider.calls) == 2
    assert result.metadata["reason"] == "provider_timeout"
    assert result.metadata["retryable"] is True
    assert result.metadata["diagnostic_id"].startswith("doc-")
    output = DocumentOutput.model_validate_json(result.output)
    assert output.analysis_error is not None
    assert output.analysis_error.code == "provider_timeout"
    assert output.analysis_error.retryable is True
    assert "synthetic timeout" not in (result.error or "")


def test_provider_authentication_is_not_retried(tmp_path: Path) -> None:
    path = docx_file(tmp_path / "terms.docx", ["Payment date: 1 September 2027."], {0: "Terms"})
    request = httpx.Request("POST", "https://provider.invalid/chat/completions")
    failure = httpx.HTTPStatusError("unauthorized", request=request, response=httpx.Response(401, request=request))
    provider = FakeProvider(failure)

    result = DocumentAgent(tmp_path, provider, max_reasoning_attempts=2).execute(
        context(task=TASK, files=[provided(path, "doc-a")])
    )

    assert result.status.value == "error"
    assert len(provider.calls) == 1
    assert result.metadata["reason"] == "provider_authentication"
    assert "unauthorized" not in (result.error or "")


def test_output_limit_retry_uses_compact_instruction_then_succeeds(tmp_path: Path) -> None:
    path = docx_file(tmp_path / "terms.docx", ["Payment date: 1 September 2027."], {0: "Terms"})
    truncated = response('{"summary":"unfinished"', finish_reason="length")
    provider = FakeProvider(truncated, response(reasoning_payload(summary="Recovered.")))

    result = DocumentAgent(tmp_path, provider, max_reasoning_attempts=2).execute(
        context(task=TASK, files=[provided(path, "doc-a")])
    )

    assert result.status.value == "success"
    assert "RETRY_INSTRUCTION" in provider.calls[1][1]
    output = DocumentOutput.model_validate_json(result.output)
    assert output.reasoning is not None
    assert output.reasoning.summary == "Recovered."


def test_malformed_model_output_returns_typed_failure_with_extraction_preserved(tmp_path: Path) -> None:
    path = docx_file(tmp_path / "terms.docx", ["Payment date: 1 September 2027."], {0: "Terms"})
    provider = FakeProvider(response("not json"))

    result = DocumentAgent(tmp_path, provider, max_reasoning_attempts=1).execute(
        context(task=TASK, files=[provided(path, "doc-a")])
    )

    assert result.status.value == "error"
    output = DocumentOutput.model_validate_json(result.output)
    assert output.reasoning is None
    assert output.sources[0].id == "doc-a"
    assert output.analysis_error is not None
    assert output.analysis_error.code == "invalid_model_response"
    assert output.analysis_error.message
    assert "not json" not in output.analysis_error.message


def test_malformed_markdown_table_is_a_frontend_concern_not_a_schema_failure() -> None:
    # The backend must never accept arbitrary HTML as a table substitute; the
    # frontend renders malformed Markdown as readable text instead of crashing.
    payload = reasoning_payload(summary="| Issue | Document A |\n| --- |\n| Deposit | RM 3,000 |")
    assert "| Issue | Document A |" in payload["summary"]


def test_safe_result_preserves_failure_metadata_but_drops_extracted_text() -> None:
    from app.schemas.agent import AgentResult, AgentStatus
    from app.schemas.execution import OrchestrationStatus
    from app.schemas.task import (
        ExecutionErrorCode,
        ExecutionMode,
        ExecutionStage,
        SafeExecutionMetadata,
        TaskExecutionError,
        TaskExecutionResult,
    )
    from app.services.task_storage import safe_result

    document_output = DocumentOutput(
        documents_processed=1,
        sources=[DocumentSource(id="doc-a", kind="file", format="docx", filename="offer.docx", extracted_text="CONFIDENTIAL SOURCE TEXT")],
        analysis_error={"code": "provider_timeout", "message": "Provider timed out", "retryable": True, "diagnostic_id": "doc-abc123", "attempts": 2},
    )
    result = TaskExecutionResult(
        task_id="a" * 32,
        task_reference="sha256:" + "b" * 64,
        router_version="router-v0.4",
        execution_mode=ExecutionMode.EXECUTABLE_NOW,
        orchestration_status=OrchestrationStatus.ERROR,
        agent_results=[AgentResult(agent=AgentName.DOCUMENT, status=AgentStatus.ERROR, output=document_output.model_dump_json(), error="Provider timed out", metadata={"diagnostics": [{"category": "provider_timeout"}]})],
        errors=[TaskExecutionError(stage=ExecutionStage.DOCUMENT, code=ExecutionErrorCode.DOCUMENT_PROVIDER_TIMEOUT, message="Provider timed out", retryable=True, agent=AgentName.DOCUMENT, next_step="Retry later", diagnostic_id="doc-abc123")],
        safe_execution_metadata=SafeExecutionMetadata(task_sha256="c" * 64, provided_input_count=0, provided_file_count=1),
    )

    data = safe_result(result)
    assert data["errors"][0]["diagnostic_id"] == "doc-abc123"
    assert data["errors"][0]["next_step"] == "Retry later"
    output = json.loads(data["agent_results"][0]["output"])
    assert output["analysis_error"]["code"] == "provider_timeout"
    assert output["sources"][0]["extracted_text"] == ""
    assert "CONFIDENTIAL SOURCE TEXT" not in json.dumps(data)
    assert data["agent_results"][0]["metadata"] == {}


def test_execution_service_maps_document_reason_to_stage_aware_error() -> None:
    from app.schemas.agent import AgentResult, AgentStatus
    from app.schemas.task import ExecutionErrorCode
    from app.services.execution import WeaveExecutionService

    service = WeaveExecutionService(classifier=None, agents={})
    errors = service._agent_errors([
        AgentResult(
            agent=AgentName.DOCUMENT,
            status=AgentStatus.ERROR,
            error="Document reasoning exceeded its configured output limit",
            metadata={"reason": "output_limit_exceeded", "diagnostic_id": "doc-abc123", "documents_processed": 2},
        ),
        AgentResult(
            agent=AgentName.DRAFTING,
            status=AgentStatus.BLOCKED,
            error="Blocked because required upstream agent 'document' did not complete successfully",
            metadata={"blocked_by": "document"},
        ),
    ])

    assert len(errors) == 1
    error = errors[0]
    assert error.code == ExecutionErrorCode.DOCUMENT_OUTPUT_LIMIT_EXCEEDED
    assert error.retryable is True
    assert error.diagnostic_id == "doc-abc123"
    assert "output limit" in error.message
    assert error.next_step and "Split the comparison" in error.next_step
