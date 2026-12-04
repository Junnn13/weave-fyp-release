from __future__ import annotations

from collections import Counter

import numpy as np
from sklearn.metrics import accuracy_score, f1_score

from app.evaluation.development_v2 import (
    DIMENSIONS,
    SEED,
    build_pipeline,
    input_text,
    model_factories,
)


EXPECTED_ORIGINAL_ROWS = 154
EXPECTED_BENCHMARK_ROWS = 40


def validate_counterfactual_inputs(
    original_rows: list[dict[str, str]],
    augmented_rows: list[dict[str, str]],
    benchmark_rows: list[dict[str, str]],
) -> dict:
    original_ids = [row.get("ID", "").strip() for row in original_rows]
    augmented_original = {
        row["record_id"].removeprefix("V1-"): row
        for row in augmented_rows
        if row.get("role") == "DEVELOPMENT"
    }
    mismatches = []
    for row in original_rows:
        augmented = augmented_original.get(row["ID"])
        if augmented is None:
            mismatches.append(row["ID"])
            continue
        compared_fields = ["task_text", "task_summary", *DIMENSIONS]
        if any(row[field] != augmented[field] for field in compared_fields):
            mismatches.append(row["ID"])

    benchmark_texts = [row.get("task_text", "").strip() for row in benchmark_rows]
    augmented_texts = {row.get("task_text", "").strip() for row in augmented_rows}
    missing_labels = {
        dimension: sum(not row.get(dimension, "").strip() for row in benchmark_rows)
        for dimension in DIMENSIONS
    }
    report = {
        "original_training_rows": len(original_rows),
        "unique_original_training_ids": len(set(original_ids)),
        "original_rows_matching_augmented_development": EXPECTED_ORIGINAL_ROWS - len(mismatches),
        "original_row_mismatch_ids": mismatches,
        "benchmark_rows": len(benchmark_rows),
        "benchmark_missing_task_text": sum(not text for text in benchmark_texts),
        "benchmark_missing_labels": missing_labels,
        "benchmark_exact_duplicate_task_texts": len(benchmark_texts) - len(set(benchmark_texts)),
        "benchmark_exact_overlap_with_augmented_development": len(
            set(benchmark_texts) & augmented_texts
        ),
        "benchmark_source_family_counts": dict(
            sorted(Counter(row.get("source_family", "") for row in benchmark_rows).items())
        ),
    }
    failures = []
    if len(original_rows) != EXPECTED_ORIGINAL_ROWS:
        failures.append("original training row count")
    if not all(original_ids) or len(set(original_ids)) != EXPECTED_ORIGINAL_ROWS:
        failures.append("original training IDs")
    if mismatches:
        failures.append("original-to-augmented row identity")
    if len(benchmark_rows) != EXPECTED_BENCHMARK_ROWS:
        failures.append("benchmark row count")
    if report["benchmark_missing_task_text"] or any(missing_labels.values()):
        failures.append("benchmark completeness")
    if report["benchmark_exact_duplicate_task_texts"]:
        failures.append("benchmark duplicates")
    if report["benchmark_exact_overlap_with_augmented_development"]:
        failures.append("benchmark development overlap")
    if failures:
        raise ValueError(f"Invalid counterfactual inputs: {', '.join(failures)}")
    report["validation"] = "passed"
    return report


def evaluate_original_training_counterfactual(
    original_rows: list[dict[str, str]],
    augmented_rows: list[dict[str, str]],
    benchmark_rows: list[dict[str, str]],
    *,
    seed: int = SEED,
) -> tuple[dict, list[dict[str, str | bool]]]:
    validation = validate_counterfactual_inputs(original_rows, augmented_rows, benchmark_rows)
    training_texts = [input_text(row) for row in original_rows]
    benchmark_texts = [row["task_text"].strip() for row in benchmark_rows]
    results: dict[str, dict] = {}
    prediction_rows: list[dict[str, str | bool]] = []

    for model_name, factory in model_factories(seed).items():
        predictions_by_dimension: dict[str, list[str]] = {}
        dimension_metrics: dict[str, dict[str, float]] = {}
        for dimension in DIMENSIONS:
            pipeline = build_pipeline(factory())
            pipeline.fit(training_texts, [row[dimension] for row in original_rows])
            predictions = pipeline.predict(benchmark_texts).tolist()
            expected = [row[dimension] for row in benchmark_rows]
            predictions_by_dimension[dimension] = predictions
            dimension_metrics[dimension] = {
                "accuracy": float(accuracy_score(expected, predictions)),
                "macro_f1": float(
                    f1_score(expected, predictions, average="macro", zero_division=0)
                ),
            }

        exact_matches = 0
        for index, row in enumerate(benchmark_rows):
            output: dict[str, str | bool] = {
                "evaluation_label": "154-row augmentation counterfactual diagnostic",
                "model": model_name,
                "benchmark_id": row["benchmark_id"],
                "task_text": row["task_text"],
            }
            exact = True
            for dimension in DIMENSIONS:
                expected = row[dimension]
                predicted = predictions_by_dimension[dimension][index]
                output[f"expected_{dimension}"] = expected
                output[f"predicted_{dimension}"] = predicted
                exact = exact and expected == predicted
            output["exact_five_dimension_match"] = exact
            exact_matches += int(exact)
            prediction_rows.append(output)

        results[model_name] = {
            "dimensions": dimension_metrics,
            "mean_macro_f1_across_dimensions": float(
                np.mean([item["macro_f1"] for item in dimension_metrics.values()])
            ),
            "exact_five_dimension_matches": exact_matches,
            "total_rows": len(benchmark_rows),
            "exact_five_dimension_match_percentage": 100.0
            * exact_matches
            / len(benchmark_rows),
        }

    return (
        {
            "status": "descriptive augmentation counterfactual diagnostic only",
            "training_condition": "154 original Dataset v1 development rows only",
            "benchmark": "Exploratory Realism Benchmark v0.1 (unchanged)",
            "tuning_policy": "No benchmark-driven tuning, retraining, or model selection.",
            "random_seed": seed,
            "validation": validation,
            "models": results,
        },
        prediction_rows,
    )


def add_augmented_comparison(counterfactual: dict, augmented_result: dict) -> None:
    comparison: dict[str, dict] = {}
    for model_name, original in counterfactual["models"].items():
        augmented = augmented_result["models"][model_name]
        dimension_changes = {}
        for dimension in DIMENSIONS:
            original_dimension = original["dimensions"][dimension]
            augmented_dimension = augmented["dimensions"][dimension]
            dimension_changes[dimension] = {
                "original_154_accuracy": original_dimension["accuracy"],
                "augmented_264_accuracy": augmented_dimension["accuracy"],
                "accuracy_change": augmented_dimension["accuracy"]
                - original_dimension["accuracy"],
                "original_154_macro_f1": original_dimension["macro_f1"],
                "augmented_264_macro_f1": augmented_dimension["macro_f1"],
                "macro_f1_change": augmented_dimension["macro_f1"]
                - original_dimension["macro_f1"],
            }
        comparison[model_name] = {
            "original_154_mean_macro_f1": original["mean_macro_f1_across_dimensions"],
            "augmented_264_mean_macro_f1": augmented["mean_macro_f1_across_dimensions"],
            "mean_macro_f1_change": augmented["mean_macro_f1_across_dimensions"]
            - original["mean_macro_f1_across_dimensions"],
            "original_154_exact_matches": original["exact_five_dimension_matches"],
            "augmented_264_exact_matches": augmented["exact_five_dimension_matches"],
            "exact_match_count_change": augmented["exact_five_dimension_matches"]
            - original["exact_five_dimension_matches"],
            "original_154_exact_match_percentage": original[
                "exact_five_dimension_match_percentage"
            ],
            "augmented_264_exact_match_percentage": augmented[
                "exact_five_dimension_match_percentage"
            ],
            "exact_match_percentage_point_change": augmented[
                "exact_five_dimension_match_percentage"
            ]
            - original["exact_five_dimension_match_percentage"],
            "dimension_changes": dimension_changes,
        }
    counterfactual["comparison_154_vs_264"] = comparison
    counterfactual["comparison_note"] = (
        "Changes are augmented-264 minus original-154 on the same unchanged benchmark; "
        "descriptive only, with no significance claim."
    )

