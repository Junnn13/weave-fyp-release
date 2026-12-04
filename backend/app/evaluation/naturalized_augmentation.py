from __future__ import annotations

from collections import Counter

import numpy as np
from sklearn.metrics import accuracy_score, confusion_matrix, f1_score
from sklearn.model_selection import StratifiedKFold

from app.evaluation.development_v2 import (
    DIMENSIONS,
    SEED,
    build_pipeline,
    input_text,
    model_factories,
)


EXPECTED_LABEL_COUNTS = {
    "Trigger": {"External": 43, "Internal": 67},
    "Recurrence": {"One-time": 73, "Recurring": 11, "Ad-hoc recurring": 26},
    "Information_Dependency": {"External only": 24, "Internal only": 52, "Hybrid": 34},
    "Beneficiary": {"Client-facing": 21, "Internal": 54, "Regulatory-facing": 35},
    "Execution_Complexity": {"Atomic": 38, "Sequential": 26, "Conditional": 46},
}


def validate_v2b(
    naturalized_rows: list[dict[str, str]],
    original_rows: list[dict[str, str]],
    structured_rows: list[dict[str, str]],
    candidate_rows: list[dict[str, str]],
    benchmark_rows: list[dict[str, str]],
) -> dict:
    original = [row for row in naturalized_rows if row.get("origin") == "Dataset v1"]
    naturalized = [
        row
        for row in naturalized_rows
        if row.get("origin") == "Dataset v2b naturalized augmentation"
    ]
    structured = [
        row for row in structured_rows if row.get("origin") == "Dataset v2 augmentation"
    ]
    original_map = {row["record_id"].removeprefix("V1-"): row for row in original}
    naturalized_map = {row["record_id"]: row for row in naturalized}
    structured_map = {row["record_id"]: row for row in structured}
    candidate_map = {row["candidate_id"]: row for row in candidate_rows}

    original_mismatches = []
    for row in original_rows:
        matched = original_map.get(row["ID"])
        if matched is None or any(
            matched[field] != row[field]
            for field in ["task_text", "task_summary", *DIMENSIONS]
        ):
            original_mismatches.append(row["ID"])

    common_ids = sorted(set(naturalized_map) & set(structured_map))
    label_mismatches = [
        record_id
        for record_id in common_ids
        if any(
            naturalized_map[record_id][dimension]
            != structured_map[record_id][dimension]
            for dimension in DIMENSIONS
        )
    ]
    provenance_mismatches = [
        record_id
        for record_id in common_ids
        if any(
            naturalized_map[record_id][field] != structured_map[record_id][field]
            for field in ["source_family", "source_domain", "source_url"]
        )
    ]
    naturalized_texts = [row.get("task_text", "").strip() for row in naturalized_rows]
    augmentation_texts = {row["task_text"].strip() for row in naturalized}
    structured_texts = {row["task_text"].strip() for row in structured}
    benchmark_texts = {row["task_text"].strip() for row in benchmark_rows}
    label_counts = {
        dimension: dict(Counter(row[dimension] for row in naturalized))
        for dimension in DIMENSIONS
    }
    structured_label_counts = {
        dimension: dict(Counter(row[dimension] for row in structured))
        for dimension in DIMENSIONS
    }

    report = {
        "total_rows": len(naturalized_rows),
        "original_development_rows": len(original),
        "naturalized_augmentation_rows": len(naturalized),
        "missing_task_text": sum(not text for text in naturalized_texts),
        "missing_labels": {
            dimension: sum(not row.get(dimension, "").strip() for row in naturalized_rows)
            for dimension in DIMENSIONS
        },
        "exact_duplicate_task_texts": len(naturalized_texts) - len(set(naturalized_texts)),
        "exact_task_text_overlap_with_realism_benchmark": len(
            set(naturalized_texts) & benchmark_texts
        ),
        "naturalized_augmentation_overlap_with_structured_augmentation": len(
            augmentation_texts & structured_texts
        ),
        "original_row_mismatch_ids": original_mismatches,
        "candidate_id_set_matches": set(naturalized_map)
        == set(structured_map)
        == set(candidate_map),
        "candidate_id_count": len(naturalized_map),
        "row_level_label_mismatch_ids": label_mismatches,
        "source_provenance_mismatch_ids": provenance_mismatches,
        "naturalized_label_counts": label_counts,
        "structured_label_counts": structured_label_counts,
        "expected_label_counts_match": all(
            label_counts[dimension] == EXPECTED_LABEL_COUNTS[dimension]
            for dimension in DIMENSIONS
        ),
        "structured_label_counts_match": all(
            label_counts[dimension] == structured_label_counts[dimension]
            for dimension in DIMENSIONS
        ),
    }
    failures = []
    if len(naturalized_rows) != 264:
        failures.append("total row count")
    if len(original) != 154 or original_mismatches:
        failures.append("original development identity")
    if len(naturalized) != 110:
        failures.append("naturalized augmentation count")
    if report["missing_task_text"] or any(report["missing_labels"].values()):
        failures.append("missing text or labels")
    if report["exact_duplicate_task_texts"]:
        failures.append("duplicate task text")
    if report["exact_task_text_overlap_with_realism_benchmark"]:
        failures.append("realism task-text overlap")
    if report["naturalized_augmentation_overlap_with_structured_augmentation"]:
        failures.append("structured task-text overlap")
    if not report["candidate_id_set_matches"] or label_mismatches or provenance_mismatches:
        failures.append("candidate concept/label/provenance control")
    if not report["expected_label_counts_match"] or not report[
        "structured_label_counts_match"
    ]:
        failures.append("augmentation label distribution")
    if failures:
        raise ValueError(f"Invalid Dataset v2b: {', '.join(failures)}")
    report["validation"] = "passed"
    return report


def cross_validate_v2b(
    rows: list[dict[str, str]], *, folds: int = 5, seed: int = SEED
) -> dict:
    texts = np.asarray([input_text(row) for row in rows])
    models: dict[str, dict] = {}
    for model_name, factory in model_factories(seed).items():
        dimensions = {}
        for dimension in DIMENSIONS:
            labels = np.asarray([row[dimension] for row in rows])
            splitter = StratifiedKFold(n_splits=folds, shuffle=True, random_state=seed)
            fold_metrics = []
            for fold_number, (train_index, test_index) in enumerate(
                splitter.split(texts, labels), start=1
            ):
                pipeline = build_pipeline(factory())
                pipeline.fit(texts[train_index].tolist(), labels[train_index].tolist())
                predicted = pipeline.predict(texts[test_index].tolist())
                fold_metrics.append(
                    {
                        "fold": fold_number,
                        "accuracy": float(accuracy_score(labels[test_index], predicted)),
                        "macro_f1": float(
                            f1_score(
                                labels[test_index], predicted, average="macro", zero_division=0
                            )
                        ),
                    }
                )
            accuracy = [item["accuracy"] for item in fold_metrics]
            macro_f1 = [item["macro_f1"] for item in fold_metrics]
            dimensions[dimension] = {
                "fold_count": folds,
                "accuracy_mean": float(np.mean(accuracy)),
                "accuracy_std": float(np.std(accuracy)),
                "macro_f1_mean": float(np.mean(macro_f1)),
                "macro_f1_std": float(np.std(macro_f1)),
                "fold_metrics": fold_metrics,
            }
        models[model_name] = {
            "dimensions": dimensions,
            "mean_macro_f1_across_dimensions": float(
                np.mean([item["macro_f1_mean"] for item in dimensions.values()])
            ),
        }
    return {
        "status": "Condition C development cross-validation only",
        "dataset_rows": len(rows),
        "folds": folds,
        "random_seed": seed,
        "stratification": "independent per TRIBE dimension",
        "models": models,
    }


def evaluate_v2b_realism(
    training_rows: list[dict[str, str]],
    benchmark_rows: list[dict[str, str]],
    *,
    seed: int = SEED,
) -> tuple[dict, list[dict[str, str | bool]], dict]:
    train_texts = [input_text(row) for row in training_rows]
    benchmark_texts = [row["task_text"].strip() for row in benchmark_rows]
    models: dict[str, dict] = {}
    prediction_rows: list[dict[str, str | bool]] = []
    matrices: dict[str, dict] = {}
    for model_name, factory in model_factories(seed).items():
        predictions_by_dimension = {}
        dimensions = {}
        for dimension in DIMENSIONS:
            pipeline = build_pipeline(factory())
            pipeline.fit(train_texts, [row[dimension] for row in training_rows])
            predicted = pipeline.predict(benchmark_texts).tolist()
            expected = [row[dimension] for row in benchmark_rows]
            predictions_by_dimension[dimension] = predicted
            dimensions[dimension] = {
                "accuracy": float(accuracy_score(expected, predicted)),
                "macro_f1": float(f1_score(expected, predicted, average="macro", zero_division=0)),
            }
            if model_name in {"logistic_regression", "linear_svm"}:
                labels = sorted(set(expected) | set(predicted))
                matrices.setdefault(model_name, {})[dimension] = {
                    "labels": labels,
                    "matrix": confusion_matrix(expected, predicted, labels=labels).tolist(),
                }
        exact_matches = 0
        for index, row in enumerate(benchmark_rows):
            output: dict[str, str | bool] = {
                "condition": "C_naturalized_264",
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
        models[model_name] = {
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
    return (
        {
            "status": "Condition C exploratory realism diagnostic only",
            "training_rows": len(training_rows),
            "benchmark_rows": len(benchmark_rows),
            "models": models,
        },
        prediction_rows,
        matrices,
    )


def matrix_count(item: dict, actual: str, predicted: str) -> int:
    labels = item["labels"]
    if actual not in labels or predicted not in labels:
        return 0
    return item["matrix"][labels.index(actual)][labels.index(predicted)]


ERROR_PATTERNS = {
    "Trigger": [("External", "Internal")],
    "Recurrence": [("One-time", "Ad-hoc recurring")],
    "Beneficiary": [
        ("Regulatory-facing", "Internal"),
        ("Client-facing", "Internal"),
    ],
    "Execution_Complexity": [
        ("Atomic", "Sequential"),
        ("Atomic", "Conditional"),
        ("Sequential", "Conditional"),
    ],
}


def compare_error_patterns(structured_matrices: dict, naturalized_matrices: dict) -> list[dict]:
    output = []
    for model_name in ("logistic_regression", "linear_svm"):
        for dimension, pairs in ERROR_PATTERNS.items():
            for actual, predicted in pairs:
                structured = matrix_count(
                    structured_matrices[model_name][dimension], actual, predicted
                )
                naturalized = matrix_count(
                    naturalized_matrices[model_name][dimension], actual, predicted
                )
                output.append(
                    {
                        "model": model_name,
                        "dimension": dimension,
                        "actual_label": actual,
                        "predicted_label": predicted,
                        "condition_b_count": structured,
                        "condition_c_count": naturalized,
                        "c_minus_b_change": naturalized - structured,
                    }
                )
    return output

