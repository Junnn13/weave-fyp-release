from __future__ import annotations

from collections import Counter
from collections.abc import Callable

from app.evaluation.final_routing import (
    AGENTS,
    agent_activation_stats,
    parse_route,
    route_metrics,
    route_string,
)
from app.routing.router import route_task
from app.routing.router_v03 import detect_capability_signals_v03, route_v03
from app.schemas.classification import ClassificationResult
from app.schemas.routing import RouteDecision


HISTORICAL_V02_MISMATCH_COUNTS = {
    "MISSING_AGENT": 9,
    "EXTRA_AGENT": 0,
    "ORDER_ONLY": 0,
    "UNSUPPORTED_EXECUTION": 10,
    "ROUTE_REFERENCE_SCOPE_MISMATCH": 3,
    "AMBIGUOUS_TASK_REFERENCE": 3,
}
ROUTE_ORDER = (
    "",
    "research",
    "document",
    "drafting",
    "research -> drafting",
    "document -> drafting",
    "document -> research",
    "document -> research -> drafting",
)


def _route_values(decision: RouteDecision) -> list[str]:
    return [agent.value for agent in decision.agents]


def _categorize_v03_mismatch(
    task_text: str,
    labels: ClassificationResult,
    reference: list[str],
    generated: list[str],
) -> str:
    reference_set = set(reference)
    generated_set = set(generated)
    if reference_set == generated_set and reference != generated:
        return "ORDER_ONLY"
    if generated_set > reference_set:
        return "EXTRA_AGENT"

    signals = detect_capability_signals_v03(task_text, labels)
    if not generated and signals.unsupported_side_effect_requested:
        return "UNSUPPORTED_EXECUTION"

    missing = reference_set - generated_set
    scope_mismatch = (
        ("research" in missing and not signals.external_lookup_needed)
        or ("drafting" in missing and not signals.written_output_needed)
        or ("document" in missing and not signals.internal_information_needed)
    )
    if scope_mismatch:
        return "ROUTE_REFERENCE_SCOPE_MISMATCH"
    if generated_set < reference_set:
        return "MISSING_AGENT"
    return "AMBIGUOUS_TASK_REFERENCE"


def evaluate_historical_routes(
    rows: list[dict],
    deepseek_predictions: dict[str, ClassificationResult] | None = None,
) -> dict:
    """Evaluate v0.2.1 and v0.3 on historical expert-route development data."""

    references = [parse_route(row["expected_route"]) for row in rows]
    route_functions: dict[str, tuple[Callable, str]] = {
        "v02_gold": (route_task, "gold_labels"),
        "v03_gold": (route_v03, "gold_labels"),
    }
    if deepseek_predictions is not None:
        route_functions.update(
            {
                "v02_deepseek": (route_task, "deepseek_labels"),
                "v03_deepseek": (route_v03, "deepseek_labels"),
            }
        )

    routes: dict[str, list[list[str]]] = {condition: [] for condition in route_functions}
    reasons: dict[str, list[str]] = {condition: [] for condition in route_functions}
    for row in rows:
        for condition, (router, label_source) in route_functions.items():
            labels = (
                row["gold_labels"]
                if label_source == "gold_labels"
                else deepseek_predictions[row["task_id"]]
            )
            decision = router(row["task_text"], labels)
            routes[condition].append(_route_values(decision))
            reasons[condition].append(decision.reasoning)

    metrics = {
        condition: route_metrics(references, generated)
        for condition, generated in routes.items()
    }
    activations = {
        condition: agent_activation_stats(references, generated)
        for condition, generated in routes.items()
    }

    per_row = []
    for index, row in enumerate(rows):
        for condition in route_functions:
            generated = routes[condition][index]
            per_row.append(
                {
                    "task_id": row["task_id"],
                    "condition": condition,
                    "task_text": row["task_text"],
                    "route_reference": route_string(references[index]),
                    "generated_route": route_string(generated),
                    "ordered_exact": generated == references[index],
                    "agent_set_exact": set(generated) == set(references[index]),
                    "reasoning": reasons[condition][index],
                }
            )

    v03_mismatches = []
    for index, row in enumerate(rows):
        generated = routes["v03_gold"][index]
        if generated != references[index]:
            v03_mismatches.append(
                {
                    "task_id": row["task_id"],
                    "task_text": row["task_text"],
                    "route_reference": route_string(references[index]),
                    "v02_generated_route": route_string(routes["v02_gold"][index]),
                    "v03_generated_route": route_string(generated),
                    "category": _categorize_v03_mismatch(
                        row["task_text"], row["gold_labels"], references[index], generated
                    ),
                    "reasoning": reasons["v03_gold"][index],
                }
            )

    mismatch_counts = Counter(item["category"] for item in v03_mismatches)
    for category in HISTORICAL_V02_MISMATCH_COUNTS:
        mismatch_counts.setdefault(category, 0)

    activation_changes = {}
    for agent in AGENTS:
        recovered = []
        new_false_positives = []
        lost_true_positives = []
        for index, row in enumerate(rows):
            expected = agent in references[index]
            old = agent in routes["v02_gold"][index]
            new = agent in routes["v03_gold"][index]
            if expected and not old and new:
                recovered.append(row["task_id"])
            if not expected and not old and new:
                new_false_positives.append(row["task_id"])
            if expected and old and not new:
                lost_true_positives.append(row["task_id"])
        activation_changes[agent] = {
            "recovered_true_positives": recovered,
            "new_false_positives": new_false_positives,
            "lost_true_positives": lost_true_positives,
        }

    worsened = [
        rows[index]["task_id"]
        for index in range(len(rows))
        if routes["v02_gold"][index] == references[index]
        and routes["v03_gold"][index] != references[index]
    ]
    improved = [
        rows[index]["task_id"]
        for index in range(len(rows))
        if routes["v02_gold"][index] != references[index]
        and routes["v03_gold"][index] == references[index]
    ]
    return {
        "metrics": metrics,
        "agent_activations": activations,
        "per_row": per_row,
        "mismatch_comparison": {
            "v02_locked_counts": HISTORICAL_V02_MISMATCH_COUNTS,
            "v03_counts": dict(sorted(mismatch_counts.items())),
            "v03_rows": v03_mismatches,
        },
        "activation_changes": activation_changes,
        "improved_task_ids": improved,
        "worsened_task_ids": worsened,
    }


def structural_route_audit(rows: list[dict]) -> dict:
    """Describe route structure without treating development rows as route truth."""

    conditions = {"v02": route_task, "v03": route_v03}
    report = {}
    for condition, router in conditions.items():
        route_counts = Counter()
        research_count = document_count = drafting_count = unsupported_count = 0
        row_results = []
        for row in rows:
            task_text = row["task_text"]
            labels = row["labels"]
            decision = router(task_text, labels)
            route = _route_values(decision)
            route_value = route_string(route)
            route_counts[route_value] += 1
            research_count += int("research" in route)
            document_count += int("document" in route)
            drafting_count += int("drafting" in route)
            signals = detect_capability_signals_v03(task_text, labels)
            unsupported_count += int(signals.unsupported_side_effect_requested)
            row_results.append(
                {
                    "record_id": row["record_id"],
                    "condition": condition,
                    "generated_route": route_value,
                    "v03_unsupported_side_effect": signals.unsupported_side_effect_requested,
                    "reasoning": decision.reasoning,
                }
            )
        total = len(rows)
        report[condition] = {
            "rows": total,
            "route_distribution": {
                route: route_counts.get(route, 0) for route in ROUTE_ORDER
            },
            "research_containing_count": research_count,
            "research_containing_percentage": 100.0 * research_count / total,
            "document_containing_count": document_count,
            "document_containing_percentage": 100.0 * document_count / total,
            "drafting_containing_count": drafting_count,
            "drafting_containing_percentage": 100.0 * drafting_count / total,
            "unsupported_side_effect_count": unsupported_count,
            "unsupported_side_effect_percentage": 100.0 * unsupported_count / total,
            "rows_detail": row_results,
        }
    return report
