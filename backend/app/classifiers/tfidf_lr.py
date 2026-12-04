from __future__ import annotations

from dataclasses import dataclass

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline

from app.classifiers.base import BaseClassifier
from app.evaluation.dataset import TaskRow
from app.schemas.classification import (
    Beneficiary,
    ClassificationResult,
    ExecutionComplexity,
    InformationDependency,
    Recurrence,
    Trigger,
)


DIMENSIONS = (
    "trigger",
    "recurrence",
    "information_dependency",
    "beneficiary",
    "execution_complexity",
)


@dataclass
class TfidfLogisticRegressionClassifier(BaseClassifier):
    models: dict[str, Pipeline]

    @classmethod
    def train(cls, rows: list[TaskRow]) -> "TfidfLogisticRegressionClassifier":
        texts = [row.task_summary or row.task_text for row in rows]
        models: dict[str, Pipeline] = {}
        for dimension in DIMENSIONS:
            labels = [getattr(row.labels, dimension).value for row in rows]
            model = Pipeline(
                [
                    (
                        "tfidf",
                        TfidfVectorizer(
                            lowercase=True,
                            ngram_range=(1, 2),
                            min_df=1,
                            sublinear_tf=True,
                        ),
                    ),
                    (
                        "lr",
                        LogisticRegression(
                            max_iter=2500,
                            class_weight="balanced",
                            random_state=20261005,
                        ),
                    ),
                ]
            )
            model.fit(texts, labels)
            models[dimension] = model
        return cls(models=models)

    def predict(self, task_text: str) -> ClassificationResult:
        pred = {
            dimension: self.models[dimension].predict([task_text])[0]
            for dimension in DIMENSIONS
        }
        return ClassificationResult(
            trigger=Trigger(pred["trigger"]),
            recurrence=Recurrence(pred["recurrence"]),
            information_dependency=InformationDependency(pred["information_dependency"]),
            beneficiary=Beneficiary(pred["beneficiary"]),
            execution_complexity=ExecutionComplexity(pred["execution_complexity"]),
        )
