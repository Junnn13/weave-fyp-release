"""Evaluation helpers for the bounded Router v0.5 development experiment."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

from app.evaluation.router_v03_fresh_evaluation import (
    _agent_metrics,
    _route_metrics,
    parse_route,
    route_string,
)
from app.routing.router_v04_experimental import CapabilityJudgeResult, capabilities_to_route
from app.routing.router_v05_experimental import DraftingJudgeRecord, build_v05_route


def load_development_inputs(
    corpus_path: Path, v04_results_path: Path
) -> tuple[list[dict[str, str]], list[CapabilityJudgeResult]]:
    with corpus_path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    payload = json.loads(v04_results_path.read_text(encoding="utf-8"))
    records = payload["results"]
    if len(rows) != 120 or len(records) != 120:
        raise ValueError("Exactly 120 development rows and v0.4 results are required")
    if len({row["dev_id"] for row in rows}) != 120:
        raise ValueError("Development IDs must be unique")
    if any(not record["success"] for record in records):
        raise ValueError("All original v0.4 development results must be successful")
    if [row["dev_id"] for row in rows] != [record["dev_id"] for record in records]:
        raise ValueError("Original v0.4 result order does not match the development corpus")
    return rows, [CapabilityJudgeResult.model_validate(record["result"]) for record in records]


def evaluate_v05(
    rows: Sequence[Mapping[str, str]],
    v04_results: Sequence[CapabilityJudgeResult],
    specialist_records: Sequence[DraftingJudgeRecord],
) -> dict[str, Any]:
    if not (len(rows) == len(v04_results) == len(specialist_records) == 120):
        raise ValueError("v0.5 evaluation requires 120 aligned rows")
    if any(not record.success for record in specialist_records):
        raise ValueError("Every Drafting-specialist row must be successful")

    references = [parse_route(row["route_reference"]) for row in rows]
    v04_routes = [
        capabilities_to_route(
            result.needs_document, result.needs_research, result.needs_drafting
        )
        for result in v04_results
    ]
    v05_routes = [
        build_v05_route(result, bool(record.v05_drafting_prediction))
        for result, record in zip(v04_results, specialist_records, strict=True)
    ]

    document_identical = all(
        ("document" in old) == ("document" in new)
        for old, new in zip(v04_routes, v05_routes, strict=True)
    )
    research_identical = all(
        ("research" in old) == ("research" in new)
        for old, new in zip(v04_routes, v05_routes, strict=True)
    )
    if not document_identical or not research_identical:
        raise RuntimeError("Router v0.5 violated Document/Research inheritance")

    transition_rows = []
    transition_counts = {
        "v04_wrong_to_v05_correct": 0,
        "v04_correct_to_v05_wrong": 0,
        "both_correct": 0,
        "both_wrong": 0,
    }
    for row, old, new, record in zip(
        rows, v04_routes, v05_routes, specialist_records, strict=True
    ):
        reference = parse_route(row["route_reference"])
        old_correct, new_correct = old == reference, new == reference
        if old_correct and new_correct:
            transition = "both_correct"
        elif old_correct:
            transition = "v04_correct_to_v05_wrong"
        elif new_correct:
            transition = "v04_wrong_to_v05_correct"
        else:
            transition = "both_wrong"
        transition_counts[transition] += 1
        transition_rows.append(
            {
                "dev_id": row["dev_id"],
                "reference_route": route_string(reference),
                "v04_route": route_string(old),
                "v05_route": route_string(new),
                "reference_drafting": "drafting" in reference,
                "v04_drafting": "drafting" in old,
                "v05_drafting": "drafting" in new,
                "specialist_reason": record.reason,
                "transition_category": transition,
            }
        )

    metrics = _route_metrics(references, v05_routes)
    capabilities = _agent_metrics(references, v05_routes)
    acceptance = {
        "exact_accuracy_at_least_0_800": metrics["ordered_exact_accuracy"] >= 0.800,
        "micro_f1_at_least_0_907": metrics["micro_f1"] >= 0.907,
        "drafting_f1_at_least_0_900": capabilities["drafting"]["f1"] >= 0.900,
        "drafting_precision_at_least_0_950": capabilities["drafting"]["precision"] >= 0.950,
        "document_predictions_identical": document_identical,
        "research_predictions_identical": research_identical,
        "final_v04_benchmark_unused": True,
    }
    return {
        "v04_route_metrics": _route_metrics(references, v04_routes),
        "v04_capability_metrics": _agent_metrics(references, v04_routes),
        "route_metrics": metrics,
        "capability_metrics": capabilities,
        "drafting_false_positives": capabilities["drafting"]["false_positive"],
        "drafting_false_negatives": capabilities["drafting"]["false_negative"],
        "document_predictions_identical": document_identical,
        "research_predictions_identical": research_identical,
        "transitions": transition_counts,
        "transition_rows": transition_rows,
        "acceptance_criteria": acceptance,
        "overall_status": "PASS" if all(acceptance.values()) else "FAIL",
    }
