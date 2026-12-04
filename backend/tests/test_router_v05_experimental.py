import json
from pathlib import Path

import pytest

from app.evaluation.router_v05_development import evaluate_v05
from app.llm.base import LLMProvider, LLMResponse, LLMUsage
from app.routing import DEFAULT_ROUTER_VERSION
from app.routing.router_v04_experimental import CapabilityJudgeResult
from app.routing.router_v05_experimental import (
    DRAFTING_SYSTEM_PROMPT,
    CachedDraftingSpecialist,
    DraftingJudgeRecord,
    DraftingSpecialistResult,
    build_v05_route,
)


class FakeProvider(LLMProvider):
    def complete_json(self, *, system_prompt: str, user_prompt: str) -> LLMResponse:
        assert system_prompt == DRAFTING_SYSTEM_PROMPT
        assert user_prompt.startswith("TASK:\n")
        return LLMResponse(
            content=json.dumps({"needs_drafting": True, "reason": "substantive report"}),
            model="fake",
            usage=LLMUsage(10, 3, 13),
        )


def v04_result(*, document=True, research=True, drafting=False):
    return CapabilityJudgeResult(
        needs_document=document,
        needs_research=research,
        needs_drafting=drafting,
        unsupported_side_effect_requested=False,
        document_reason="document",
        research_reason="research",
        drafting_reason="drafting",
    )


def record(dev_id: str, drafting: bool) -> DraftingJudgeRecord:
    return DraftingJudgeRecord(
        dev_id=dev_id,
        task_sha256="0" * 64,
        reference_drafting=drafting,
        v04_drafting_prediction=False,
        v05_drafting_prediction=drafting,
        reason="synthetic reason",
        attempts=1,
        schema_retries=0,
        transport_retries=0,
        prompt_tokens=1,
        completion_tokens=1,
        total_tokens=2,
        model="fake",
        success=True,
        error=None,
        prompt_version="test",
        prompt_sha256="1" * 64,
    )


def test_specialist_json_parsing_is_strict() -> None:
    result = DraftingSpecialistResult.model_validate_json(
        '{"needs_drafting":true,"reason":"substantive message"}'
    )
    assert result.needs_drafting is True
    assert result.reason == "substantive message"
    with pytest.raises(ValueError):
        DraftingSpecialistResult.model_validate_json(
            '{"needs_drafting":true,"reason":"message","needs_research":true}'
        )


def test_cached_specialist_uses_mock_provider(tmp_path: Path) -> None:
    judge = CachedDraftingSpecialist(FakeProvider(), tmp_path / "predictions.jsonl")
    first = judge.judge("V05-1", "Draft a report", True, False)
    second = judge.judge("V05-1", "Draft a report", True, False)
    assert first == second
    assert first.v05_drafting_prediction is True
    assert first.total_tokens == 13


def test_route_is_canonical_and_substitutes_only_drafting() -> None:
    original = v04_result(document=True, research=True, drafting=False)
    assert build_v05_route(original, True) == ["document", "research", "drafting"]
    assert build_v05_route(original, False) == ["document", "research"]


def test_document_and_research_are_inherited_for_all_rows() -> None:
    rows = [
        {"dev_id": f"D{index}", "route_reference": "Document -> Research -> Drafting"}
        for index in range(120)
    ]
    originals = [v04_result() for _ in rows]
    specialist = [record(row["dev_id"], True) for row in rows]
    result = evaluate_v05(rows, originals, specialist)
    assert result["document_predictions_identical"] is True
    assert result["research_predictions_identical"] is True
    assert result["route_metrics"]["ordered_exact_count"] == 120


def test_v05_is_not_the_production_default() -> None:
    assert DEFAULT_ROUTER_VERSION == "router-v0.4"
