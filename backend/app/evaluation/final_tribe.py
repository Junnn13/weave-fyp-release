from __future__ import annotations

from collections import Counter
from pathlib import Path

import numpy as np
from sklearn.metrics import accuracy_score, confusion_matrix, f1_score

from app.evaluation.development_v2 import (
    DIMENSIONS,
    SEED,
    build_pipeline,
    input_text,
    model_factories,
    sha256,
)


FINAL_BENCHMARK_SHA256 = "b3fe038e0562687acf21bbe08e57b6ec9053b3daca876e3f8f562bd3b3829f8a"
FINAL_BENCHMARK_NAME = "Final Evaluation Benchmark v1"


def validate_final_benchmark(
    benchmark_path: str | Path,
    benchmark_rows: list[dict[str, str]],
    development_rows: list[dict[str, str]],
    realism_rows: list[dict[str, str]],
) -> dict:
    task_texts = [row.get("task_text", "").strip() for row in benchmark_rows]
    benchmark_ids = [row.get("benchmark_id", "").strip() for row in benchmark_rows]
    checksum = sha256(benchmark_path)
    report = {
        "benchmark": FINAL_BENCHMARK_NAME,
        "freeze_status": "frozen before model execution",
        "checksum": checksum,
        "expected_checksum": FINAL_BENCHMARK_SHA256,
        "total_rows": len(benchmark_rows),
        "unique_benchmark_ids": len(set(benchmark_ids)),
        "missing_task_text": sum(not text for text in task_texts),
        "missing_labels": {
            dimension: sum(not row.get(dimension, "").strip() for row in benchmark_rows)
            for dimension in DIMENSIONS
        },
        "exact_duplicate_task_texts": len(task_texts) - len(set(task_texts)),
        "exact_overlap_with_v2b_development": len(
            set(task_texts) & {row["task_text"].strip() for row in development_rows}
        ),
        "exact_overlap_with_realism_diagnostic": len(
            set(task_texts) & {row["task_text"].strip() for row in realism_rows}
        ),
        "source_counts": dict(
            sorted(Counter(row.get("source_family", "") for row in benchmark_rows).items())
        ),
        "labels_status": "AI-annotated; not independently human-verified",
        "tuning_prohibition": "Benchmark must not be used for tuning or training.",
    }
    failures = []
    if checksum != FINAL_BENCHMARK_SHA256:
        failures.append("checksum")
    if len(benchmark_rows) != 40:
        failures.append("row count")
    if not all(benchmark_ids) or len(set(benchmark_ids)) != 40:
        failures.append("benchmark IDs")
    if report["missing_task_text"] or any(report["missing_labels"].values()):
        failures.append("missing text or labels")
    if report["exact_duplicate_task_texts"]:
        failures.append("duplicate task text")
    if report["exact_overlap_with_v2b_development"]:
        failures.append("development overlap")
    if report["exact_overlap_with_realism_diagnostic"]:
        failures.append("realism overlap")
    if report["source_counts"] != {"OfficeBench": 20, "WindowsAgentArena": 20}:
        failures.append("source counts")
    if failures:
        raise ValueError(f"Invalid frozen final benchmark: {', '.join(failures)}")
    report["validation"] = "passed"
    return report


def score_predictions(
    benchmark_rows: list[dict[str, str]],
    predictions: dict[str, list[str]],
) -> tuple[dict, dict]:
    dimensions = {}
    matrices = {}
    for dimension in DIMENSIONS:
        expected = [row[dimension] for row in benchmark_rows]
        predicted = predictions[dimension]
        labels = sorted(set(expected) | set(predicted))
        dimensions[dimension] = {
            "accuracy": float(accuracy_score(expected, predicted)),
            "macro_f1": float(f1_score(expected, predicted, average="macro", zero_division=0)),
        }
        matrices[dimension] = {
            "labels": labels,
            "matrix": confusion_matrix(expected, predicted, labels=labels).tolist(),
        }
    exact_matches = sum(
        all(predictions[dimension][index] == row[dimension] for dimension in DIMENSIONS)
        for index, row in enumerate(benchmark_rows)
    )
    metrics = {
        "dimensions": dimensions,
        "mean_macro_f1_across_dimensions": float(
            np.mean([item["macro_f1"] for item in dimensions.values()])
        ),
        "exact_five_dimension_matches": exact_matches,
        "total_rows": len(benchmark_rows),
        "exact_five_dimension_match_percentage": 100.0
        * exact_matches
        / len(benchmark_rows),
    }
    return metrics, matrices


def prediction_rows(
    model_name: str,
    benchmark_rows: list[dict[str, str]],
    predictions: dict[str, list[str]],
) -> list[dict[str, str | bool]]:
    output = []
    for index, row in enumerate(benchmark_rows):
        item: dict[str, str | bool] = {
            "evaluation": "locked final TRIBE classification evaluation",
            "model": model_name,
            "benchmark_id": row["benchmark_id"],
            "source_family": row["source_family"],
            "task_text": row["task_text"],
        }
        exact = True
        for dimension in DIMENSIONS:
            expected = row[dimension]
            predicted = predictions[dimension][index]
            item[f"expected_{dimension}"] = expected
            item[f"predicted_{dimension}"] = predicted
            exact = exact and expected == predicted
        item["exact_five_dimension_match"] = exact
        output.append(item)
    return output


def evaluate_final_classical(
    development_rows: list[dict[str, str]],
    benchmark_rows: list[dict[str, str]],
    *,
    seed: int = SEED,
) -> tuple[dict, list[dict[str, str | bool]], dict]:
    training_texts = [input_text(row) for row in development_rows]
    benchmark_texts = [row["task_text"].strip() for row in benchmark_rows]
    results = {}
    rows = []
    matrices = {}
    for model_name, factory in model_factories(seed).items():
        predictions = {}
        for dimension in DIMENSIONS:
            pipeline = build_pipeline(factory())
            pipeline.fit(training_texts, [row[dimension] for row in development_rows])
            predictions[dimension] = pipeline.predict(benchmark_texts).tolist()
        metrics, model_matrices = score_predictions(benchmark_rows, predictions)
        results[model_name] = metrics
        matrices[model_name] = model_matrices
        rows.extend(prediction_rows(model_name, benchmark_rows, predictions))
    return (
        {
            "status": "locked final evaluation; no tuning permitted",
            "training_dataset": "Dataset v2b naturalized development",
            "training_rows": len(development_rows),
            "benchmark": FINAL_BENCHMARK_NAME,
            "benchmark_rows": len(benchmark_rows),
            "random_seed": seed,
            "models": results,
        },
        rows,
        matrices,
    )


def confusion_errors(matrices: dict) -> list[dict]:
    output = []
    for model_name, dimensions in matrices.items():
        for dimension, item in dimensions.items():
            labels = item["labels"]
            for actual_index, actual in enumerate(labels):
                for predicted_index, predicted in enumerate(labels):
                    count = item["matrix"][actual_index][predicted_index]
                    if actual != predicted and count:
                        output.append(
                            {
                                "model": model_name,
                                "dimension": dimension,
                                "actual_label": actual,
                                "predicted_label": predicted,
                                "count": count,
                            }
                        )
    return sorted(output, key=lambda item: (-item["count"], item["model"], item["dimension"]))

