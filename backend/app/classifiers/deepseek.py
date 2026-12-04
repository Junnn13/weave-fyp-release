from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from pydantic import ValidationError

from app.classifiers.base import BaseClassifier
from app.llm.base import LLMProvider, LLMResponse
from app.schemas.classification import ClassificationResult


PROMPT_VERSION = "tribe-v2-2026-10-05"
DEFAULT_PROMPT_PATH = Path(__file__).resolve().parents[1] / "prompts" / "tribe_v2_classifier.md"


@dataclass
class DeepSeekClassifier(BaseClassifier):
    provider: LLMProvider
    prompt_path: Path = DEFAULT_PROMPT_PATH
    max_attempts: int = 3
    log_path: Path | None = None

    def _system_prompt(self) -> str:
        return self.prompt_path.read_text(encoding="utf-8")

    def _write_log(
        self,
        *,
        task_text: str,
        attempt: int,
        status: str,
        response: LLMResponse | None = None,
        error: str | None = None,
    ) -> None:
        if self.log_path is None:
            return
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "prompt_version": PROMPT_VERSION,
            "task_sha256": hashlib.sha256(task_text.encode("utf-8")).hexdigest(),
            "attempt": attempt,
            "status": status,
            "model": response.model if response else None,
            "request_id": response.request_id if response else None,
            "prompt_tokens": response.usage.prompt_tokens if response else None,
            "completion_tokens": response.usage.completion_tokens if response else None,
            "total_tokens": response.usage.total_tokens if response else None,
            "error": error,
        }
        with self.log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    def predict(self, task_text: str) -> ClassificationResult:
        last_error: Exception | None = None
        for attempt in range(1, self.max_attempts + 1):
            response: LLMResponse | None = None
            try:
                response = self.provider.complete_json(
                    system_prompt=self._system_prompt(),
                    user_prompt=(
                        "Classify the following task using TRIBE v2. Return JSON only.\n\n"
                        f"TASK:\n{task_text.strip()}"
                    ),
                )
                payload = json.loads(response.content)
                result = ClassificationResult.model_validate(payload)
                self._write_log(
                    task_text=task_text,
                    attempt=attempt,
                    status="success",
                    response=response,
                )
                return result
            except (json.JSONDecodeError, ValidationError, ValueError, RuntimeError, OSError) as exc:
                last_error = exc
                self._write_log(
                    task_text=task_text,
                    attempt=attempt,
                    status="retry" if attempt < self.max_attempts else "failed",
                    response=response,
                    error=f"{type(exc).__name__}: {exc}",
                )

        raise RuntimeError(
            f"TRIBE classification failed after {self.max_attempts} attempts: {last_error}"
        ) from last_error
