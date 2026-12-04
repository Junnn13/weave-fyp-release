from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Iterable

from app.classifiers.base import BaseClassifier
from app.evaluation.dataset import TaskRow
from app.evaluation.metrics import classification_metrics
from app.routing.router import route_task


def _route_string(agents) -> str:
    return " -> ".join(agent.value for agent in agents)


def load_expected_routes(path: str | Path) -> dict[str, str]:
    expected: dict[str, str] = {}
    with Path(path).open("r", encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            route = (row.get("expected_route") or "").strip().lower()
            if route:
                expected[(row.get("ID") or "").strip()] = route
    return expected


def evaluate_classifier(
    *,
    classifier: BaseClassifier,
    heldout: Iterable[TaskRow],
    expert_routes_path: str | Path,
    output_path: str | Path,
    summary_path: str | Path,
    condition_name: str,
) -> dict:
    rows = list(heldout)
    expected_routes = load_expected_routes(expert_routes_path)
    predictions = [classifier.predict(row.task_summary or row.task_text) for row in rows]
    metrics = classification_metrics([row.labels for row in rows], predictions)

    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)

    comparable = 0
    route_correct = 0
    with output.open("w", encoding="utf-8", newline="") as fh:
        fieldnames = [
            "condition",
            "ID",
            "task_summary",
            "expected_trigger",
            "predicted_trigger",
            "expected_recurrence",
            "predicted_recurrence",
            "expected_information_dependency",
            "predicted_information_dependency",
            "expected_beneficiary",
            "predicted_beneficiary",
            "expected_execution_complexity",
            "predicted_execution_complexity",
            "expert_route",
            "predicted_route",
            "route_correct",
        ]
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for row, pred in zip(rows, predictions, strict=True):
            predicted_route = route_task(row.task_summary or row.task_text, pred)
            predicted_route_str = _route_string(predicted_route.agents)
            expert = expected_routes.get(row.task_id, "")
            correct: str | bool = ""
            if expert:
                comparable += 1
                correct_bool = predicted_route_str == expert
                route_correct += int(correct_bool)
                correct = correct_bool
            writer.writerow(
                {
                    "condition": condition_name,
                    "ID": row.task_id,
                    "task_summary": row.task_summary,
                    "expected_trigger": row.labels.trigger.value,
                    "predicted_trigger": pred.trigger.value,
                    "expected_recurrence": row.labels.recurrence.value,
                    "predicted_recurrence": pred.recurrence.value,
                    "expected_information_dependency": row.labels.information_dependency.value,
                    "predicted_information_dependency": pred.information_dependency.value,
                    "expected_beneficiary": row.labels.beneficiary.value,
                    "predicted_beneficiary": pred.beneficiary.value,
                    "expected_execution_complexity": row.labels.execution_complexity.value,
                    "predicted_execution_complexity": pred.execution_complexity.value,
                    "expert_route": expert,
                    "predicted_route": predicted_route_str,
                    "route_correct": str(correct).lower() if correct != "" else "",
                }
            )

    summary = {
        "condition": condition_name,
        "heldout_size": len(rows),
        "classification_metrics": metrics,
        "expert_routes_completed": comparable,
        "routing_metrics_available": comparable == len(rows),
        "route_accuracy": (route_correct / comparable) if comparable else None,
        "prediction_log": str(output),
    }
    summary_file = Path(summary_path)
    summary_file.parent.mkdir(parents=True, exist_ok=True)
    summary_file.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary
