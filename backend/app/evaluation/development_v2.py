from __future__ import annotations

import csv
import hashlib
from collections import Counter
from pathlib import Path
from typing import Callable

import numpy as np
from sklearn.base import ClassifierMixin
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, f1_score
from sklearn.model_selection import StratifiedKFold
from sklearn.naive_bayes import MultinomialNB
from sklearn.pipeline import Pipeline
from sklearn.svm import LinearSVC


SEED = 20261005
DIMENSIONS = (
    "Trigger",
    "Recurrence",
    "Information_Dependency",
    "Beneficiary",
    "Execution_Complexity",
)
DEVELOPMENT_ROLES = {"DEVELOPMENT", "DEVELOPMENT_AUGMENTATION"}
EXPECTED_ROLE_COUNTS = {"DEVELOPMENT": 154, "DEVELOPMENT_AUGMENTATION": 110}


def load_csv_rows(path: str | Path) -> tuple[list[str], list[dict[str, str]]]:
    with Path(path).open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        return list(reader.fieldnames or []), list(reader)


def input_text(row: dict[str, str]) -> str:
    """Match the project's established `task_summary or task_text` convention."""
    return row.get("task_summary", "").strip() or row.get("task_text", "").strip()


def validate_augmented_development(rows: list[dict[str, str]]) -> None:
    if len(rows) != 264:
        raise ValueError(f"Expected 264 augmented development rows, found {len(rows)}.")
    role_counts = Counter(row.get("role", "") for row in rows)
    if dict(role_counts) != EXPECTED_ROLE_COUNTS:
        raise ValueError(
            "Augmented development role boundary is invalid: "
            f"expected {EXPECTED_ROLE_COUNTS}, found {dict(role_counts)}."
        )
    unexpected = set(role_counts) - DEVELOPMENT_ROLES
    if unexpected:
        raise ValueError(f"Non-development roles cannot be used for CV: {sorted(unexpected)}")
    missing = [dimension for dimension in DIMENSIONS if any(not row.get(dimension, "").strip() for row in rows)]
    if missing:
        raise ValueError(f"Missing labels in augmented development data: {sorted(set(missing))}")
    if any(not input_text(row) for row in rows):
        raise ValueError("Every augmented development row must have model input text.")
    record_ids = [row.get("record_id", "") for row in rows]
    if not all(record_ids) or len(record_ids) != len(set(record_ids)):
        raise ValueError("Augmented development record IDs must be present and unique.")


def _counts_with_percentages(values: list[str]) -> dict[str, dict[str, float | int]]:
    counts = Counter(values)
    total = len(values)
    return {
        label: {"count": count, "percentage": round(100.0 * count / total, 4)}
        for label, count in sorted(counts.items())
    }


def sha256(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def audit_dataset(path: str | Path) -> dict:
    fields, rows = load_csv_rows(path)
    complete_rows = [tuple(row.get(field, "") for field in fields) for row in rows]
    task_texts = [row.get("task_text", "") for row in rows]
    summaries = [row.get("task_summary", "") for row in rows]

    return {
        "dataset": str(path),
        "sha256": sha256(path),
        "total_rows": len(rows),
        "exact_duplicate_rows": len(complete_rows) - len(set(complete_rows)),
        "exact_duplicate_task_texts": len(task_texts) - len(set(task_texts)),
        "exact_duplicate_task_summaries": len(summaries) - len(set(summaries)),
        "missing": {
            "task_text": sum(not value.strip() for value in task_texts),
            "task_summary": sum(not value.strip() for value in summaries),
            "model_input_text": sum(not input_text(row) for row in rows),
            "labels": {
                dimension: sum(not row.get(dimension, "").strip() for row in rows)
                for dimension in DIMENSIONS
            },
        },
        "tribe_class_distributions": {
            dimension: _counts_with_percentages([row.get(dimension, "") for row in rows])
            for dimension in DIMENSIONS
        },
        "source_counts": dict(sorted(Counter(row.get("source_family", "") for row in rows).items())),
        "origin_counts": dict(sorted(Counter(row.get("origin", "") for row in rows).items())),
        "role_counts": dict(sorted(Counter(row.get("role", "") for row in rows).items())),
    }


def model_factories(seed: int = SEED) -> dict[str, Callable[[], ClassifierMixin]]:
    return {
        "multinomial_naive_bayes": lambda: MultinomialNB(alpha=1.0),
        "logistic_regression": lambda: LogisticRegression(
            max_iter=2500,
            class_weight="balanced",
            random_state=seed,
        ),
        "linear_svm": lambda: LinearSVC(
            class_weight="balanced",
            random_state=seed,
            max_iter=5000,
        ),
    }


def build_pipeline(classifier: ClassifierMixin) -> Pipeline:
    return Pipeline(
        [
            (
                "tfidf",
                TfidfVectorizer(
                    lowercase=True,
                    ngram_range=(1, 2),
                    min_df=1,
                    sublinear_tf=True,
                ),
            ),
            ("classifier", classifier),
        ]
    )


def cross_validate_models(
    rows: list[dict[str, str]], *, folds: int = 5, seed: int = SEED
) -> dict:
    validate_augmented_development(rows)
    texts = np.asarray([input_text(row) for row in rows])
    results: dict[str, dict] = {}

    for model_name, factory in model_factories(seed).items():
        dimension_results: dict[str, dict] = {}
        for dimension in DIMENSIONS:
            labels = np.asarray([row[dimension] for row in rows])
            minimum_class_count = min(Counter(labels).values())
            if minimum_class_count < folds:
                raise ValueError(
                    f"{dimension} has a minimum class count of {minimum_class_count}; "
                    f"cannot run {folds}-fold stratified CV."
                )
            splitter = StratifiedKFold(n_splits=folds, shuffle=True, random_state=seed)
            fold_metrics = []
            for fold_number, (train_index, test_index) in enumerate(splitter.split(texts, labels), start=1):
                pipeline = build_pipeline(factory())
                pipeline.fit(texts[train_index].tolist(), labels[train_index].tolist())
                predictions = pipeline.predict(texts[test_index].tolist())
                fold_metrics.append(
                    {
                        "fold": fold_number,
                        "test_rows": int(len(test_index)),
                        "accuracy": float(accuracy_score(labels[test_index], predictions)),
                        "macro_f1": float(
                            f1_score(labels[test_index], predictions, average="macro", zero_division=0)
                        ),
                    }
                )
            accuracies = [item["accuracy"] for item in fold_metrics]
            macro_f1s = [item["macro_f1"] for item in fold_metrics]
            dimension_results[dimension] = {
                "fold_count": folds,
                "class_counts": dict(sorted(Counter(labels).items())),
                "accuracy_mean": float(np.mean(accuracies)),
                "accuracy_std": float(np.std(accuracies)),
                "macro_f1_mean": float(np.mean(macro_f1s)),
                "macro_f1_std": float(np.std(macro_f1s)),
                "fold_metrics": fold_metrics,
            }
        results[model_name] = {
            "dimensions": dimension_results,
            "mean_macro_f1_across_dimensions": float(
                np.mean([item["macro_f1_mean"] for item in dimension_results.values()])
            ),
        }

    return {
        "status": "development_cross_validation_only",
        "selection_policy": "Historical held-out diagnostics are excluded from model selection.",
        "dataset_rows": len(rows),
        "folds": folds,
        "stratification": "independent per TRIBE dimension",
        "random_seed": seed,
        "input_text_convention": "task_summary or task_text",
        "tfidf": {"lowercase": True, "ngram_range": [1, 2], "min_df": 1, "sublinear_tf": True},
        "models": results,
    }


def historical_diagnostic(
    development_rows: list[dict[str, str]], historical_rows: list[dict[str, str]], *, seed: int = SEED
) -> tuple[dict, list[dict[str, str | bool]]]:
    validate_augmented_development(development_rows)
    if len(historical_rows) != 40 or set(Counter(row.get("role", "") for row in historical_rows)) != {
        "LEGACY_HOLDOUT_DIAGNOSTIC_ONLY"
    }:
        raise ValueError("Historical diagnostic input must be exactly 40 legacy held-out rows.")

    development_texts = [input_text(row) for row in development_rows]
    historical_texts = [input_text(row) for row in historical_rows]
    results: dict[str, dict] = {}
    prediction_rows: list[dict[str, str | bool]] = []

    for model_name, factory in model_factories(seed).items():
        predictions_by_dimension: dict[str, list[str]] = {}
        dimension_metrics: dict[str, dict[str, float]] = {}
        for dimension in DIMENSIONS:
            pipeline = build_pipeline(factory())
            pipeline.fit(development_texts, [row[dimension] for row in development_rows])
            predictions = pipeline.predict(historical_texts).tolist()
            predictions_by_dimension[dimension] = predictions
            expected = [row[dimension] for row in historical_rows]
            dimension_metrics[dimension] = {
                "accuracy": float(accuracy_score(expected, predictions)),
                "macro_f1": float(f1_score(expected, predictions, average="macro", zero_division=0)),
            }

        exact = 0
        for index, row in enumerate(historical_rows):
            output: dict[str, str | bool] = {
                "diagnostic_label": "historical diagnostic",
                "model": model_name,
                "record_id": row["record_id"],
                "task_summary": row["task_summary"],
            }
            row_exact = True
            for dimension in DIMENSIONS:
                expected = row[dimension]
                predicted = predictions_by_dimension[dimension][index]
                output[f"expected_{dimension}"] = expected
                output[f"predicted_{dimension}"] = predicted
                row_exact = row_exact and expected == predicted
            output["exact_five_dimension_match"] = row_exact
            exact += int(row_exact)
            prediction_rows.append(output)

        results[model_name] = {
            "dimensions": dimension_metrics,
            "exact_five_dimension_matches": exact,
            "total_rows": len(historical_rows),
            "exact_five_dimension_match_accuracy": exact / len(historical_rows),
        }

    return (
        {
            "status": "historical diagnostic only",
            "prohibition": "Do not use these scores for tuning or model selection.",
            "training_rows": len(development_rows),
            "diagnostic_rows": len(historical_rows),
            "models": results,
            "preserved_frozen_v1_tfidf_lr_reference": {
                "training_rows": 154,
                "exact_five_dimension_matches": 10,
                "total_rows": 40,
                "exact_five_dimension_match_accuracy": 0.25,
            },
        },
        prediction_rows,
    )

