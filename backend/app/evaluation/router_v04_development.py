"""Evaluation utilities for the observed-data Router v0.4 development experiment."""

from __future__ import annotations

import csv
import hashlib
from collections import Counter
from pathlib import Path
from typing import Any, Mapping, Sequence

from app.evaluation.router_v03_fresh_evaluation import (
    _agent_metrics,
    _per_route_metrics,
    _route_metrics,
    parse_route,
    route_string,
)
from app.routing.router import route_task
from app.routing.router_v03 import detect_capability_signals_v03, route_v03
from app.routing.router_v04_experimental import (
    CAPABILITIES,
    SemanticCapabilityScore,
    capabilities_to_route,
    choose_f1_threshold,
)
from app.schemas.classification import ClassificationResult


EXPECTED_HASHES = {
    "fresh": "decc3bbdceee6f0ceca043e8388b58252ecb3536320ed2f150caa4c8d446fed5",
    "v2b": "7720c72c52de70c5b72fe7b88d6dcb04987314c7533d203d4987dd153b8e493b",
    "final": "b3fe038e0562687acf21bbe08e57b6ec9053b3daca876e3f8f562bd3b3829f8a",
}
ROUTE_LABELS = (
    "empty", "Document", "Research", "Drafting", "Document -> Research",
    "Document -> Drafting", "Research -> Drafting", "Document -> Research -> Drafting",
)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def normalize_task_text(value: str) -> str:
    return " ".join(value.split()).casefold()


def canonical_source_family(row: Mapping[str, str], benchmark: str) -> str:
    if benchmark == "historical":
        pool = row["pool"]
        return "AutomationBench" if pool.startswith("AutomationBench_") else pool
    if benchmark == "phase6_final":
        return row["source_family"]
    dataset = row["source_dataset"]
    if dataset == "WebArena Verified":
        return dataset
    return row["source_family"]


def _read(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


def _saved_values(row: Mapping[str, str], prefix: str = "") -> dict[str, str]:
    return {
        "saved_trigger": row[f"{prefix}trigger"],
        "saved_recurrence": row[f"{prefix}recurrence"],
        "saved_information_dependency": row[f"{prefix}information_dependency"],
        "saved_beneficiary": row[f"{prefix}beneficiary"],
        "saved_execution_complexity": row[f"{prefix}execution_complexity"],
    }


def _development_row(
    *, dev_id: str, benchmark: str, original_id: str, task_text: str,
    route_reference: str, source_family: str, saved: Mapping[str, str],
    reference_status: str,
) -> dict[str, Any]:
    route = set(parse_route(route_reference))
    return {
        "dev_id": dev_id,
        "original_benchmark": benchmark,
        "original_task_id": original_id,
        "task_text": task_text.strip(),
        "route_reference": route_string(parse_route(route_reference)),
        "source_family": source_family,
        **saved,
        "route_has_document": "document" in route,
        "route_has_research": "research" in route,
        "route_has_drafting": "drafting" in route,
        "reference_status": reference_status,
    }


def build_development_corpus(root: Path) -> tuple[list[dict[str, Any]], dict[str, str]]:
    paths = {
        "historical_tasks": root / "data/evaluation/heldout.csv",
        "historical_routes": root / "data/evaluation/expert_routes.csv",
        "historical_predictions": root / "outputs/deepseek_predictions.csv",
        "phase6_benchmark": root / "data/evaluation/final/final_evaluation_benchmark_v1.csv",
        "phase5_predictions": root / "outputs/evaluation/phase5_final_deepseek_predictions.csv",
        "fresh_benchmark": root / "data/evaluation/router_v03_fresh/fresh_routing_benchmark_v1.csv",
        "fresh_predictions": root / "outputs/evaluation/router_v03_fresh_deepseek_predictions.csv",
    }
    if sha256(paths["phase6_benchmark"]) != EXPECTED_HASHES["final"]:
        raise ValueError("Previous final benchmark hash mismatch")
    if sha256(paths["fresh_benchmark"]) != EXPECTED_HASHES["fresh"]:
        raise ValueError("Fresh Router v0.3 benchmark hash mismatch")

    historical = _read(paths["historical_tasks"])
    routes = {r["ID"]: r for r in _read(paths["historical_routes"])}
    old_predictions = {r["ID"]: r for r in _read(paths["historical_predictions"])}
    final = _read(paths["phase6_benchmark"])
    phase5 = {r["benchmark_id"]: r for r in _read(paths["phase5_predictions"])}
    fresh = _read(paths["fresh_benchmark"])
    fresh_predictions = {r["benchmark_id"]: r for r in _read(paths["fresh_predictions"])}
    required = (len(historical), len(routes), len(old_predictions), len(final), len(phase5), len(fresh), len(fresh_predictions))
    if required != (40,) * 7:
        raise ValueError(f"Required source/prediction row counts are incomplete: {required}")
    if {r["ID"] for r in historical} != set(routes) or set(routes) != set(old_predictions):
        raise ValueError("Historical saved TRIBE predictions cannot be deterministically matched")
    if {r["benchmark_id"] for r in final} != set(phase5):
        raise ValueError("Phase 5 saved TRIBE predictions cannot be deterministically matched")
    if {r["benchmark_candidate_id"] for r in fresh} != set(fresh_predictions):
        raise ValueError("Fresh saved TRIBE predictions cannot be deterministically matched")
    if any(str(r["success"]).lower() != "true" for r in fresh_predictions.values()):
        raise ValueError("A fresh saved TRIBE prediction is unsuccessful")

    rows: list[dict[str, Any]] = []
    for index, source in enumerate(historical, 1):
        prediction = old_predictions[source["ID"]]
        rows.append(_development_row(
            dev_id=f"V04D-{index:03d}", benchmark="historical_routing_set",
            original_id=source["ID"], task_text=routes[source["ID"]]["task_summary"],
            route_reference=routes[source["ID"]]["expected_route"],
            source_family=canonical_source_family(source, "historical"),
            saved=_saved_values(prediction, "predicted_"),
            reference_status="finalized historical route reference",
        ))
    for offset, source in enumerate(final, 41):
        prediction = phase5[source["benchmark_id"]]
        saved = {
            "saved_trigger": prediction["predicted_Trigger"],
            "saved_recurrence": prediction["predicted_Recurrence"],
            "saved_information_dependency": prediction["predicted_Information_Dependency"],
            "saved_beneficiary": prediction["predicted_Beneficiary"],
            "saved_execution_complexity": prediction["predicted_Execution_Complexity"],
        }
        rows.append(_development_row(
            dev_id=f"V04D-{offset:03d}", benchmark="phase6_final_routing_benchmark",
            original_id=source["benchmark_id"], task_text=source["task_text"],
            route_reference=source["route_reference"],
            source_family=canonical_source_family(source, "phase6_final"), saved=saved,
            reference_status=source["freeze_status"],
        ))
    for offset, source in enumerate(fresh, 81):
        prediction = fresh_predictions[source["benchmark_candidate_id"]]
        rows.append(_development_row(
            dev_id=f"V04D-{offset:03d}", benchmark="router_v03_fresh_benchmark",
            original_id=source["benchmark_candidate_id"], task_text=source["task_text"],
            route_reference=source["route_reference"],
            source_family=canonical_source_family(source, "fresh"),
            saved=_saved_values(prediction), reference_status=source["review_status"],
        ))
    normalized = [normalize_task_text(r["task_text"]) for r in rows]
    if len(rows) != 120 or len(set(normalized)) != 120:
        duplicates = [text for text, count in Counter(normalized).items() if count > 1]
        raise ValueError(f"Expected exactly 120 unique rows; got {len(rows)} rows, {len(set(normalized))} unique; duplicates={duplicates}")
    return rows, {name: str(path.relative_to(root)) for name, path in paths.items()}


def write_corpus(path: Path, rows: Sequence[Mapping[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def bool_value(value: Any) -> bool:
    return value if isinstance(value, bool) else str(value).strip().lower() == "true"


def reference_routes(rows: Sequence[Mapping[str, Any]]) -> list[list[str]]:
    return [parse_route(str(row["route_reference"])) for row in rows]


def summarize_condition(rows: Sequence[Mapping[str, Any]], predictions: Sequence[Sequence[str]]) -> dict[str, Any]:
    references = reference_routes(rows)
    labels = [route_string(route).title().replace("Empty", "empty") for route in references]
    route = _route_metrics(references, predictions)
    agents = _agent_metrics(references, predictions)
    per_route = _per_route_metrics(labels, references, predictions)
    by_source: dict[str, Any] = {}
    for family in sorted({str(row["source_family"]) for row in rows}):
        positions = [i for i, row in enumerate(rows) if row["source_family"] == family]
        source_refs = [references[i] for i in positions]
        source_preds = [list(predictions[i]) for i in positions]
        metrics = _route_metrics(source_refs, source_preds)
        research = _agent_metrics(source_refs, source_preds)["research"]
        by_source[family] = {
            "rows": len(positions),
            "exact_accuracy": metrics["ordered_exact_accuracy"],
            "mean_jaccard": metrics["mean_jaccard"],
            "micro_f1": metrics["micro_f1"],
            "research_recall": research["recall"],
        }
    return {
        "route_metrics": route,
        "capability_metrics": agents,
        "per_route": per_route,
        "source_metrics": by_source,
        "unweighted_mean_source_exact": sum(v["exact_accuracy"] for v in by_source.values()) / len(by_source),
        "research_analysis": {
            "reference_positives": sum("research" in route for route in references),
            **agents["research"],
            "recall_by_source": {family: value["research_recall"] for family, value in by_source.items()},
        },
    }


def semantic_oof_predictions(
    rows: Sequence[Mapping[str, Any]], score_rows: Sequence[Mapping[str, SemanticCapabilityScore]]
) -> tuple[list[list[str]], list[dict[str, Any]]]:
    predictions: list[list[str] | None] = [None] * len(rows)
    details: list[dict[str, Any] | None] = [None] * len(rows)
    families = sorted({str(row["source_family"]) for row in rows})
    for family in families:
        train = [i for i, row in enumerate(rows) if row["source_family"] != family]
        test = [i for i, row in enumerate(rows) if row["source_family"] == family]
        thresholds = {
            capability: choose_f1_threshold(
                [score_rows[i][capability].score for i in train],
                [bool_value(rows[i][f"route_has_{capability}"]) for i in train],
            ) for capability in CAPABILITIES
        }
        for i in test:
            decisions = {capability: score_rows[i][capability].score >= thresholds[capability] for capability in CAPABILITIES}
            predictions[i] = capabilities_to_route(*(decisions[c] for c in CAPABILITIES))
            details[i] = {
                "held_out_source_family": family,
                "training_source_families": [f for f in families if f != family],
                "thresholds": thresholds,
                "capabilities": {
                    capability: {
                        "score": score_rows[i][capability].score,
                        "threshold": thresholds[capability],
                        "predicted": decisions[capability],
                        "closest_prototype_index": score_rows[i][capability].closest_prototype_index,
                        "closest_prototype": score_rows[i][capability].closest_prototype,
                    } for capability in CAPABILITIES
                },
            }
    return [p for p in predictions if p is not None], [d for d in details if d is not None]


def _margin_key(
    rows: Sequence[Mapping[str, Any]], positions: Sequence[int], scores: Sequence[Mapping[str, SemanticCapabilityScore]],
    thresholds: Mapping[str, float], judge: Sequence[Mapping[str, Any]], margin: float,
) -> tuple[float, float, int]:
    refs, preds, fallback_count = [], [], 0
    for i in positions:
        refs.append(parse_route(str(rows[i]["route_reference"])))
        values, any_ambiguous = {}, False
        for capability in CAPABILITIES:
            score, threshold = scores[i][capability].score, thresholds[capability]
            ambiguous = threshold - margin < score < threshold + margin
            any_ambiguous |= ambiguous
            values[capability] = bool(judge[i][f"needs_{capability}"]) if ambiguous else score >= threshold
        fallback_count += int(any_ambiguous)
        preds.append(capabilities_to_route(*(values[c] for c in CAPABILITIES)))
    metrics = _route_metrics(refs, preds)
    return metrics["ordered_exact_accuracy"], metrics["mean_jaccard"], -fallback_count


def hybrid_oof_predictions(
    rows: Sequence[Mapping[str, Any]], scores: Sequence[Mapping[str, SemanticCapabilityScore]],
    judge: Sequence[Mapping[str, Any]], margins: Sequence[float] = (0.02, 0.04, 0.06, 0.08, 0.10),
) -> tuple[list[list[str]], list[dict[str, Any]]]:
    predictions: list[list[str] | None] = [None] * len(rows)
    details: list[dict[str, Any] | None] = [None] * len(rows)
    families = sorted({str(row["source_family"]) for row in rows})
    for family in families:
        train = [i for i, row in enumerate(rows) if row["source_family"] != family]
        test = [i for i, row in enumerate(rows) if row["source_family"] == family]
        thresholds = {capability: choose_f1_threshold(
            [scores[i][capability].score for i in train],
            [bool_value(rows[i][f"route_has_{capability}"]) for i in train],
        ) for capability in CAPABILITIES}
        margin = max(margins, key=lambda value: _margin_key(rows, train, scores, thresholds, judge, value))
        for i in test:
            values, capability_details, fallback = {}, {}, False
            for capability in CAPABILITIES:
                score, threshold = scores[i][capability].score, thresholds[capability]
                ambiguous = threshold - margin < score < threshold + margin
                fallback |= ambiguous
                semantic = score >= threshold
                decision = bool(judge[i][f"needs_{capability}"]) if ambiguous else semantic
                values[capability] = decision
                capability_details[capability] = {
                    "score": score, "threshold": threshold, "margin": margin,
                    "ambiguous": ambiguous, "semantic_decision": semantic,
                    "deepseek_fallback_decision": bool(judge[i][f"needs_{capability}"]) if ambiguous else None,
                    "final_decision": decision,
                }
            predictions[i] = capabilities_to_route(*(values[c] for c in CAPABILITIES))
            details[i] = {"held_out_source_family": family, "selected_margin": margin,
                          "fallback_occurred": fallback, "capabilities": capability_details}
    return [p for p in predictions if p is not None], [d for d in details if d is not None]


def classification_from_dev(row: Mapping[str, Any]) -> ClassificationResult:
    return ClassificationResult(
        trigger=str(row["saved_trigger"]).lower().replace("-", "_").replace(" ", "_"),
        recurrence=str(row["saved_recurrence"]).lower().replace("-", "_").replace(" ", "_"),
        information_dependency=str(row["saved_information_dependency"]).lower().replace("-", "_").replace(" ", "_"),
        beneficiary=str(row["saved_beneficiary"]).lower().replace("-", "_").replace(" ", "_"),
        execution_complexity=str(row["saved_execution_complexity"]).lower().replace("-", "_").replace(" ", "_"),
    )


def legacy_predictions(rows: Sequence[Mapping[str, Any]]) -> dict[str, list[list[str]]]:
    output = {"router_v021": [], "router_v03": []}
    for row in rows:
        labels = classification_from_dev(row)
        output["router_v021"].append([a.value for a in route_task(str(row["task_text"]), labels).agents])
        output["router_v03"].append([a.value for a in route_v03(str(row["task_text"]), labels).agents])
    return output


def mismatch_analysis(
    rows: Sequence[Mapping[str, Any]], predictions: Sequence[Sequence[str]], details: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    counts: Counter[str] = Counter()
    mismatch_rows = []
    for index, (row, prediction) in enumerate(zip(rows, predictions, strict=True)):
        reference = parse_route(str(row["route_reference"]))
        if reference == list(prediction):
            continue
        missing, extra = set(reference) - set(prediction), set(prediction) - set(reference)
        differences = [("missed " + c.title()) for c in CAPABILITIES if c in missing] + [("extra " + c.title()) for c in CAPABILITIES if c in extra]
        if len(differences) > 1:
            counts["multiple capability errors"] += 1
        for category in differences:
            counts[category] += 1
        labels = classification_from_dev(row)
        signals = detect_capability_signals_v03(str(row["task_text"]), labels)
        scope = (("document" in missing and not signals.internal_information_needed) or
                 ("research" in missing and not signals.external_lookup_needed) or
                 ("drafting" in missing and not signals.written_output_needed))
        if scope:
            counts["reference-scope disagreement"] += 1
        mismatch_rows.append({
            "dev_id": row["dev_id"], "source_family": row["source_family"],
            "task_text": row["task_text"], "route_reference": route_string(reference),
            "predicted_route": route_string(prediction), "categories": differences,
            "reference_scope_disagreement": scope,
            "detail": details[index] if details else None,
        })
    for category in ("missed Document", "extra Document", "missed Research", "extra Research",
                     "missed Drafting", "extra Drafting", "multiple capability errors", "reference-scope disagreement"):
        counts.setdefault(category, 0)
    return {"counts": dict(counts), "rows": mismatch_rows}
