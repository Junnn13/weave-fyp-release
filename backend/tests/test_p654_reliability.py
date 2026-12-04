"""P6.5.4 regressions: schema repair guidance and traceable routing failures."""
from __future__ import annotations

from app.agents.research_reasoning import ResearchModel, _schema_retry_hint
from app.orchestration import validate_canonical_route
from app.routing.router_v04_experimental import capability_route_decision
from app.schemas.routing import AgentName
from app.services.task_storage import TaskStorage
from test_execution_service import FixedClassifier, FixedJudge, labels, registry, request
from test_research_agent import FakeLLM, llm_response, reasoning_payload
from test_research_evidence_contract import finding, prepared, reason, sources, web_evidence


SCOPE = "a" * 64


def test_schema_hint_names_evidence_basis_and_conflict_minimum() -> None:
    basis = _schema_retry_hint([
        {"field": "evidence.0.basis", "type": "missing"},
        {"field": "evidence.1.basis", "type": "missing"},
    ])
    assert basis.count("Every evidence item must include basis") == 1
    conflict = _schema_retry_hint([
        {"field": "conflicting_information.1.source_ids", "type": "too_short"},
    ])
    assert "at least two distinct fetched web source IDs" in conflict
    assert "unresolved_questions" in conflict


def test_missing_evidence_basis_retry_uses_specific_contract_feedback() -> None:
    missing = reasoning_payload(
        findings=[{
            "statement": "The synthetic rule requires review.",
            "supporting_source_ids": ["web-1"],
            "basis": "source_fact",
            "confidence": "medium",
        }],
        evidence=[web_evidence()],
    )
    del missing["evidence"][0]["basis"]
    valid = reason(
        finding("The synthetic rule requires review.", ["web-1"]),
        evidence=[web_evidence()],
    ).model_dump()
    llm = FakeLLM(llm_response(missing), llm_response(valid))
    call = ResearchModel(llm).reason(prepared(), sources())
    assert call.attempts == 2
    assert "Every evidence item must include basis" in llm.calls[1][1]
    assert "evidence.0.basis (missing)" in llm.calls[1][1]


def test_single_id_conflict_retry_uses_unresolved_question_guidance() -> None:
    invalid = reasoning_payload(conflicting_information=[{
        "description": "Synthetic conflict", "source_ids": ["web-1"]
    }])
    valid = reasoning_payload()
    llm = FakeLLM(llm_response(invalid), llm_response(valid))
    call = ResearchModel(llm).reason(prepared(), sources())
    assert call.attempts == 2
    assert "conflicting_information=[]" in llm.calls[1][1]
    assert "unresolved_questions" in llm.calls[1][1]


def test_research_only_route_is_supported_without_router_changes() -> None:
    decision = capability_route_decision(False, True, False, reasoning="synthetic")
    validate_canonical_route(decision.model_copy(update={"router_version": "router-v0.4"}))
    assert decision.agents == [AgentName.RESEARCH]


def test_routing_failure_records_a_separate_diagnostic_id() -> None:
    judge = FixedJudge((AgentName.RESEARCH,))
    judge.failure = RuntimeError("private provider body")
    from app.services.execution import WeaveExecutionService
    execution = WeaveExecutionService(
        classifier=FixedClassifier(), agents=registry([]), router_judge=judge
    )
    result = execution.execute_task(request())
    assert result.route is None
    assert result.errors[0].code.value == "routing_failed"
    assert result.errors[0].diagnostic_id
    assert result.errors[0].diagnostic_id.startswith("route-")
    assert "private" not in result.model_dump_json()


def test_history_search_accepts_exact_task_id_without_crossing_owner(tmp_path) -> None:
    store = TaskStorage(tmp_path / "tasks.sqlite3")
    try:
        first = store.create(SCOPE, "Synthetic first request", [])
        second = store.create("b" * 64, "Synthetic other owner", [])
        result = store.list(SCOPE, search=first)
        assert [item["id"] for item in result["items"]] == [first]
        assert store.list(SCOPE, search=second)["items"] == []
        assert store.get(SCOPE, second) is None
    finally:
        store.close()
