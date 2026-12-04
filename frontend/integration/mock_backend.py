"""Loopback-only FastAPI fixture for frontend HTTP integration tests.

Only the execution-service dependency is replaced. Requests still pass through
FastAPI validation and the application-owned WorkflowRuntime.
"""
from __future__ import annotations

import hashlib
import json
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.api.application import create_app  # noqa: E402
from app.api.dependencies import get_execution_service  # noqa: E402
from app.schemas.task import TaskExecutionResult, TaskRequest  # noqa: E402
from app.services.workflow_runtime import WorkflowRuntime  # noqa: E402


class DeterministicExecutionService:
    """Return typed synthetic results without constructing provider clients."""

    def execute_task(self, request: TaskRequest) -> TaskExecutionResult:
        if "[SLOW]" in request.task_text:
            time.sleep(0.8)

        digest = hashlib.sha256(request.task_text.encode()).hexdigest()
        base = {
            "task_id": request.task_id,
            "task_reference": f"sha256:{digest}",
            "classification": {
                "trigger": "internal",
                "recurrence": "one_time",
                "information_dependency": "hybrid",
                "beneficiary": "regulatory_facing",
                "execution_complexity": "sequential",
            },
            "route": {
                "agents": ["document", "research", "drafting"],
                "reasoning": "Internal records, public guidance and a written briefing are required.",
                "router_version": "router-v0.4",
            },
            "router_version": "router-v0.4",
            "execution_mode": request.execution_mode,
            "orchestration_status": "success",
            "agent_results": [],
            "final_output": None,
            "human_review_required": True,
            "warnings": [],
            "warning_details": [],
            "errors": [],
            "safe_execution_metadata": {
                "task_sha256": digest,
                "selected_agents": ["document", "research", "drafting"],
                "executed_agents": ["document", "research", "drafting"],
                "supported_agents": ["document", "research", "drafting"],
                "provided_input_count": len(request.provided_inputs),
                "provided_file_count": 0,
                "external_action_taken": False,
                "state_scope": "request",
                "workflow_duration_ms": 18.5,
            },
        }
        if "[ERROR]" in request.task_text:
            base.update({
                "orchestration_status": "error",
                "human_review_required": False,
                "errors": [{
                    "stage": "routing",
                    "code": "routing_failed",
                    "message": "The synthetic route could not be produced safely.",
                    "retryable": False,
                    "agent": None,
                }],
            })
            return TaskExecutionResult.model_validate(base)

        if "[P61-TABLE]" in request.task_text or "[P61-FAILURE]" in request.task_text:
            table = "\n".join([
                "## Source-by-source discrepancies",
                "",
                "The two fictional tenancy documents disagree on the payment date, deposit and break clause. Neither document is treated as controlling.",
                "",
                "| Issue | L01B_Fictional_Tenancy_Offer_Letter.docx | L01_Fictional_Tenancy_Agreement.docx | Evidence | Recommended action |",
                "| --- | --- | --- | --- | --- |",
                "| First payment date | 1 March 2027 | 31 March 2027 | Offer Letter, clause 2; Tenancy Agreement, clause 2 | Confirm the intended date before signature. |",
                "| Security deposit | RM 3,000 | RM 5,000 | Offer Letter, clause 3; Tenancy Agreement, schedule A | Reconcile the deposit with the landlord and client. |",
                "| Break clause | 12 months | 6 months | Offer Letter, clause 7; Tenancy Agreement, clause 9 | Obtain written instructions on the intended break period. |",
                "",
                "### Missing evidence",
                "",
                "- Neither fictional document records an agreed priority rule.",
                "- The Offer Letter does not identify the handover checklist attached to the Tenancy Agreement.",
            ])
            document = {
                "documents_processed": 2,
                "sources": [
                    {"id": "offer-a", "kind": "file", "format": "docx", "filename": "L01B_Fictional_Tenancy_Offer_Letter.docx", "extracted_text": "", "truncated": False, "coverage": {"selected_ids": ["s0001"], "omitted_ids": [], "fully_examined": False, "extraction_complete": True, "limitations": ["Word physical page numbers require rendering."]}},
                    {"id": "agreement-b", "kind": "file", "format": "docx", "filename": "L01_Fictional_Tenancy_Agreement.docx", "extracted_text": "", "truncated": False, "coverage": {"selected_ids": ["s0001"], "omitted_ids": [], "fully_examined": False, "extraction_complete": True, "limitations": ["Word physical page numbers require rendering."]}},
                ],
                "warnings": [
                    "DOCX extraction covers body paragraphs and tables; headers, footers, text boxes and images are not extracted.",
                    "Both documents are fictional test records, not authentic executed instruments.",
                ],
                "extraction_errors": [],
                "reasoning": {
                    "summary": table,
                    "relevant_facts": [
                        {"statement": "The Offer Letter states a 1 March 2027 payment date.", "basis": "source", "source_ids": ["offer-a"]},
                        {"statement": "The Tenancy Agreement states a 31 March 2027 payment date.", "basis": "source", "source_ids": ["agreement-b"]},
                    ],
                    "evidence": [
                        {"source_id": "offer-a", "source_name": "L01B_Fictional_Tenancy_Offer_Letter.docx", "source_type": "file", "locator": "Paragraph 8", "fact": "First payment date is 1 March 2027.", "basis": "source"},
                        {"source_id": "agreement-b", "source_name": "L01_Fictional_Tenancy_Agreement.docx", "source_type": "file", "locator": "Paragraph 11", "fact": "First payment date is 31 March 2027.", "basis": "source"},
                    ],
                    "missing_information": ["No agreed document-priority rule is recorded."],
                    "uncertainties": ["The documents conflict on the deposit and break clause."],
                    "warnings": [],
                },
                "reasoning_metadata": {"prompt_version": "document-reasoning-v2-2026-11-12", "model": "synthetic-fixture", "attempts": 1, "context_characters": 15315, "context_truncated": False, "total_tokens": 9193},
                "analysis_error": None,
            }
            if "[P61-FAILURE]" in request.task_text:
                document["reasoning"] = None
                document["reasoning_metadata"] = None
                document["analysis_error"] = {"code": "output_limit_exceeded", "message": "Document reasoning exceeded its configured output limit", "retryable": True, "diagnostic_id": "doc-p61fixture", "attempts": 2}
                base.update({
                    "orchestration_status": "error",
                    "human_review_required": False,
                    "route": {"agents": ["document"], "reasoning": "Synthetic Document-only fixture.", "router_version": "router-v0.4"},
                    "agent_results": [{"agent": "document", "status": "error", "output": json.dumps(document), "error": document["analysis_error"]["message"], "warnings": document["warnings"], "metadata": {"reason": "output_limit_exceeded", "diagnostic_id": "doc-p61fixture", "documents_processed": 2}, "duration_ms": 21877.0}],
                    "final_output": None,
                    "warnings": document["warnings"],
                    "errors": [{"stage": "document", "code": "document_output_limit_exceeded", "message": "The Document analysis response exceeded its configured output limit.", "retryable": True, "agent": "document", "next_step": "Split the comparison into smaller groups of documents or ask for fewer issues per task, then retry.", "diagnostic_id": "doc-p61fixture"}],
                })
                base["safe_execution_metadata"].update({"selected_agents": ["document"], "executed_agents": ["document"]})
                return TaskExecutionResult.model_validate(base)
            base.update({
                "route": {"agents": ["document"], "reasoning": "Synthetic Document-only comparison fixture.", "router_version": "router-v0.4"},
                "agent_results": [{"agent": "document", "status": "success", "output": json.dumps(document), "error": None, "warnings": document["warnings"], "metadata": {"output_schema": "DocumentOutput"}, "duration_ms": 10295.0}],
                "final_output": json.dumps(document),
                "human_review_required": False,
                "warnings": document["warnings"],
                "warning_details": [{"message": warning, "origin": "document", "reported_by": ["document"]} for warning in document["warnings"]],
            })
            base["safe_execution_metadata"].update({"selected_agents": ["document"], "executed_agents": ["document"]})
            return TaskExecutionResult.model_validate(base)

        document = {
            "documents_processed": 1,
            "sources": [{"id": "inline:record", "kind": "inline", "format": "json", "filename": None, "extracted_text": "Synthetic supplied record", "truncated": False}],
            "warnings": [], "extraction_errors": [],
            "reasoning": {"summary": "Supplied facts reviewed.", "relevant_facts": [{"statement": "Ownership confirmation remains outstanding.", "basis": "source", "source_ids": ["inline:record"]}], "evidence": [{"source_id": "inline:record", "source_name": "Provided inputs", "source_type": "inline", "locator": "record", "fact": "Ownership confirmation remains outstanding.", "basis": "source"}], "missing_information": ["Approval date"], "uncertainties": [], "warnings": []},
            "reasoning_metadata": {"total_tokens": 12},
        }
        research = {
            "summary": "Synthetic public guidance reviewed.",
            "findings": [{"statement": "Periodic review is required.", "supporting_source_ids": ["web:synthetic-guidance"], "basis": "source_fact", "confidence": "medium"}],
            "evidence": [{"source_id": "web:synthetic-guidance", "title": "Synthetic regulator guidance", "url": "https://example.test/guidance", "locator": None, "fact": "Periodic review is required.", "basis": "source_fact"}],
            "sources": [{"source_id": "web:synthetic-guidance", "title": "Synthetic regulator guidance", "url": "https://example.test/guidance", "quality_hint": "official", "fetched": True}],
            "unresolved_questions": [], "conflicting_information": [], "warnings": [],
            "metadata": {"total_tokens": 16},
        }
        if "[RESEARCH]" in request.task_text:
            research["evidence"][0]["locator"] = "Page 20"
            research["sources"][0].update({"content_type": "application/pdf", "page_count": 51, "pages_extracted": 36, "content_truncated": True})
            base.update({
                "route": {"agents": ["research"], "reasoning": "Synthetic Research-only fixture.", "router_version": "router-v0.4"},
                "agent_results": [{"agent": "research", "status": "success", "output": json.dumps(research), "error": None, "warnings": [], "metadata": {}, "duration_ms": 5}],
                "final_output": json.dumps(research), "human_review_required": False,
                "warnings": ["Synthetic PDF context includes only page labels 1, 20; other fetched text was omitted"],
            })
            base["safe_execution_metadata"].update({"selected_agents": ["research"], "executed_agents": ["research"]})
            return TaskExecutionResult.model_validate(base)
        if "[P654-PARTIAL]" in request.task_text:
            document = {
                "documents_processed": 1,
                "sources": [{"id": "inline:record", "kind": "inline", "format": "json", "filename": None, "extracted_text": "", "truncated": False}],
                "warnings": [], "extraction_errors": [],
                "reasoning": {
                    "summary": "The supplied record was reviewed; external coverage is incomplete.",
                    "relevant_facts": [{"statement": "The supplied record identifies an open ownership question.", "basis": "source", "source_ids": ["inline:record"]}],
                    "evidence": [{"source_id": "inline:record", "source_name": "Provided inputs", "source_type": "inline", "locator": "record", "fact": "Ownership confirmation remains outstanding.", "basis": "source"}],
                    "missing_information": ["Confirm the current owner."], "uncertainties": [], "warnings": [],
                },
                "reasoning_metadata": {"total_tokens": 12}, "analysis_error": None,
            }
            research = {
                "summary": "Only one validated public finding was retained.",
                "findings": [{"statement": "The synthetic regulator requires periodic review.", "supporting_source_ids": ["web:synthetic-guidance"], "basis": "source_fact", "confidence": "medium"}],
                "evidence": [{"source_id": "web:synthetic-guidance", "title": "Synthetic regulator guidance", "url": "https://example.test/guidance", "locator": "Page 20", "fact": "Periodic review is required.", "basis": "source_fact"}],
                "sources": [{"source_id": "web:synthetic-guidance", "title": "Synthetic regulator guidance", "url": "https://example.test/guidance", "quality_hint": "official", "fetched": True}],
                "unresolved_questions": ["Current guidance could not be fully verified."],
                "conflicting_information": [], "warnings": ["Synthetic partial-evidence fixture."],
                "metadata": {"reasoning_total_tokens": 16},
            }
            base.update({
                "orchestration_status": "error", "human_review_required": False,
                "agent_results": [
                    {"agent": "document", "status": "success", "output": json.dumps(document), "error": None, "warnings": [], "metadata": {"output_schema": "DocumentOutput"}, "duration_ms": 5},
                    {"agent": "research", "status": "error", "output": json.dumps(research), "error": "Research returned partial validated evidence; unsupported findings were excluded", "warnings": research["warnings"], "metadata": {"reason": "partial_evidence", "partial_salvage": {"discarded_findings": 1, "discarded_evidence": 0, "discarded_conflicts": 0}}, "duration_ms": 5},
                    {"agent": "drafting", "status": "blocked", "output": None, "error": "Blocked because required upstream agent research did not complete successfully", "warnings": [], "metadata": {"blocked_by": "research"}, "duration_ms": None},
                ],
                "final_output": None,
                "errors": [{"stage": "research", "code": "research_partial_evidence", "message": "Research retained only a validated subset of its evidence; unsupported findings and citations were excluded.", "retryable": True, "agent": "research", "next_step": "Review the validated partial findings and unresolved coverage; the requested external verification is incomplete.", "diagnostic_id": "research-p654fixture"}],
            })
            base["safe_execution_metadata"].update({"executed_agents": ["document", "research"]})
            return TaskExecutionResult.model_validate(base)
        if "[P655-EMAIL]" in request.task_text:
            document = {
                "documents_processed": 1,
                "sources": [{"id": "doc-1", "kind": "file", "format": "pdf", "filename": "synthetic-standard.pdf", "extracted_text": "", "truncated": False}],
                "warnings": [], "extraction_errors": [],
                "reasoning": {
                    "summary": "The supplied internal standard requires practical steps to protect personal data from unauthorised access or disclosure.",
                    "relevant_facts": [{"statement": "The internal standard requires practical security steps.", "basis": "source", "source_ids": ["doc-1"]}],
                    "evidence": [{"source_id": "doc-1", "source_name": "synthetic-standard.pdf", "source_type": "file", "locator": "Page 2", "fact": "Practical security steps are required.", "basis": "source"}],
                    "missing_information": ["The exposure size is not known."], "uncertainties": [], "warnings": [],
                },
                "reasoning_metadata": {"total_tokens": 10},
            }
            research = {
                "summary": "Public summaries mention notification deadlines, but the exact operative deadline was not confirmed from the official guideline text.",
                "findings": [{"statement": "A secondary summary mentions a 72-hour notification period and a 7-day data-subject notification period.", "supporting_source_ids": ["web-2"], "basis": "source_fact", "confidence": "low"}],
                "evidence": [{"source_id": "web-2", "title": "Secondary summary", "url": "https://example.test/secondary", "locator": None, "fact": "A secondary summary mentions 72 hours and 7 days.", "basis": "source_fact"}],
                "sources": [
                    {"source_id": "web-1", "title": "Official regulator page", "url": "https://regulator.example/breach", "fetched": True, "quality_hint": "official_government_or_regulator"},
                    {"source_id": "web-2", "title": "Secondary summary", "url": "https://example.test/secondary", "fetched": True, "quality_hint": "general_public_web_assess_authority"},
                ],
                "internal_sources": [], "finding_provenance": [],
                "unresolved_questions": ["Whether the exact operative deadline is 72 hours remains unconfirmed from the official guideline text."],
                "conflicting_information": [], "warnings": [],
            }
            drafting = {
                "title": "Synthetic breach email", "draft_type": "email", "audience": "Manager",
                "draft": "Subject: Possible data exposure\n\nDear Manager,\n\nWe should contain the exposure now and preserve access logs. Public summaries mention a 72-hour notification deadline and a 7-day data-subject deadline.\n\nUntil scope is verified, I suggest no external communication and no internal circulation of unverified numbers.\n\nKind regards,\n[Your name]",
                "key_points": ["Contain the exposure and preserve logs."],
                "evidence_used": [{"origin": "document", "source_id": "doc-1", "claim": "Practical security steps are required."}],
                "assumptions": [], "unresolved_items": ["Confirm the exact deadline against the official guideline."], "warnings": [],
                "human_review_required": True, "external_action_taken": False, "metadata": {"total_tokens": 20},
            }
            base.update({
                "route": {"agents": ["document", "research", "drafting"], "reasoning": "Synthetic P6.5.5 email fixture.", "router_version": "router-v0.4"},
                "agent_results": [
                    {"agent": "document", "status": "success", "output": json.dumps(document), "error": None, "warnings": [], "metadata": {}, "duration_ms": 5},
                    {"agent": "research", "status": "success", "output": json.dumps(research), "error": None, "warnings": [], "metadata": {}, "duration_ms": 5},
                    {"agent": "drafting", "status": "success", "output": json.dumps(drafting), "error": None, "warnings": [], "metadata": {}, "duration_ms": 5},
                ],
                "final_output": json.dumps(drafting), "human_review_required": True,
            })
            base["safe_execution_metadata"].update({"selected_agents": ["document", "research", "drafting"], "executed_agents": ["document", "research", "drafting"]})
            return TaskExecutionResult.model_validate(base)
        if "[BLOCKED]" in request.task_text:
            base.update({
                "orchestration_status": "error", "human_review_required": False,
                "agent_results": [
                    {"agent": "document", "status": "error", "output": None, "error": "Synthetic upstream failure", "warnings": [], "metadata": {}, "duration_ms": 5},
                    {"agent": "research", "status": "blocked", "output": None, "error": "Blocked by synthetic upstream failure", "warnings": [], "metadata": {}, "duration_ms": None},
                    {"agent": "drafting", "status": "blocked", "output": None, "error": "Blocked by synthetic upstream failure", "warnings": [], "metadata": {}, "duration_ms": None},
                ],
                "errors": [{"stage": "document", "code": "document_failed", "message": "Synthetic upstream failure", "retryable": False, "agent": "document"}],
            })
            base["safe_execution_metadata"]["executed_agents"] = ["document"]
            return TaskExecutionResult.model_validate(base)
        drafting = {
            "title": "Synthetic compliance review",
            "draft_type": "briefing", "audience": "Engagement lead",
            "draft": f"Review matter {request.provided_inputs.get('matter_reference', 'SYNTHETIC')} before approval.",
            "key_points": ["Ownership confirmation remains outstanding."],
            "evidence_used": [{"origin": "document", "source_id": "inline:record", "claim": "Ownership confirmation remains outstanding."}],
            "assumptions": [], "unresolved_items": ["Confirm approval date."], "warnings": [],
            "human_review_required": True, "external_action_taken": False,
            "metadata": {"total_tokens": 20},
        }
        outputs = [("document", document), ("research", research), ("drafting", drafting)]
        base["agent_results"] = [{
            "agent": name, "status": "success", "output": json.dumps(output),
            "error": None, "warnings": [],
            "metadata": {"output_schema": f"{name.title()}Output", "worker_thread": threading.current_thread().name},
            "duration_ms": 5.0,
        } for name, output in outputs]
        base["final_output"] = json.dumps(drafting)
        return TaskExecutionResult.model_validate(base)


runtime = WorkflowRuntime(max_active_workflows=1, max_queued_workflows=0, admission_timeout_seconds=0.1)
service = DeterministicExecutionService()
app = create_app(workflow_runtime=runtime)
app.dependency_overrides[get_execution_service] = lambda: service
