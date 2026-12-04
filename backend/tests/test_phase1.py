from pathlib import Path

import pytest

from app.evaluation.dataset import load_dataset, split_dataset
from app.evaluation.expert_routes import VALID_ROUTES, validate_expert_routes
from app.routing.keyword_baseline import keyword_route
from app.routing.router import route_task
from app.schemas.classification import (
    Beneficiary,
    ClassificationResult,
    ExecutionComplexity,
    InformationDependency,
    Recurrence,
    Trigger,
)

ROOT = Path(__file__).resolve().parents[2]


def labels(info: InformationDependency) -> ClassificationResult:
    return ClassificationResult(
        trigger=Trigger.EXTERNAL,
        recurrence=Recurrence.AD_HOC_RECURRING,
        information_dependency=info,
        beneficiary=Beneficiary.REGULATORY_FACING,
        execution_complexity=ExecutionComplexity.SEQUENTIAL,
    )


@pytest.mark.skip(reason="Historical dataset is withheld from the release.")
def test_frozen_split_sizes_and_no_overlap():
    rows = load_dataset(ROOT / "data" / "curated" / "weave_final_curated_dataset.csv")
    train, heldout = split_dataset(rows, ROOT / "data" / "evaluation" / "split_manifest.json")
    assert len(rows) == 194
    assert len(train) == 154
    assert len(heldout) == 40
    assert {row.task_id for row in train}.isdisjoint({row.task_id for row in heldout})


def test_external_only_does_not_force_research():
    result = route_task("Check the client case file for the missing IC.", labels(InformationDependency.EXTERNAL_ONLY))
    assert [agent.value for agent in result.agents] == ["document"]


def test_document_research_drafting_default_order():
    task = "Review the client submission, check the latest NPRA requirements, and prepare a compliance report."
    result = route_task(task, labels(InformationDependency.HYBRID))
    assert [agent.value for agent in result.agents] == ["document", "research", "drafting"]


def test_keyword_baseline_does_not_require_tribe_labels():
    result = keyword_route("Research current NPRA requirements and draft a summary report.")
    assert [agent.value for agent in result.agents] == ["research", "drafting"]


@pytest.mark.skip(reason="Historical route annotations are withheld from the release.")
def test_expert_route_sheet_has_40_unique_tasks_and_is_complete():
    result = validate_expert_routes(ROOT / "data" / "evaluation" / "expert_routes.csv")
    assert result.total_rows == 40
    assert result.completed_rows == 40
    assert result.is_complete is True
    assert not result.duplicate_task_ids
    assert not result.invalid_routes
    assert not result.missing_expert_name
    assert not result.missing_reviewed_at


def test_expert_route_whitelist_matches_routing_rules_v01():
    assert "document -> research -> drafting" in VALID_ROUTES
    assert "research -> document -> drafting" in VALID_ROUTES
    assert "drafting -> research" not in VALID_ROUTES
