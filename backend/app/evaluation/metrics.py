from __future__ import annotations

from collections import OrderedDict

from sklearn.metrics import accuracy_score, f1_score

from app.schemas.classification import ClassificationResult


DIMENSIONS = OrderedDict(
    [
        ("trigger", "Trigger"),
        ("recurrence", "Recurrence"),
        ("information_dependency", "Information Dependency"),
        ("beneficiary", "Beneficiary"),
        ("execution_complexity", "Execution Complexity"),
    ]
)


def classification_metrics(
    expected: list[ClassificationResult],
    predicted: list[ClassificationResult],
) -> dict[str, float]:
    metrics: dict[str, float] = {}
    exact_matches = []

    for field in DIMENSIONS:
        y_true = [getattr(item, field).value for item in expected]
        y_pred = [getattr(item, field).value for item in predicted]
        metrics[f"{field}_accuracy"] = float(accuracy_score(y_true, y_pred))
        metrics[f"{field}_macro_f1"] = float(f1_score(y_true, y_pred, average="macro", zero_division=0))

    for truth, pred in zip(expected, predicted, strict=True):
        exact_matches.append(truth == pred)
    metrics["tribe_exact_match_accuracy"] = sum(exact_matches) / len(exact_matches)
    return metrics


def route_accuracy(expected_routes: list[list[str]], predicted_routes: list[list[str]]) -> float:
    if not expected_routes:
        raise ValueError("No expert routes are available for route accuracy.")
    return sum(e == p for e, p in zip(expected_routes, predicted_routes, strict=True)) / len(expected_routes)
