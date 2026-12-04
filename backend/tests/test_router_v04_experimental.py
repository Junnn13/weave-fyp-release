import json
from pathlib import Path

import numpy as np

from app.llm.base import LLMResponse, LLMUsage
from app.routing.router_v04_experimental import (
    JUDGE_SYSTEM_PROMPT,
    PROTOTYPES,
    CachedCapabilityJudge,
    CapabilityJudgeResult,
    capabilities_to_route,
    semantic_capability_scores,
)


def test_capabilities_convert_to_canonical_route() -> None:
    assert capabilities_to_route(False, False, False) == []
    assert capabilities_to_route(True, True, True) == ["document", "research", "drafting"]
    assert capabilities_to_route(False, True, True) == ["research", "drafting"]


class DeterministicEncoder:
    def encode(self, sentences, **kwargs):
        vectors = []
        for sentence in sentences:
            value = sum(sentence.encode("utf-8"))
            vector = np.array([value % 17 + 1, value % 23 + 1, value % 31 + 1], dtype=float)
            vectors.append(vector / np.linalg.norm(vector))
        return np.asarray(vectors)


def test_semantic_prototype_scoring_is_deterministic() -> None:
    first = semantic_capability_scores(["Review the supplied file."], DeterministicEncoder())
    second = semantic_capability_scores(["Review the supplied file."], DeterministicEncoder())
    assert first == second
    assert all(1 <= first[0][capability].closest_prototype_index <= 8 for capability in PROTOTYPES)


def test_deepseek_judge_json_parsing() -> None:
    parsed = CapabilityJudgeResult.model_validate_json(json.dumps({
        "needs_document": True, "needs_research": False, "needs_drafting": True,
        "unsupported_side_effect_requested": False, "document_reason": "provided invoice",
        "research_reason": "no public lookup", "drafting_reason": "email requested",
    }))
    assert parsed.needs_document and parsed.needs_drafting and not parsed.needs_research


class FakeProvider:
    def __init__(self):
        self.calls = 0

    def complete_json(self, **kwargs):
        self.calls += 1
        return LLMResponse(
            content=json.dumps({
                "needs_document": True, "needs_research": False, "needs_drafting": False,
                "unsupported_side_effect_requested": False, "document_reason": "record",
                "research_reason": "none", "drafting_reason": "none",
            }),
            model="fake", usage=LLMUsage(10, 5, 15), request_id="one",
        )


def test_successful_judge_result_is_cached_and_reused(tmp_path: Path) -> None:
    provider = FakeProvider()
    cache = tmp_path / "judge.jsonl"
    judge = CachedCapabilityJudge(provider, cache)
    first = judge.judge("D1", "Read the record", {"trigger": "internal"})
    second = judge.judge("D1", "Read the record", {"trigger": "internal"})
    assert first == second
    assert provider.calls == 1
    reloaded = CachedCapabilityJudge(FakeProvider(), cache)
    assert reloaded.judge("D1", "Read the record", {"trigger": "internal"}) == first


def test_no_benchmark_specific_entities_in_semantic_prototypes_or_rules() -> None:
    semantic_text = " ".join(p for prototypes in PROTOTYPES.values() for p in prototypes).lower()
    prohibited = ("google scholar", "dblp", "irs", "osrm", "webarena", "officebench", "gdpval")
    assert not any(name in semantic_text for name in prohibited)
    assert "EXAMPLE 1" in JUDGE_SYSTEM_PROMPT and "EXAMPLE 3" in JUDGE_SYSTEM_PROMPT
