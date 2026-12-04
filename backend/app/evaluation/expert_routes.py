from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path


VALID_ROUTES = {
    "research",
    "document",
    "drafting",
    "research -> drafting",
    "document -> drafting",
    "document -> research",
    "research -> document",
    "document -> research -> drafting",
    "research -> document -> drafting",
}


@dataclass(frozen=True)
class ExpertRouteRow:
    task_id: str
    task_summary: str
    expected_route: str
    rationale: str
    expert_name: str
    reviewed_at: str


@dataclass(frozen=True)
class ExpertRouteValidation:
    total_rows: int
    completed_rows: int
    invalid_routes: tuple[tuple[str, str], ...]
    missing_expert_name: tuple[str, ...]
    missing_reviewed_at: tuple[str, ...]
    duplicate_task_ids: tuple[str, ...]

    @property
    def is_complete(self) -> bool:
        return (
            self.total_rows > 0
            and self.completed_rows == self.total_rows
            and not self.invalid_routes
            and not self.missing_expert_name
            and not self.missing_reviewed_at
            and not self.duplicate_task_ids
        )


def load_expert_routes(path: str | Path) -> list[ExpertRouteRow]:
    rows: list[ExpertRouteRow] = []
    with Path(path).open("r", encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            rows.append(
                ExpertRouteRow(
                    task_id=(row.get("ID") or "").strip(),
                    task_summary=(row.get("task_summary") or "").strip(),
                    expected_route=(row.get("expected_route") or "").strip().lower(),
                    rationale=(row.get("rationale") or "").strip(),
                    expert_name=(row.get("expert_name") or "").strip(),
                    reviewed_at=(row.get("reviewed_at") or "").strip(),
                )
            )
    return rows


def validate_expert_routes(path: str | Path) -> ExpertRouteValidation:
    rows = load_expert_routes(path)

    completed = [row for row in rows if row.expected_route]
    invalid_routes = tuple(
        (row.task_id, row.expected_route)
        for row in completed
        if row.expected_route not in VALID_ROUTES
    )
    missing_expert_name = tuple(row.task_id for row in completed if not row.expert_name)
    missing_reviewed_at = tuple(row.task_id for row in completed if not row.reviewed_at)

    seen: set[str] = set()
    duplicates: list[str] = []
    for row in rows:
        if row.task_id in seen:
            duplicates.append(row.task_id)
        seen.add(row.task_id)

    return ExpertRouteValidation(
        total_rows=len(rows),
        completed_rows=len(completed),
        invalid_routes=invalid_routes,
        missing_expert_name=missing_expert_name,
        missing_reviewed_at=missing_reviewed_at,
        duplicate_task_ids=tuple(duplicates),
    )
