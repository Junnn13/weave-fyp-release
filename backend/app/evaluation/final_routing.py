from __future__ import annotations

from collections import Counter

from app.evaluation.dataset import HUMAN_TO_CODE
from app.routing.capability_signals import detect_text_capability_signals
from app.routing.router import route_task
from app.schemas.classification import ClassificationResult


DIMENSIONS = (
    "Trigger",
    "Recurrence",
    "Information_Dependency",
    "Beneficiary",
    "Execution_Complexity",
)
FIELD_NAMES = {
    "Trigger": "trigger",
    "Recurrence": "recurrence",
    "Information_Dependency": "information_dependency",
    "Beneficiary": "beneficiary",
    "Execution_Complexity": "execution_complexity",
}
AGENTS = ("document", "research", "drafting")
CANONICAL_ORDER = {agent: index for index, agent in enumerate(AGENTS)}


def parse_route(value: str) -> list[str]:
    value = value.strip()
    if not value:
        return []
    agents = [part.strip().lower() for part in value.split("->")]
    if any(agent not in AGENTS for agent in agents):
        raise ValueError(f"Unknown route agent in {value!r}")
    if len(agents) != len(set(agents)):
        raise ValueError(f"Duplicate route agent in {value!r}")
    if agents != sorted(agents, key=CANONICAL_ORDER.get):
        raise ValueError(f"Non-canonical route order in {value!r}")
    return agents


def classification_from_human(values: dict[str, str]) -> ClassificationResult:
    return ClassificationResult(
        **{
            FIELD_NAMES[dimension]: HUMAN_TO_CODE[dimension][values[dimension]]
            for dimension in DIMENSIONS
        }
    )


def route_string(agents: list[str]) -> str:
    return " -> ".join(agents)


def route_metrics(reference: list[list[str]], predicted: list[list[str]]) -> dict:
    ordered = sum(expected == actual for expected, actual in zip(reference, predicted, strict=True))
    set_exact = 0
    jaccards = []
    tp = fp = fn = 0
    for expected, actual in zip(reference, predicted, strict=True):
        expected_set = set(expected)
        actual_set = set(actual)
        set_exact += int(expected_set == actual_set)
        union = expected_set | actual_set
        jaccards.append(len(expected_set & actual_set) / len(union) if union else 1.0)
        tp += len(expected_set & actual_set)
        fp += len(actual_set - expected_set)
        fn += len(expected_set - actual_set)
    precision = tp / (tp + fp) if tp + fp else 1.0
    recall = tp / (tp + fn) if tp + fn else 1.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    total = len(reference)
    return {
        "rows": total,
        "ordered_exact_matches": ordered,
        "ordered_exact_percentage": 100.0 * ordered / total,
        "agent_set_exact_matches": set_exact,
        "agent_set_exact_percentage": 100.0 * set_exact / total,
        "mean_agent_set_jaccard": sum(jaccards) / total,
        "micro_agent_precision": precision,
        "micro_agent_recall": recall,
        "micro_agent_f1": f1,
        "micro_true_positives": tp,
        "micro_false_positives": fp,
        "micro_false_negatives": fn,
    }


def agent_activation_stats(reference: list[list[str]], predicted: list[list[str]]) -> dict:
    stats = {}
    for agent in AGENTS:
        expected_flags = [agent in route for route in reference]
        predicted_flags = [agent in route for route in predicted]
        tp = sum(expected and actual for expected, actual in zip(expected_flags, predicted_flags, strict=True))
        fp = sum(not expected and actual for expected, actual in zip(expected_flags, predicted_flags, strict=True))
        fn = sum(expected and not actual for expected, actual in zip(expected_flags, predicted_flags, strict=True))
        precision = tp / (tp + fp) if tp + fp else 1.0
        recall = tp / (tp + fn) if tp + fn else 1.0
        stats[agent] = {
            "reference_activations": sum(expected_flags),
            "generated_activations": sum(predicted_flags),
            "true_positives": tp,
            "false_positives": fp,
            "false_negatives": fn,
            "precision": precision,
            "recall": recall,
            "f1": 2 * precision * recall / (precision + recall) if precision + recall else 0.0,
        }
    return stats


def categorize_oracle_mismatch(task_text: str, reference: list[str], generated: list[str]) -> str:
    reference_set = set(reference)
    generated_set = set(generated)
    if reference_set == generated_set and reference != generated:
        return "ORDER_ONLY"
    if generated_set > reference_set:
        return "EXTRA_AGENT"
    signals = detect_text_capability_signals(task_text)
    if not generated and signals.unsupported_execution_actions:
        return "UNSUPPORTED_EXECUTION"
    missing = reference_set - generated_set
    scope_mismatch = (
        ("research" in missing and not signals.public_lookup)
        or ("drafting" in missing and not signals.written_output)
        or (
            "document" in missing
            and not signals.internal_source
            and not signals.information_consumption
        )
    )
    if scope_mismatch:
        return "ROUTE_REFERENCE_SCOPE_MISMATCH"
    if generated_set < reference_set:
        return "MISSING_AGENT"
    return "AMBIGUOUS_TASK_REFERENCE"


def evaluate_routing(
    benchmark_rows: list[dict[str, str]],
    saved_predictions: dict[str, dict[str, dict[str, str]]],
) -> tuple[dict, list[dict], dict, dict, list[dict]]:
    references = [parse_route(row["route_reference"]) for row in benchmark_rows]
    conditions: dict[str, list[list[str]]] = {"gold_tribe_oracle": []}
    reasons: dict[str, list[str]] = {"gold_tribe_oracle": []}
    for model_name in saved_predictions:
        conditions[model_name] = []
        reasons[model_name] = []

    per_row = []
    for index, row in enumerate(benchmark_rows):
        gold_values = {dimension: row[dimension] for dimension in DIMENSIONS}
        gold = classification_from_human(gold_values)
        decision = route_task(row["task_text"], gold)
        oracle_route = [agent.value for agent in decision.agents]
        conditions["gold_tribe_oracle"].append(oracle_route)
        reasons["gold_tribe_oracle"].append(decision.reasoning)
        for model_name, model_predictions in saved_predictions.items():
            predicted_values = model_predictions[row["benchmark_id"]]
            predicted_labels = classification_from_human(predicted_values)
            predicted_decision = route_task(row["task_text"], predicted_labels)
            conditions[model_name].append([agent.value for agent in predicted_decision.agents])
            reasons[model_name].append(predicted_decision.reasoning)

        for condition, routes in conditions.items():
            generated = routes[index]
            per_row.append(
                {
                    "benchmark_id": row["benchmark_id"],
                    "condition": condition,
                    "task_text": row["task_text"],
                    "route_reference": route_string(references[index]),
                    "generated_route": route_string(generated),
                    "ordered_exact": references[index] == generated,
                    "agent_set_exact": set(references[index]) == set(generated),
                    "agent_set_jaccard": (
                        len(set(references[index]) & set(generated))
                        / len(set(references[index]) | set(generated))
                        if set(references[index]) | set(generated)
                        else 1.0
                    ),
                    "router_reasoning": reasons[condition][index],
                }
            )

    metrics = {
        condition: route_metrics(references, routes) for condition, routes in conditions.items()
    }
    activations = {
        condition: agent_activation_stats(references, routes)
        for condition, routes in conditions.items()
    }
    impacts = {}
    for model_name, model_predictions in saved_predictions.items():
        label_error_rows = 0
        route_changed_rows = 0
        no_effect_rows = 0
        model_route_mismatch_rows = 0
        oracle_route_mismatch_rows = 0
        mismatches_already_present_under_gold = 0
        dimension_errors = Counter()
        route_change_with_dimension_error = Counter()
        rows = []
        for index, row in enumerate(benchmark_rows):
            wrong_dimensions = [
                dimension
                for dimension in DIMENSIONS
                if model_predictions[row["benchmark_id"]][dimension] != row[dimension]
            ]
            route_changed = conditions[model_name][index] != conditions["gold_tribe_oracle"][index]
            if wrong_dimensions:
                label_error_rows += 1
                route_changed_rows += int(route_changed)
                no_effect_rows += int(not route_changed)
                dimension_errors.update(wrong_dimensions)
                if route_changed:
                    route_change_with_dimension_error.update(wrong_dimensions)
            model_mismatch = conditions[model_name][index] != references[index]
            oracle_mismatch = conditions["gold_tribe_oracle"][index] != references[index]
            mismatch_already_present = (
                model_mismatch
                and oracle_mismatch
                and conditions[model_name][index] == conditions["gold_tribe_oracle"][index]
            )
            model_route_mismatch_rows += int(model_mismatch)
            oracle_route_mismatch_rows += int(oracle_mismatch)
            mismatches_already_present_under_gold += int(mismatch_already_present)
            rows.append(
                {
                    "benchmark_id": row["benchmark_id"],
                    "wrong_dimensions": wrong_dimensions,
                    "classifier_error": bool(wrong_dimensions),
                    "classifier_caused_route_change": bool(wrong_dimensions) and route_changed,
                    "classifier_error_no_routing_effect": bool(wrong_dimensions) and not route_changed,
                    "model_route_mismatch": model_mismatch,
                    "oracle_route_mismatch": oracle_mismatch,
                    "router_mismatch_already_present_under_gold": mismatch_already_present,
                }
            )
        impacts[model_name] = {
            "classification_error_rows": label_error_rows,
            "classifier_errors_that_changed_route": route_changed_rows,
            "classifier_errors_with_no_routing_effect": no_effect_rows,
            "model_route_mismatch_rows": model_route_mismatch_rows,
            "oracle_route_mismatch_rows": oracle_route_mismatch_rows,
            "router_mismatches_already_present_under_gold": (
                mismatches_already_present_under_gold
            ),
            "dimension_error_counts": dict(dimension_errors),
            "route_change_rows_with_dimension_error": dict(route_change_with_dimension_error),
            "rows": rows,
        }

    oracle_mismatches = []
    for index, row in enumerate(benchmark_rows):
        generated = conditions["gold_tribe_oracle"][index]
        if generated != references[index]:
            oracle_mismatches.append(
                {
                    "benchmark_id": row["benchmark_id"],
                    "task_text": row["task_text"],
                    "route_reference": route_string(references[index]),
                    "generated_route": route_string(generated),
                    "category": categorize_oracle_mismatch(
                        row["task_text"], references[index], generated
                    ),
                    "router_reasoning": reasons["gold_tribe_oracle"][index],
                }
            )
    return metrics, per_row, activations, impacts, oracle_mismatches
