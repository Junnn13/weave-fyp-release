"""Evaluation for the one controlled v0.4.1 communication refinement."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

from app.evaluation.router_v03_fresh_evaluation import _agent_metrics, parse_route, route_string
from app.evaluation.router_v04_development import summarize_condition
from app.routing.router_v04_experimental import capabilities_to_route


TARGETED_COMMUNICATION_IDS = (
    "V04D-002",
    "V04D-003",
    "V04D-008",
    "V04D-013",
    "V04D-017",
    "V04D-032",
)


def load_development_corpus(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    if len(rows) != 120 or len({row["dev_id"] for row in rows}) != 120:
        raise ValueError("The frozen development corpus must contain 120 unique dev_ids")
    return rows


def load_v04_cached_predictions(path: Path) -> tuple[list[dict[str, Any]], list[list[str]]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    records = payload["results"]
    if len(records) != 120 or any(not record["success"] for record in records):
        raise ValueError("The existing v0.4 cache must contain 120 successful rows")
    predictions = [
        capabilities_to_route(
            record["result"]["needs_document"],
            record["result"]["needs_research"],
            record["result"]["needs_drafting"],
        )
        for record in records
    ]
    return records, predictions


def capability_predictions(results: Sequence[Mapping[str, Any]]) -> list[list[str]]:
    return [
        capabilities_to_route(
            bool(result["needs_document"]),
            bool(result["needs_research"]),
            bool(result["needs_drafting"]),
        )
        for result in results
    ]


def evaluate_condition(
    rows: Sequence[Mapping[str, Any]], predictions: Sequence[Sequence[str]]
) -> dict[str, Any]:
    metrics = summarize_condition(rows, predictions)
    references = [parse_route(str(row["route_reference"])) for row in rows]
    for family, source_metrics in metrics["source_metrics"].items():
        positions = [i for i, row in enumerate(rows) if row["source_family"] == family]
        agents = _agent_metrics(
            [references[i] for i in positions],
            [list(predictions[i]) for i in positions],
        )
        source_metrics["drafting_recall"] = agents["drafting"]["recall"]
    return metrics


def metric_differences(v04: Mapping[str, Any], v041: Mapping[str, Any]) -> dict[str, Any]:
    route_keys = (
        "ordered_exact_accuracy",
        "set_exact_accuracy",
        "mean_jaccard",
        "micro_precision",
        "micro_recall",
        "micro_f1",
    )
    capability_keys = ("precision", "recall", "f1")
    return {
        "route": {
            key: v041["route_metrics"][key] - v04["route_metrics"][key]
            for key in route_keys
        },
        "capabilities": {
            capability: {
                key: v041["capability_metrics"][capability][key]
                - v04["capability_metrics"][capability][key]
                for key in capability_keys
            }
            for capability in ("document", "research", "drafting")
        },
    }


def transition_analysis(
    rows: Sequence[Mapping[str, Any]],
    v04_predictions: Sequence[Sequence[str]],
    v041_predictions: Sequence[Sequence[str]],
) -> dict[str, Any]:
    counts = {"wrong_to_correct": 0, "correct_to_wrong": 0, "both_correct": 0, "both_wrong": 0}
    regressions = []
    for row, old, new in zip(rows, v04_predictions, v041_predictions, strict=True):
        reference = parse_route(str(row["route_reference"]))
        old_correct, new_correct = list(old) == reference, list(new) == reference
        if not old_correct and new_correct:
            counts["wrong_to_correct"] += 1
        elif old_correct and not new_correct:
            counts["correct_to_wrong"] += 1
            changed = [
                capability
                for capability in ("document", "research", "drafting")
                if (capability in old) != (capability in new)
            ]
            regressions.append(
                {
                    "dev_id": row["dev_id"],
                    "source_family": row["source_family"],
                    "task_text": row["task_text"],
                    "route_reference": route_string(reference),
                    "v04_route": route_string(old),
                    "v041_route": route_string(new),
                    "changed_capabilities": changed,
                    "communication_refinement_connected": (
                        "drafting" in changed
                        and "drafting" not in old
                        and "drafting" in new
                    ),
                }
            )
        elif old_correct and new_correct:
            counts["both_correct"] += 1
        else:
            counts["both_wrong"] += 1
    return {"counts": counts, "regressions": regressions}


def targeted_analysis(
    rows: Sequence[Mapping[str, Any]],
    v04_predictions: Sequence[Sequence[str]],
    v041_predictions: Sequence[Sequence[str]],
) -> dict[str, Any]:
    by_id = {row["dev_id"]: index for index, row in enumerate(rows)}
    output, corrected = [], 0
    for dev_id in TARGETED_COMMUNICATION_IDS:
        index = by_id[dev_id]
        reference = parse_route(str(rows[index]["route_reference"]))
        fixed = "drafting" in v041_predictions[index]
        corrected += int(fixed)
        output.append(
            {
                "dev_id": dev_id,
                "route_reference": route_string(reference),
                "v04_route": route_string(v04_predictions[index]),
                "v041_route": route_string(v041_predictions[index]),
                "drafting_corrected": fixed,
            }
        )
    return {"corrected": corrected, "total": 6, "rows": output}


def drafting_false_positives(
    rows: Sequence[Mapping[str, Any]], predictions: Sequence[Sequence[str]]
) -> set[str]:
    return {
        str(row["dev_id"])
        for row, prediction in zip(rows, predictions, strict=True)
        if "drafting" not in parse_route(str(row["route_reference"]))
        and "drafting" in prediction
    }


def acceptance_rule(
    v04: Mapping[str, Any],
    v041: Mapping[str, Any],
    targeted_corrections: int,
    regressions: int,
) -> dict[str, Any]:
    checks = {
        "exact_accuracy_not_decreased": (
            v041["route_metrics"]["ordered_exact_accuracy"]
            >= v04["route_metrics"]["ordered_exact_accuracy"]
        ),
        "drafting_f1_not_decreased": (
            v041["capability_metrics"]["drafting"]["f1"]
            >= v04["capability_metrics"]["drafting"]["f1"]
        ),
        "drafting_precision_at_least_0_95": (
            v041["capability_metrics"]["drafting"]["precision"] >= 0.95
        ),
        "at_least_3_targeted_corrections": targeted_corrections >= 3,
        "regressions_fewer_than_targeted_corrections": regressions < targeted_corrections,
        "research_f1_drop_at_most_0_02": (
            v041["capability_metrics"]["research"]["f1"]
            >= v04["capability_metrics"]["research"]["f1"] - 0.02
        ),
        "document_f1_drop_at_most_0_02": (
            v041["capability_metrics"]["document"]["f1"]
            >= v04["capability_metrics"]["document"]["f1"] - 0.02
        ),
    }
    return {"checks": checks, "status": "PASS" if all(checks.values()) else "FAIL"}
