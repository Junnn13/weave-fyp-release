"""Evaluation helpers for the frozen Router v0.3 fresh benchmark.

The routing modules are imported lazily by :func:`evaluate_saved_predictions`.
This keeps benchmark validation and saved-classification handling independent
from router execution, which is important for the freeze/evaluate boundary.
"""

from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter
from dataclasses import asdict
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from app.schemas.classification import ClassificationResult


FROZEN_BENCHMARK_SHA256 = (
    "decc3bbdceee6f0ceca043e8388b58252ecb3536320ed2f150caa4c8d446fed5"
)
EXPECTED_ROUTES = (
    "empty",
    "Research",
    "Document",
    "Drafting",
    "Research -> Drafting",
    "Document -> Drafting",
    "Document -> Research",
    "Document -> Research -> Drafting",
)
CANONICAL_AGENTS = ("document", "research", "drafting")


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _normalise_route_part(value: str) -> str:
    return value.strip().lower()


def parse_route(value: str | Sequence[str] | None) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        text = value.strip()
        if not text or text.lower() == "empty":
            return []
        return [_normalise_route_part(part) for part in text.split("->")]
    return [_normalise_route_part(str(part)) for part in value]


def route_string(route: Sequence[str]) -> str:
    return " -> ".join(route) if route else "empty"


def load_frozen_benchmark(path: Path) -> list[dict[str, str]]:
    actual_checksum = file_sha256(path)
    if actual_checksum != FROZEN_BENCHMARK_SHA256:
        raise ValueError(
            "Frozen benchmark checksum mismatch: "
            f"expected {FROZEN_BENCHMARK_SHA256}, got {actual_checksum}"
        )

    with path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))

    if len(rows) != 40:
        raise ValueError(f"Expected 40 frozen rows, found {len(rows)}")

    benchmark_ids = [row["benchmark_candidate_id"] for row in rows]
    candidate_ids = [row["candidate_id"] for row in rows]
    if len(set(benchmark_ids)) != 40 or len(set(candidate_ids)) != 40:
        raise ValueError("Frozen benchmark IDs must be unique")
    if any(row.get("review_status") != "frozen rubric reference" for row in rows):
        raise ValueError("Unexpected review_status in frozen benchmark")

    route_counts = Counter(row["route_reference"] for row in rows)
    expected_counts = Counter({route: 5 for route in EXPECTED_ROUTES})
    if route_counts != expected_counts:
        raise ValueError(
            f"Unexpected frozen route distribution: {dict(route_counts)}"
        )
    return rows


def classification_from_record(record: Mapping[str, Any]) -> ClassificationResult:
    prediction = record.get("prediction")
    if not isinstance(prediction, Mapping):
        raise ValueError("Saved record has no classification prediction")
    return ClassificationResult.model_validate(dict(prediction))


def _route_metrics(
    references: Iterable[Sequence[str]], predictions: Iterable[Sequence[str]]
) -> dict[str, float | int]:
    refs = [list(route) for route in references]
    preds = [list(route) for route in predictions]
    if len(refs) != len(preds):
        raise ValueError("Reference and prediction lengths differ")

    ordered_exact = sum(ref == pred for ref, pred in zip(refs, preds))
    set_exact = sum(set(ref) == set(pred) for ref, pred in zip(refs, preds))
    jaccards: list[float] = []
    true_positive = false_positive = false_negative = 0

    for reference, prediction in zip(refs, preds):
        ref_set = set(reference)
        pred_set = set(prediction)
        union = ref_set | pred_set
        jaccards.append(1.0 if not union else len(ref_set & pred_set) / len(union))
        true_positive += len(ref_set & pred_set)
        false_positive += len(pred_set - ref_set)
        false_negative += len(ref_set - pred_set)

    precision = (
        true_positive / (true_positive + false_positive)
        if true_positive + false_positive
        else 1.0
    )
    recall = (
        true_positive / (true_positive + false_negative)
        if true_positive + false_negative
        else 1.0
    )
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    total = len(refs)
    return {
        "rows": total,
        "ordered_exact_count": ordered_exact,
        "ordered_exact_accuracy": ordered_exact / total if total else 0.0,
        "set_exact_count": set_exact,
        "set_exact_accuracy": set_exact / total if total else 0.0,
        "mean_jaccard": sum(jaccards) / total if total else 0.0,
        "true_positive": true_positive,
        "false_positive": false_positive,
        "false_negative": false_negative,
        "micro_precision": precision,
        "micro_recall": recall,
        "micro_f1": f1,
    }


def _agent_metrics(
    references: Sequence[Sequence[str]], predictions: Sequence[Sequence[str]]
) -> dict[str, dict[str, float | int]]:
    metrics: dict[str, dict[str, float | int]] = {}
    for agent in CANONICAL_AGENTS:
        true_positive = false_positive = false_negative = 0
        for reference, prediction in zip(references, predictions):
            expected = agent in reference
            generated = agent in prediction
            true_positive += int(expected and generated)
            false_positive += int(not expected and generated)
            false_negative += int(expected and not generated)
        precision = (
            true_positive / (true_positive + false_positive)
            if true_positive + false_positive
            else 1.0
        )
        recall = (
            true_positive / (true_positive + false_negative)
            if true_positive + false_negative
            else 1.0
        )
        f1 = (
            2 * precision * recall / (precision + recall)
            if precision + recall
            else 0.0
        )
        metrics[agent] = {
            "true_positive": true_positive,
            "false_positive": false_positive,
            "false_negative": false_negative,
            "precision": precision,
            "recall": recall,
            "f1": f1,
        }
    return metrics


def _per_route_metrics(
    reference_labels: Sequence[str],
    references: Sequence[Sequence[str]],
    predictions: Sequence[Sequence[str]],
) -> dict[str, dict[str, float | int]]:
    output: dict[str, dict[str, float | int]] = {}
    for label in EXPECTED_ROUTES:
        positions = [index for index, value in enumerate(reference_labels) if value == label]
        correct = sum(references[index] == predictions[index] for index in positions)
        output[label] = {
            "correct": correct,
            "total": len(positions),
            "accuracy": correct / len(positions) if positions else 0.0,
        }
    return output


def _mismatch_category(
    reference: Sequence[str], prediction: Sequence[str]
) -> str:
    ref_set = set(reference)
    pred_set = set(prediction)
    if ref_set == pred_set and list(reference) != list(prediction):
        return "order mismatch"

    missing = ref_set - pred_set
    extra = pred_set - ref_set
    if missing and not extra:
        if "research" in missing:
            return "missed external research"
        if "document" in missing:
            return "missed internal information"
        if "drafting" in missing:
            return "missed written output"
    if extra and not missing:
        if "research" in extra:
            return "extra Research"
        if "document" in extra:
            return "extra Document"
        if "drafting" in extra:
            return "extra Drafting"
    if not prediction and reference:
        return "unsupported-action interpretation"
    if missing or extra:
        return "reference-scope disagreement"
    return "other"


def _classification_values(labels: ClassificationResult) -> dict[str, str]:
    return {
        "trigger": labels.trigger.value,
        "recurrence": labels.recurrence.value,
        "information_dependency": labels.information_dependency.value,
        "beneficiary": labels.beneficiary.value,
        "execution_complexity": labels.execution_complexity.value,
    }


def evaluate_saved_predictions(
    benchmark_rows: Sequence[Mapping[str, str]],
    prediction_records: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Evaluate both immutable routers with one shared set of saved labels."""

    if len(prediction_records) != len(benchmark_rows):
        raise ValueError("Saved prediction count does not match benchmark")
    prediction_by_id = {
        str(record["benchmark_id"]): record for record in prediction_records
    }
    expected_ids = {str(row["benchmark_candidate_id"]) for row in benchmark_rows}
    if set(prediction_by_id) != expected_ids:
        raise ValueError("Saved prediction IDs do not match frozen benchmark IDs")
    if any(record.get("status") != "success" for record in prediction_records):
        raise ValueError("All saved predictions must be successful before routing")

    # Deliberately lazy: these imports are the evaluation boundary. The calling
    # script reaches this function only after all classifier outputs are saved.
    from app.routing.router import route_task
    from app.routing.router_v03 import detect_capability_signals_v03, route_v03

    references: list[list[str]] = []
    v021_predictions: list[list[str]] = []
    v03_predictions: list[list[str]] = []
    reference_labels: list[str] = []
    rows_output: list[dict[str, Any]] = []

    for row in benchmark_rows:
        benchmark_id = str(row["benchmark_candidate_id"])
        saved = prediction_by_id[benchmark_id]
        labels = classification_from_record(saved)
        reference = parse_route(row["route_reference"])
        v021_decision = route_task(str(row["task_text"]), labels)
        v03_decision = route_v03(str(row["task_text"]), labels)
        v03_signals = detect_capability_signals_v03(str(row["task_text"]), labels)
        v021_route = [agent.value for agent in v021_decision.agents]
        v03_route = [agent.value for agent in v03_decision.agents]

        references.append(reference)
        v021_predictions.append(v021_route)
        v03_predictions.append(v03_route)
        reference_labels.append(str(row["route_reference"]))
        rows_output.append(
            {
                "benchmark_id": benchmark_id,
                "candidate_id": row["candidate_id"],
                "task_text": row["task_text"],
                "route_reference": row["route_reference"],
                "deepseek_classification": _classification_values(labels),
                "router_v021_route": route_string(v021_route),
                "router_v021_reasoning": v021_decision.reasoning,
                "router_v03_route": route_string(v03_route),
                "router_v03_reasoning": v03_decision.reasoning,
                "router_v03_evidence": asdict(v03_signals),
                "router_v021_exact": reference == v021_route,
                "router_v03_exact": reference == v03_route,
            }
        )

    v021_metrics = _route_metrics(references, v021_predictions)
    v03_metrics = _route_metrics(references, v03_predictions)
    v021_agents = _agent_metrics(references, v021_predictions)
    v03_agents = _agent_metrics(references, v03_predictions)
    v021_per_route = _per_route_metrics(
        reference_labels, references, v021_predictions
    )
    v03_per_route = _per_route_metrics(reference_labels, references, v03_predictions)

    corrected = []
    broken = []
    both_correct = []
    both_wrong = []
    mismatches = []
    for output, reference, v021_route, v03_route in zip(
        rows_output, references, v021_predictions, v03_predictions
    ):
        v021_exact = reference == v021_route
        v03_exact = reference == v03_route
        benchmark_id = output["benchmark_id"]
        if not v021_exact and v03_exact:
            corrected.append(benchmark_id)
        elif v021_exact and not v03_exact:
            broken.append(benchmark_id)
        elif v021_exact and v03_exact:
            both_correct.append(benchmark_id)
        else:
            both_wrong.append(benchmark_id)

        if not v03_exact:
            ref_set = set(reference)
            pred_set = set(v03_route)
            mismatches.append(
                {
                    "benchmark_id": benchmark_id,
                    "candidate_id": output["candidate_id"],
                    "task_text": output["task_text"],
                    "reference_route": output["route_reference"],
                    "generated_route": output["router_v03_route"],
                    "deepseek_classification": output["deepseek_classification"],
                    "missing_agents": sorted(ref_set - pred_set),
                    "extra_agents": sorted(pred_set - ref_set),
                    "order_mismatch": ref_set == pred_set and reference != v03_route,
                    "router_reasoning": output["router_v03_reasoning"],
                    "router_evidence": output["router_v03_evidence"],
                    "category": _mismatch_category(reference, v03_route),
                }
            )

    direct_difference = {
        "ordered_exact_count": (
            int(v03_metrics["ordered_exact_count"])
            - int(v021_metrics["ordered_exact_count"])
        ),
        "ordered_exact_accuracy": (
            float(v03_metrics["ordered_exact_accuracy"])
            - float(v021_metrics["ordered_exact_accuracy"])
        ),
        "mean_jaccard": (
            float(v03_metrics["mean_jaccard"])
            - float(v021_metrics["mean_jaccard"])
        ),
        "micro_precision": (
            float(v03_metrics["micro_precision"])
            - float(v021_metrics["micro_precision"])
        ),
        "micro_recall": (
            float(v03_metrics["micro_recall"])
            - float(v021_metrics["micro_recall"])
        ),
        "micro_f1": (
            float(v03_metrics["micro_f1"]) - float(v021_metrics["micro_f1"])
        ),
    }

    return {
        "rows": rows_output,
        "router_v021": {
            "metrics": v021_metrics,
            "per_agent": v021_agents,
            "per_route": v021_per_route,
        },
        "router_v03": {
            "metrics": v03_metrics,
            "per_agent": v03_agents,
            "per_route": v03_per_route,
        },
        "direct_difference_v03_minus_v021": direct_difference,
        "comparison_groups": {
            "corrected_by_v03": corrected,
            "broken_by_v03": broken,
            "both_correct": both_correct,
            "both_wrong": both_wrong,
        },
        "router_v03_mismatches": mismatches,
        "router_v03_mismatch_category_counts": dict(
            sorted(Counter(row["category"] for row in mismatches).items())
        ),
    }


def dump_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
