from pathlib import Path

from app.classifiers.deepseek import DeepSeekClassifier, PROMPT_VERSION
from app.llm.base import LLMProvider, LLMResponse, LLMUsage
from app.schemas.classification import (
    Beneficiary,
    ExecutionComplexity,
    InformationDependency,
    Recurrence,
    Trigger,
)


class FakeProvider(LLMProvider):
    def __init__(self, contents: list[str]):
        self.contents = list(contents)
        self.calls = 0

    def complete_json(self, *, system_prompt: str, user_prompt: str) -> LLMResponse:
        self.calls += 1
        content = self.contents.pop(0)
        return LLMResponse(
            content=content,
            model="fake",
            usage=LLMUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15),
            request_id=f"fake-{self.calls}",
        )


def valid_json() -> str:
    return """{
      \"trigger\": \"external\",
      \"recurrence\": \"ad_hoc_recurring\",
      \"information_dependency\": \"external_only\",
      \"beneficiary\": \"regulatory_facing\",
      \"execution_complexity\": \"sequential\"
    }"""


def test_deepseek_classifier_validates_canonical_contract(tmp_path: Path):
    classifier = DeepSeekClassifier(
        provider=FakeProvider([valid_json()]),
        log_path=tmp_path / "requests.jsonl",
    )
    result = classifier.predict("Check current NPRA rules and prepare a summary.")
    assert result.trigger == Trigger.EXTERNAL
    assert result.recurrence == Recurrence.AD_HOC_RECURRING
    assert result.information_dependency == InformationDependency.EXTERNAL_ONLY
    assert result.beneficiary == Beneficiary.REGULATORY_FACING
    assert result.execution_complexity == ExecutionComplexity.SEQUENTIAL
    log = (tmp_path / "requests.jsonl").read_text()
    assert PROMPT_VERSION in log
    assert '"status": "success"' in log


def test_deepseek_classifier_retries_invalid_json_then_succeeds():
    provider = FakeProvider(["not-json", valid_json()])
    classifier = DeepSeekClassifier(provider=provider, max_attempts=2)
    result = classifier.predict("Task")
    assert provider.calls == 2
    assert result.trigger == Trigger.EXTERNAL


def test_deepseek_classifier_rejects_extra_fields():
    provider = FakeProvider([
        """{
          \"trigger\": \"external\",
          \"recurrence\": \"ad_hoc_recurring\",
          \"information_dependency\": \"external_only\",
          \"beneficiary\": \"regulatory_facing\",
          \"execution_complexity\": \"sequential\",
          \"agent\": \"research\"
        }"""
    ])
    classifier = DeepSeekClassifier(provider=provider, max_attempts=1)
    try:
        classifier.predict("Task")
    except RuntimeError as exc:
        assert "failed after 1 attempts" in str(exc)
    else:
        raise AssertionError("extra classifier fields should be rejected")


def test_prompt_contains_canonical_json_labels():
    prompt = (Path(__file__).resolve().parents[1] / "app" / "prompts" / "tribe_v2_classifier.md").read_text()
    for value in (
        "external_only",
        "internal_only",
        "ad_hoc_recurring",
        "client_facing",
        "regulatory_facing",
        "conditional",
    ):
        assert value in prompt
    assert "JSON only" in prompt


def test_prompt_encodes_root_cause_and_ultimate_purpose_rules():
    prompt = (Path(__file__).resolve().parents[1] / "app" / "prompts" / "tribe_v2_classifier.md").read_text().lower()
    assert "root cause" in prompt
    assert "ultimate purpose" in prompt
