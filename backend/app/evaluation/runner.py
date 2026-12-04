from __future__ import annotations

import csv
import json
from pathlib import Path

from app.classifiers.tfidf_lr import TfidfLogisticRegressionClassifier
from app.evaluation.dataset import load_dataset, split_dataset
from app.evaluation.metrics import classification_metrics
from app.routing.keyword_baseline import keyword_route
from app.routing.router import route_task


def _route_string(agents) -> str:
    return " -> ".join(agent.value for agent in agents)


def run_phase1_evaluation(
    dataset_path: str | Path,
    split_manifest_path: str | Path,
    expert_routes_path: str | Path,
    output_dir: str | Path,
) -> dict:
    rows = load_dataset(dataset_path)
    train, heldout = split_dataset(rows, split_manifest_path)
    model = TfidfLogisticRegressionClassifier.train(train)

    tfidf_predictions = [model.predict(row.task_summary or row.task_text) for row in heldout]
    metrics = classification_metrics([row.labels for row in heldout], tfidf_predictions)

    expert_routes: dict[str, str] = {}
    with Path(expert_routes_path).open("r", encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            if row.get("expected_route", "").strip():
                expert_routes[row["ID"]] = row["expected_route"].strip()

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    prediction_path = out_dir / "phase1_predictions.csv"

    comparable = 0
    keyword_correct = 0
    tfidf_route_correct = 0
    oracle_route_correct = 0
    with prediction_path.open("w", encoding="utf-8", newline="") as fh:
        fieldnames = [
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
            "keyword_route",
            "tfidf_route",
            "oracle_route",
            "keyword_route_correct",
            "tfidf_route_correct",
            "oracle_route_correct",
        ]
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for row, pred in zip(heldout, tfidf_predictions, strict=True):
            keyword = keyword_route(row.task_summary or row.task_text)
            tfidf_route = route_task(row.task_summary or row.task_text, pred)
            oracle_route = route_task(row.task_summary or row.task_text, row.labels)
            expert = expert_routes.get(row.task_id, "")
            keyword_str = _route_string(keyword.agents)
            tfidf_str = _route_string(tfidf_route.agents)
            oracle_str = _route_string(oracle_route.agents)
            kw_correct = ""
            tf_correct = ""
            oracle_correct = ""
            if expert:
                comparable += 1
                kw_correct = str(keyword_str == expert).lower()
                tf_correct = str(tfidf_str == expert).lower()
                oracle_correct = str(oracle_str == expert).lower()
                keyword_correct += int(keyword_str == expert)
                tfidf_route_correct += int(tfidf_str == expert)
                oracle_route_correct += int(oracle_str == expert)

            writer.writerow(
                {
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
                    "keyword_route": keyword_str,
                    "tfidf_route": tfidf_str,
                    "oracle_route": oracle_str,
                    "keyword_route_correct": kw_correct,
                    "tfidf_route_correct": tf_correct,
                    "oracle_route_correct": oracle_correct,
                }
            )

    summary = {
        "dataset_size": len(rows),
        "train_size": len(train),
        "heldout_size": len(heldout),
        "classification_metrics": metrics,
        "expert_routes_completed": comparable,
        "expert_routes_required": len(heldout),
        "routing_metrics_available": comparable == len(heldout),
        "keyword_route_accuracy": (keyword_correct / comparable) if comparable else None,
        "tfidf_route_accuracy": (tfidf_route_correct / comparable) if comparable else None,
        "oracle_route_accuracy": (oracle_route_correct / comparable) if comparable else None,
        "prediction_log": str(prediction_path),
    }
    (out_dir / "phase1_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary
