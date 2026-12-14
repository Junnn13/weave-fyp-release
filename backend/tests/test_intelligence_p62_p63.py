"""Tests for the intelligence dashboard, document library and research evidence."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import httpx
import pytest

from api_test_support import create_app
from app.api.dependencies import get_document_storage, get_execution_service
from app.api.research_routes import EVIDENCE_PATH, _evidence
from app.schemas.task import (
    ExecutionMode, OrchestrationStatus, SafeExecutionMetadata, TaskExecutionResult,
)
from app.services.document_storage import DocumentStorage
from app.services.task_storage import TaskStorage, owner


SCOPE = "a" * 64
OTHER = "b" * 64


def attachment(identifier, filename, size=12):
    return {"id": identifier, "filename": filename, "media_type": "text/plain", "size_bytes": size, "created_at": 1000.0, "expires_at": 90000.0}


def document_output(sources, extraction_errors=None, evidence_ids=None):
    return json.dumps({
        "sources": [
            {"id": source["id"], "filename": source.get("filename"), "coverage": {"selected_ids": ["s1"] if source.get("retrieved") else []}}
            for source in sources
        ],
        "extraction_errors": extraction_errors or [],
        "reasoning": {"evidence": [{"source_id": item} for item in (evidence_ids or [])]},
    })


def insert_task(store, identifier, created_at, *, classification, route_agents, executed_agents, agent_results,
                attachments, fulfilment, errors=None, status="completed", execution_status="success",
                duration_ms=None):
    result = {
        "classification": classification,
        "route": {"agents": route_agents, "reasoning": "Synthetic recorded rationale", "router_version": "router-v0.4"} if route_agents is not None else None,
        "agent_results": agent_results,
        "safe_execution_metadata": {"executed_agents": executed_agents, "workflow_duration_ms": duration_ms},
        "errors": errors or [],
        "final_output": "{}" if status == "completed" else None,
    }
    with store.connect() as db:
        db.execute(
            "INSERT INTO tasks(id,owner,task_text,created_at,updated_at,status,execution_status,review_status,review_note,attachments,result,error_summary,fulfilment,finished_at,operational) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (identifier, owner(SCOPE), f"Synthetic task {identifier}", created_at, created_at, status,
             execution_status, "unreviewed", "", json.dumps(attachments), json.dumps(result),
             None, json.dumps(fulfilment) if fulfilment else None, created_at,
             json.dumps({"executed_agents": executed_agents, "duration_ms": duration_ms})),
        )


@pytest.fixture
def store(tmp_path):
    value = TaskStorage(tmp_path / "tasks.sqlite3")
    yield value
    value.close()


def seed_intelligence(store):
    doc1, doc2, doc3 = "1" * 32, "2" * 32, "3" * 32
    insert_task(store, "t1" * 16, 1000, classification={"trigger": "external", "recurrence": "one_time", "information_dependency": "external_only", "beneficiary": "client_facing", "execution_complexity": "atomic"}, route_agents=["document"], executed_agents=["document"], agent_results=[{"agent": "document", "status": "success", "output": document_output([{"id": doc1, "filename": "one.txt", "retrieved": True}], evidence_ids=[doc1])}], attachments=[attachment(doc1, "one.txt"), attachment(doc2, "two.txt")], fulfilment={"status": "completed", "issues": [], "next_steps": []}, duration_ms=1000)
    insert_task(store, "t2" * 16, 2000, classification={"trigger": "internal", "recurrence": "recurring", "information_dependency": "hybrid", "beneficiary": "internal", "execution_complexity": "sequential"}, route_agents=["document", "drafting"], executed_agents=["document", "drafting"], agent_results=[{"agent": "document", "status": "success", "output": document_output([{"id": doc1, "filename": "one.txt", "retrieved": True}])}, {"agent": "drafting", "status": "success", "output": "{}"}], attachments=[attachment(doc1, "one.txt")], fulfilment={"status": "partial", "issues": ["Synthetic limitation"], "next_steps": ["Review"]}, duration_ms=3000)
    insert_task(store, "t3" * 16, 3000, classification={"trigger": "external", "recurrence": "one_time", "information_dependency": "hybrid", "beneficiary": "regulatory_facing", "execution_complexity": "conditional"}, route_agents=["research"], executed_agents=["research"], agent_results=[{"agent": "research", "status": "error", "error": "Synthetic research failure"}], attachments=[], fulfilment={"status": "unable_to_answer", "issues": ["No validated evidence"], "next_steps": ["Retry"]}, errors=[{"stage": "research", "code": "research_failed", "message": "Synthetic research failure", "agent": "research"}], status="failed", execution_status="error", duration_ms=5000)
    insert_task(store, "t4" * 16, 4000, classification={"trigger": "internal", "recurrence": "ad_hoc_recurring", "information_dependency": "internal_only", "beneficiary": "internal", "execution_complexity": "atomic"}, route_agents=["document"], executed_agents=["document"], agent_results=[{"agent": "document", "status": "error", "error": "Synthetic extraction failure", "output": document_output([], extraction_errors=[{"id": doc3, "code": "malformed_json"}])}], attachments=[attachment(doc3, "three.json")], fulfilment={"status": "failed", "issues": ["Extraction failed"], "next_steps": ["Attach readable file"]}, errors=[{"stage": "document", "code": "document_extraction_failed", "message": "No readable document content", "agent": "document"}], status="failed", execution_status="error", duration_ms=7000)
    insert_task(store, "t5" * 16, 5000, classification=None, route_agents=[], executed_agents=[], agent_results=[], attachments=[], fulfilment=None)
    insert_task(store, "t6" * 16, 6000, classification={"trigger": "external", "recurrence": "one_time", "information_dependency": "external_only", "beneficiary": "client_facing", "execution_complexity": "atomic"}, route_agents=["document"], executed_agents=["document"], agent_results=[{"agent": "document", "status": "success", "output": document_output([])}], attachments=[], fulfilment={"status": "completed", "issues": [], "next_steps": []}, duration_ms=9000)
    return doc1, doc2, doc3


def test_intelligence_metrics_routes_and_document_funnel(store):
    doc1, doc2, doc3 = seed_intelligence(store)
    data = store.intelligence(SCOPE)
    assert data["sample_size"] == 6
    assert data["kpis"]["tasks_classified"] == {"value": 5, "denominator": 6, "missing": 1}
    assert data["kpis"]["agent_execution_success"] == {
        "value": 4, "successful": 4, "attempted": 6, "rate": 4 / 6,
        "errors": 2, "unknown": 0, "excluded_blocked": 0, "excluded_skipped": 0,
    }
    assert data["kpis"]["multi_agent_workflows"] == {"value": 1, "executed_workflows": 5, "proportion": 0.2}
    assert data["kpis"]["median_execution_time"]["value"] == 5000
    assert data["kpis"]["median_execution_time"]["eligible"] == 5
    assert data["kpis"]["median_execution_time"]["missing"] == 0
    assert data["kpis"]["median_execution_time"]["excluded_unexecuted"] == 1
    assert data["kpis"]["median_execution_time"]["excluded_in_progress"] == 0
    assert data["kpis"]["tasks_fulfilled"]["value"] == 2
    assert data["kpis"]["tasks_fulfilled"]["unverified"] == 1
    assert data["kpis"]["needs_attention"] == {"value": 3, "failed": 1, "partial": 1, "unable_to_answer": 1}
    assert data["tribe"]["denominator"] == 5 and data["tribe"]["missing"] == 1
    trigger = next(item for item in data["tribe"]["dimensions"] if item["key"] == "trigger")
    assert {item["label"]: item["count"] for item in trigger["labels"]} == {"external": 3, "internal": 2}
    selected = {item["key"]: item["count"] for item in data["routes"]["selected_combinations"]}
    assert selected["document"] == 3 and selected["document+drafting"] == 1 and selected["research"] == 1 and selected["none"] == 1
    executed = {item["key"]: item["count"] for item in data["routes"]["executed_combinations"]}
    assert executed["document"] == 3 and executed["document+drafting"] == 1 and executed["research"] == 1 and executed["none"] == 1
    assert data["routes"]["agents"]["document"]["selected"] == 4
    assert data["routes"]["agents"]["document"]["executed"] == 4
    assert data["routes"]["agents"]["document"]["success"] == 3
    assert data["routes"]["agents"]["document"]["error"] == 1
    assert data["documents"]["accepted"] == 3
    assert data["documents"]["extracted"] == 1
    assert data["documents"]["retrieved"] == 1
    assert data["documents"]["cited"] == 1
    assert data["documents"]["multi_file_tasks"] == 1
    assert data["documents"]["units"] == "unique attachment IDs"
    assert data["documents"]["subset_checks"] == {"accepted_not_extracted": 2, "extracted_not_accepted": 0, "retrieved_not_extracted": 0, "cited_not_extracted": 0, "cumulative_valid": True}
    assert data["documents"]["processing_failures"] == [{"label": "malformed_json", "count": 1}]
    assert {item["task_id"] for item in data["attention"]} == {"t3" * 16, "t4" * 16, "t2" * 16}
    trace = next(item for item in data["traces"] if item["task_id"] == "t1" * 16)
    assert trace["classification"]["trigger"] == "external"
    assert trace["route"]["reasoning"] == "Synthetic recorded rationale"
    assert trace["executed_agents"] == ["document"]
    assert trace["fulfilment"] == "completed"
    usage = store.document_usage(SCOPE)
    assert usage[doc1]["task_ids"] == ["t1" * 16, "t2" * 16]
    assert usage[doc1]["extracted"] and usage[doc1]["retrieved"] and usage[doc1]["cited"]
    assert usage[doc2]["extracted"] is False
    assert usage[doc3]["extraction_error_codes"] == ["malformed_json"]
    assert store.intelligence(OTHER)["sample_size"] == 0


def test_intelligence_date_filter_preserves_definitions(store):
    seed_intelligence(store)
    data = store.intelligence(SCOPE, since=3000, until=6000)
    assert data["sample_size"] == 3
    assert data["range"] == {"since": 3000, "until": 6000, "timezone": "UTC"}
    assert data["kpis"]["tasks_classified"]["value"] == 2
    assert data["kpis"]["agent_execution_success"]["attempted"] == 2
    assert data["kpis"]["agent_execution_success"]["successful"] == 0
    assert data["kpis"]["agent_execution_success"]["rate"] == 0
    assert data["kpis"]["multi_agent_workflows"] == {"value": 0, "executed_workflows": 2, "proportion": 0}
    assert data["kpis"]["median_execution_time"]["value"] == 6000
    assert data["kpis"]["median_execution_time"]["eligible"] == 2
    assert data["kpis"]["median_execution_time"]["excluded_unexecuted"] == 1
    assert data["kpis"]["needs_attention"]["value"] == 2


def test_agent_execution_and_duration_exclusions(store):
    """Blocked/skipped agents never count as attempts; durations exclude in-progress and unexecuted tasks."""
    insert_task(
        store, "e1" * 16, 1000, classification=None,
        route_agents=["document"], executed_agents=["document"],
        agent_results=[{"agent": "document", "status": "success"}],
        attachments=[], fulfilment={"status": "completed", "issues": [], "next_steps": []},
        duration_ms=1000,
    )
    insert_task(
        store, "e2" * 16, 2000, classification=None,
        route_agents=["document", "research", "drafting"],
        executed_agents=["document", "research", "drafting"],
        agent_results=[
            {"agent": "document", "status": "success"},
            {"agent": "research", "status": "blocked"},
            {"agent": "drafting", "status": "skipped"},
        ],
        attachments=[], fulfilment={"status": "partial", "issues": ["Synthetic"], "next_steps": []},
        duration_ms=None,
    )
    insert_task(
        store, "e3" * 16, 3000, classification=None,
        route_agents=[], executed_agents=[], agent_results=[],
        attachments=[], fulfilment={"status": "failed", "issues": ["Synthetic"], "next_steps": []},
        status="failed", execution_status="error", duration_ms=5000,
    )
    insert_task(
        store, "e4" * 16, 4000, classification=None,
        route_agents=["document"], executed_agents=["document"],
        agent_results=[{"agent": "document", "status": "success"}],
        attachments=[], fulfilment=None, status="running", duration_ms=7000,
    )
    insert_task(
        store, "e5" * 16, 5000, classification=None,
        route_agents=["research"], executed_agents=["research"],
        agent_results=[{"agent": "research", "status": "error"}],
        attachments=[], fulfilment={"status": "failed", "issues": ["Synthetic"], "next_steps": []},
        status="failed", execution_status="error", duration_ms=3000,
    )
    data = store.intelligence(SCOPE)
    success = data["kpis"]["agent_execution_success"]
    assert success["attempted"] == 4
    assert success["successful"] == 3
    assert success["errors"] == 1
    assert success["rate"] == 0.75
    assert success["excluded_blocked"] == 1
    assert success["excluded_skipped"] == 1
    assert data["kpis"]["multi_agent_workflows"] == {"value": 0, "executed_workflows": 4, "proportion": 0}
    median_time = data["kpis"]["median_execution_time"]
    assert median_time["value"] == 2000
    assert median_time["eligible"] == 2
    assert median_time["missing"] == 1
    assert median_time["excluded_unexecuted"] == 1
    assert median_time["excluded_in_progress"] == 1
    assert data["routes"]["agents"]["research"]["blocked"] == 1
    assert data["routes"]["agents"]["drafting"]["skipped"] == 1


def test_empty_intelligence_returns_defined_empty_kpis(store):
    data = store.intelligence(SCOPE)
    assert data["sample_size"] == 0
    assert data["kpis"]["tasks_classified"] == {"value": 0, "denominator": 0, "missing": 0}
    assert data["kpis"]["agent_execution_success"] == {
        "value": 0, "successful": 0, "attempted": 0, "rate": None,
        "errors": 0, "unknown": 0, "excluded_blocked": 0, "excluded_skipped": 0,
    }
    assert data["kpis"]["multi_agent_workflows"] == {"value": 0, "executed_workflows": 0, "proportion": None}
    assert data["kpis"]["median_execution_time"]["value"] is None
    assert data["kpis"]["median_execution_time"]["eligible"] == 0
    assert data["kpis"]["median_execution_time"]["missing"] == 0


def test_research_evidence_is_read_only_and_exact():
    before = hashlib.sha256(EVIDENCE_PATH.read_bytes()).hexdigest()
    data = _evidence()
    after = hashlib.sha256(EVIDENCE_PATH.read_bytes()).hexdigest()
    assert before == after
    assert data["read_only"] is True
    frozen = next(item for item in data["collections"] if item["id"] == "router_v04_frozen")
    professional = next(item for item in data["collections"] if item["id"] == "professional_45_v04")
    trigger = next(item for item in data["collections"] if item["id"] == "trigger_reliability_45")
    assert frozen["sample_size"] == 40 and "31/40 (77.5%)" in {item["result"] for item in frozen["metrics"]}
    assert professional["sample_size"] == 45 and "18/45 (40.0%)" in {item["result"] for item in professional["metrics"]}
    assert trigger["sample_size"] == 45 and any(item["result"] == "0.4739" for item in trigger["metrics"])
    assert any("Do not combine" in item for item in data["interpretation_guardrails"])


@pytest.fixture
async def client(tmp_path, monkeypatch):
    monkeypatch.setenv("WEAVE_DOCUMENT_ROOT", str(tmp_path / "documents"))
    monkeypatch.setenv("WEAVE_TASK_DB", str(tmp_path / "tasks.sqlite3"))
    (tmp_path / "documents").mkdir()
    get_document_storage.cache_clear()
    app = create_app()
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as c:
            yield c, app, tmp_path
    get_document_storage.cache_clear()


@pytest.mark.anyio
async def test_document_library_derives_processing_and_policy(client):
    c, app, root = client
    uploaded = await c.post("/api/documents", files={"file": ("terms.txt", b"Payment within 30 days", "text/plain")})
    assert uploaded.status_code == 201
    meta = uploaded.json()
    task_scope = "c" * 64
    c.cookies.set("weave_task_scope", task_scope)
    result = {"sources": [{"id": meta["id"], "filename": meta["filename"], "coverage": {"selected_ids": ["s1"]}}], "extraction_errors": [], "reasoning": {"evidence": [{"source_id": meta["id"]}]}}
    with app.state.task_storage.connect() as db:
        db.execute("INSERT INTO tasks(id,owner,task_text,created_at,updated_at,status,execution_status,review_status,review_note,attachments,result,fulfilment,operational) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   ("a" * 32, owner(task_scope), "Synthetic task", 1000, 1000, "completed", "success", "unreviewed", "", json.dumps([meta]), json.dumps({"agent_results": [{"agent": "document", "status": "success", "output": json.dumps(result)}]}), json.dumps({"status": "completed"}), json.dumps({})))
    response = await c.get("/api/documents/library")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["policy"]["max_file_bytes"] == 20_000_000
    assert body["policy"]["max_pdf_pages"] == 300
    assert body["policy"]["max_files_per_task"] == 20
    assert body["policy"]["retention_hours"] == 24
    document = next(item for item in body["documents"] if item["id"] == meta["id"])
    assert document["associated_task_count"] == 1
    assert document["processing"] == {"status": "extracted", "extracted": True, "retrieved": True, "cited": True, "extraction_error_codes": []}
    c.cookies.set("weave_upload_scope", "d" * 64)
    assert (await c.get("/api/documents/library")).json()["documents"] == []


class CapturingService:
    def __init__(self):
        self.requests = []

    def execute_task(self, request):
        self.requests.append(request)
        return TaskExecutionResult(
            task_id=request.task_id,
            task_reference="sha256:" + "a" * 64,
            router_version="router-v0.4",
            execution_mode=ExecutionMode.EXECUTABLE_NOW,
            orchestration_status=OrchestrationStatus.ERROR,
            agent_results=[],
            errors=[],
            safe_execution_metadata=SafeExecutionMetadata(task_sha256="a" * 64, provided_input_count=0, provided_file_count=len(request.provided_files)),
        )


@pytest.mark.anyio
async def test_existing_documents_are_reused_as_distinct_sources(client):
    c, app, root = client
    first = (await c.post("/api/documents", files={"file": ("one.txt", b"one", "text/plain")})).json()
    second = (await c.post("/api/documents", files={"file": ("two.txt", b"two", "text/plain")})).json()
    third = (await c.post("/api/documents", files={"file": ("three.txt", b"three", "text/plain")})).json()
    capture = CapturingService()
    app.dependency_overrides[get_execution_service] = lambda: capture
    response = await c.post("/api/tasks", json={"task_id": "server-assigned", "task_text": "Compare all three attached documents.", "upload_ids": [first["id"], second["id"], third["id"]]})
    assert response.status_code == 200, response.text
    provided = capture.requests[0].provided_files
    assert [item.id for item in provided] == [first["id"], second["id"], third["id"]]
    assert len({item.id for item in provided}) == 3
    detail = await c.get(f"/api/tasks/{response.json()['task_id']}")
    persisted = {item["id"] for item in detail.json()["attachments"]}
    assert persisted == {first["id"], second["id"], third["id"]}
    # The same stored files can be reused in a later task without new uploads.
    second_response = await c.post("/api/tasks", json={"task_id": "server-assigned-2", "task_text": "Reuse all three again.", "upload_ids": [first["id"], second["id"], third["id"]]})
    assert second_response.status_code == 200
    assert [item.id for item in capture.requests[1].provided_files] == [first["id"], second["id"], third["id"]]
