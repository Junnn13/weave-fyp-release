from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from pathlib import Path

from app.schemas.classification import (
    Beneficiary,
    ClassificationResult,
    ExecutionComplexity,
    InformationDependency,
    Recurrence,
    Trigger,
)


HUMAN_TO_CODE = {
    "Trigger": {
        "External": Trigger.EXTERNAL,
        "Internal": Trigger.INTERNAL,
    },
    "Recurrence": {
        "One-time": Recurrence.ONE_TIME,
        "Recurring": Recurrence.RECURRING,
        "Ad-hoc recurring": Recurrence.AD_HOC_RECURRING,
    },
    "Information_Dependency": {
        "External only": InformationDependency.EXTERNAL_ONLY,
        "Internal only": InformationDependency.INTERNAL_ONLY,
        "Hybrid": InformationDependency.HYBRID,
    },
    "Beneficiary": {
        "Client-facing": Beneficiary.CLIENT_FACING,
        "Internal": Beneficiary.INTERNAL,
        "Regulatory-facing": Beneficiary.REGULATORY_FACING,
    },
    "Execution_Complexity": {
        "Atomic": ExecutionComplexity.ATOMIC,
        "Sequential": ExecutionComplexity.SEQUENTIAL,
        "Conditional": ExecutionComplexity.CONDITIONAL,
    },
}


@dataclass(frozen=True)
class TaskRow:
    task_id: str
    pool: str
    title: str
    task_text: str
    task_summary: str
    labels: ClassificationResult


def _classification_from_row(row: dict[str, str]) -> ClassificationResult:
    return ClassificationResult(
        trigger=HUMAN_TO_CODE["Trigger"][row["Trigger"]],
        recurrence=HUMAN_TO_CODE["Recurrence"][row["Recurrence"]],
        information_dependency=HUMAN_TO_CODE["Information_Dependency"][row["Information_Dependency"]],
        beneficiary=HUMAN_TO_CODE["Beneficiary"][row["Beneficiary"]],
        execution_complexity=HUMAN_TO_CODE["Execution_Complexity"][row["Execution_Complexity"]],
    )


def load_dataset(csv_path: str | Path) -> list[TaskRow]:
    csv_path = Path(csv_path)
    with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        rows = [
            TaskRow(
                task_id=row["ID"],
                pool=row["pool"],
                title=row["title"],
                task_text=row["task_text"],
                task_summary=row["task_summary"],
                labels=_classification_from_row(row),
            )
            for row in reader
        ]
    return rows


def load_split_ids(manifest_path: str | Path) -> tuple[set[str], set[str]]:
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    return set(manifest["train_ids"]), set(manifest["heldout_ids"])


def split_dataset(rows: list[TaskRow], manifest_path: str | Path) -> tuple[list[TaskRow], list[TaskRow]]:
    train_ids, heldout_ids = load_split_ids(manifest_path)
    train = [row for row in rows if row.task_id in train_ids]
    heldout = [row for row in rows if row.task_id in heldout_ids]

    all_ids = {row.task_id for row in rows}
    if train_ids & heldout_ids:
        raise ValueError("Train and held-out IDs overlap.")
    if train_ids | heldout_ids != all_ids:
        missing = all_ids - (train_ids | heldout_ids)
        extra = (train_ids | heldout_ids) - all_ids
        raise ValueError(f"Split manifest does not match dataset. missing={missing}, extra={extra}")
    return train, heldout
