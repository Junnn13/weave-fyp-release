from __future__ import annotations

from collections import Counter

import numpy as np
from sklearn.metrics import accuracy_score, confusion_matrix, f1_score

from app.evaluation.development_v2 import (
    DIMENSIONS,
    SEED,
    build_pipeline,
    input_text,
    model_factories,
    validate_augmented_development,
)


BENCHMARK_NAME = "Exploratory Realism Benchmark v0.1"
EXPECTED_ROWS = 40


def validate_realism_benchmark(
    benchmark_rows: list[dict[str, str]], development_rows: list[dict[str, str]]
) -> dict:
    validate_augmented_development(development_rows)
    missing_labels = {
        dimension: sum(not row.get(dimension, "").strip() for row in benchmark_rows)
        for dimension in DIMENSIONS
    }
    task_texts = [row.get("task_text", "") for row in benchmark_rows]
    normalized_texts = [text.strip() for text in task_texts]
    development_texts = {row.get("task_text", "").strip() for row in development_rows}
    benchmark_ids = [row.get("benchmark_id", "").strip() for row in benchmark_rows]
    report = {
        "benchmark_name": BENCHMARK_NAME,
        "status": "exploratory diagnostic only",
        "labels_status": "provisional / AI-assisted; not independently human-verified",
        "total_rows": len(benchmark_rows),
        "missing_task_text": sum(not text for text in normalized_texts),
        "missing_labels": missing_labels,
        "exact_duplicate_task_texts": len(normalized_texts) - len(set(normalized_texts)),
        "exact_task_text_overlap_with_development": len(set(normalized_texts) & development_texts),
        "source_family_counts": dict(
            sorted(Counter(row.get("source_family", "") for row in benchmark_rows).items())
        ),
        "unique_benchmark_ids": len(set(benchmark_ids)),
    }
    failures = []
    if report["total_rows"] != EXPECTED_ROWS:
        failures.append(f"expected {EXPECTED_ROWS} rows")
    if report["missing_task_text"]:
        failures.append("missing task text")
    if any(missing_labels.values()):
        failures.append("missing TRIBE labels")
    if report["exact_duplicate_task_texts"]:
        failures.append("duplicate task text")
    if report["exact_task_text_overlap_with_development"]:
        failures.append("task-text overlap with development")
    if not all(benchmark_ids) or report["unique_benchmark_ids"] != EXPECTED_ROWS:
        failures.append("missing or duplicate benchmark IDs")
    if failures:
        raise ValueError(f"Invalid realism benchmark: {', '.join(failures)}")
    report["validation"] = "passed"
    return report


def evaluate_realism_benchmark(
    development_rows: list[dict[str, str]],
    benchmark_rows: list[dict[str, str]],
    *,
    seed: int = SEED,
) -> tuple[dict, list[dict[str, str | bool]], dict]:
    validation = validate_realism_benchmark(benchmark_rows, development_rows)
    development_texts = [input_text(row) for row in development_rows]
    benchmark_texts = [row["task_text"].strip() for row in benchmark_rows]
    model_results: dict[str, dict] = {}
    prediction_rows: list[dict[str, str | bool]] = []
    matrices: dict[str, dict] = {}

    for model_name, factory in model_factories(seed).items():
        predictions_by_dimension: dict[str, list[str]] = {}
        dimension_metrics: dict[str, dict[str, float]] = {}
        for dimension in DIMENSIONS:
            pipeline = build_pipeline(factory())
            pipeline.fit(development_texts, [row[dimension] for row in development_rows])
            predicted = pipeline.predict(benchmark_texts).tolist()
            expected = [row[dimension] for row in benchmark_rows]
            predictions_by_dimension[dimension] = predicted
            dimension_metrics[dimension] = {
                "accuracy": float(accuracy_score(expected, predicted)),
                "macro_f1": float(f1_score(expected, predicted, average="macro", zero_division=0)),
            }
            if model_name in {"logistic_regression", "linear_svm"}:
                labels = sorted(set(expected) | set(predicted))
                matrix = confusion_matrix(expected, predicted, labels=labels)
                matrices.setdefault(model_name, {})[dimension] = {
                    "labels": labels,
                    "matrix": matrix.tolist(),
                }

        exact_matches = 0
        for index, row in enumerate(benchmark_rows):
            output: dict[str, str | bool] = {
                "evaluation_label": "exploratory realism benchmark v0.1 diagnostic",
                "model": model_name,
                "benchmark_id": row["benchmark_id"],
                "source_family": row["source_family"],
                "task_text": row["task_text"],
            }
            is_exact = True
            for dimension in DIMENSIONS:
                expected = row[dimension]
                predicted = predictions_by_dimension[dimension][index]
                output[f"expected_{dimension}"] = expected
                output[f"predicted_{dimension}"] = predicted
                is_exact = is_exact and expected == predicted
            output["exact_five_dimension_match"] = is_exact
            exact_matches += int(is_exact)
            prediction_rows.append(output)

        macro_f1s = [metrics["macro_f1"] for metrics in dimension_metrics.values()]
        model_results[model_name] = {
            "dimensions": dimension_metrics,
            "exact_five_dimension_matches": exact_matches,
            "total_rows": len(benchmark_rows),
            "exact_five_dimension_match_percentage": 100.0 * exact_matches / len(benchmark_rows),
            "mean_macro_f1_across_dimensions": float(np.mean(macro_f1s)),
        }

    report = {
        "benchmark_name": BENCHMARK_NAME,
        "status": "exploratory diagnostic only; not final generalization performance",
        "labels_status": "provisional / AI-assisted; not independently human-verified",
        "tuning_policy": "No tuning or model selection may use these results.",
        "training_rows": len(development_rows),
        "benchmark_rows": len(benchmark_rows),
        "random_seed": seed,
        "preprocessing_and_models": "Reused directly from approved Phase 2 DA implementation.",
        "validation": validation,
        "models": model_results,
    }
    return report, prediction_rows, matrices


def add_comparisons(
    report: dict, development_cv: dict, legacy_diagnostic: dict
) -> None:
    comparison: dict[str, dict] = {}
    for model_name, result in report["models"].items():
        development_macro_f1 = development_cv["models"][model_name][
            "mean_macro_f1_across_dimensions"
        ]
        legacy = legacy_diagnostic["models"][model_name]
        realism_macro_f1 = result["mean_macro_f1_across_dimensions"]
        comparison[model_name] = {
            "development_cv_mean_macro_f1": development_macro_f1,
            "legacy_historical_diagnostic_exact_matches": legacy[
                "exact_five_dimension_matches"
            ],
            "legacy_historical_diagnostic_total": legacy["total_rows"],
            "legacy_historical_diagnostic_exact_match_percentage": 100.0
            * legacy["exact_five_dimension_match_accuracy"],
            "realism_benchmark_mean_macro_f1": realism_macro_f1,
            "realism_benchmark_exact_matches": result["exact_five_dimension_matches"],
            "realism_benchmark_total": result["total_rows"],
            "realism_benchmark_exact_match_percentage": result[
                "exact_five_dimension_match_percentage"
            ],
            "descriptive_generalization_gap": development_macro_f1 - realism_macro_f1,
        }
    report["comparison"] = comparison
    report["generalization_gap_note"] = (
        "Development CV mean macro-F1 minus realism-benchmark mean macro-F1; "
        "descriptive diagnostic only, not a formal statistical generalization bound."
    )

