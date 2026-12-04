"""Synthetic contract checks; never call a live provider or load reference labels."""
import itertools
import json

import pytest
from pydantic import ValidationError

from app.llm.base import LLMResponse, LLMUsage
from app.routing.router_v041_reconciliation import (
    ORDER, ReconciliationResult, apply_reconciliation, reconcile,
    reconciliation_user_prompt,
)
from app.schemas.classification import ClassificationResult
from app.schemas.routing import RouteDecision


def labels():
    return ClassificationResult.model_validate(dict(
        trigger="internal", recurrence="one_time", information_dependency="internal_only",
        beneficiary="internal", execution_complexity="atomic"))


def original(agents=()):
    return RouteDecision(agents=list(agents), reasoning="saved baseline", router_version="router-v0.4")


def result(items):
    return ReconciliationResult.model_validate_json(json.dumps({"additions": items}), strict=True)


def test_all_baseline_and_missing_capability_combinations():
    bases = ("internal_source", "external_standard", "substantive_output")
    for bits in itertools.product((False, True), repeat=6):
        present = [a for a, b in zip(ORDER, bits[:3]) if b]
        additions = [dict(agent=a, basis=basis, reason="Necessary synthetic dependency")
                     for a, basis, add in zip(ORDER, bases, bits[3:]) if add and a not in present]
        before = original(present)
        after = apply_reconciliation(before, result(additions))
        assert set(before.agents) <= set(after.agents)
        assert after.agents == [a for a in ORDER if a in present or any(i["agent"] == a for i in additions)]
        assert before == original(present)
        RouteDecision.model_validate_json(after.model_dump_json())
        if not additions:
            assert after == before


@pytest.mark.parametrize("payload", [
    '{"additions": [], "extra": true}', '{"additions": "research"}', '{}',
    '{"additions": [{"agent":"research","basis":"internal_source","reason":"Long enough reason"}]}',
    '{"additions": [{"agent":"research","basis":"external_standard","reason":""}]}',
    '{"additions": [{"agent":"unknown","basis":"external_fact","reason":"Long enough reason"}]}',
    '```json\n{"additions": []}\n```',
])
def test_invalid_schema_rejected(payload):
    with pytest.raises(ValidationError):
        ReconciliationResult.model_validate_json(payload, strict=True)


def test_duplicate_and_existing_additions_rejected():
    item = dict(agent="research", basis="external_lookup", reason="Registry lookup explicitly required")
    with pytest.raises(ValidationError):
        result([item, item])
    with pytest.raises(ValueError):
        apply_reconciliation(original(["research"]), result([item]))


def test_prompt_whitelist_and_original_text_preserved():
    task = "  Synthetic request\nUse only supplied material.  "
    prompt = json.loads(reconciliation_user_prompt(task, labels(), original()))
    assert set(prompt) == {"task_text", "saved_tribe", "original_v04_route"}
    assert prompt["task_text"] == task
    assert set(prompt["saved_tribe"]) == set(labels().model_dump())
    assert set(prompt["original_v04_route"]) == {"agents", "reasoning", "router_version"}


def test_one_call_no_retry_even_on_invalid_response():
    class Provider:
        calls = 0
        def complete_json(self, **kwargs):
            self.calls += 1
            return LLMResponse("invalid", "synthetic", LLMUsage(), finish_reason="stop")
    provider = Provider()
    with pytest.raises(ValidationError):
        reconcile("Synthetic task", labels(), original(), provider)
    assert provider.calls == 1


def test_truncated_valid_json_rejected():
    class Provider:
        def complete_json(self, **kwargs):
            return LLMResponse('{"additions":[]}', "synthetic", LLMUsage(), finish_reason="length")
    with pytest.raises(ValueError, match="Incomplete"):
        reconcile("Synthetic task", labels(), original(), Provider())


def test_production_default_unchanged():
    from app.routing import DEFAULT_ROUTER
    from app.routing.router_v04 import route_v04
    assert DEFAULT_ROUTER is route_v04
