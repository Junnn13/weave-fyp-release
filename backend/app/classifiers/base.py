from __future__ import annotations

from abc import ABC, abstractmethod

from app.schemas.classification import ClassificationResult


class BaseClassifier(ABC):
    @abstractmethod
    def predict(self, task_text: str) -> ClassificationResult:
        raise NotImplementedError
