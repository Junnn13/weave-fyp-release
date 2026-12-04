"""Unconfigured TRIBE refinement v0.5 research workspace; no provider imports.

Approvals are hash-bound declarations, not authenticated human identities.
No taxonomy interpretation, model prompt, prediction or rating is generated.
"""
from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import os
from collections import Counter
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field, model_validator

ROOT = Path(__file__).resolve().parents[3]
DIMENSIONS = ("trigger", "recurrence", "information_dependency", "beneficiary", "execution_complexity")
AGENTS = ("document", "research", "drafting")
PROTECTED_HASHES = frozenset({
    "b3fe038e0562687acf21bbe08e57b6ec9053b3daca876e3f8f562bd3b3829f8a",
    "064b500f71617091ecb2075e71283ac1e580df4893e5a693dfc0221c0a76a95f",
    "7720c72c52de70c5b72fe7b88d6dcb04987314c7533d203d4987dd153b8e493b",
    "188ed5a7cf093a0d14f28886671bead3285021f51b969ccbdb5847c2e768550f",
    "944b495f7399eb38b9ec831f36f2b1a70f6ce1e57e992ecd7059c7f3685ddc22",
    "6a49ee0908711c5cd9c3b7ce2a19088cb36b1def1870cd1217da9195bfbd16c4",
    "decc3bbdceee6f0ceca043e8388b58252ecb3536320ed2f150caa4c8d446fed5",
})


def nonblank(value: str) -> str:
    if not value.strip():
        raise ValueError("Blank metadata is not permitted")
    return value  # Preserve provenance verbatim; never remap source labels.


Text = Annotated[str, Field(strict=True, min_length=1), AfterValidator(nonblank)]
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Population = Literal["development", "experimental_test"]


def canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")


def checksum(value) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Approval(Record):
    status: Literal["approved"]
    approved_by_pseudonym: Text
    approved_at: AwareDatetime
    evidence_record: Text
    payload_sha256: Digest


def require_approval(record: Record) -> None:
    payload = record.model_dump(mode="json", exclude={"approval"})
    if record.approval.payload_sha256 != checksum(payload):
        raise ValueError("Approval does not bind this exact payload")


class TaxonomySpec(Record):
    schema_version: Literal["weave-tribe-refinement-v0.5/1"]
    guide_version: Text
    experimental_router_version: Annotated[str, Field(pattern=r"^experimental-tribe-v0\.5-[a-z0-9.-]+$")]
    evaluation_dataset_id: Text
    label_definitions: dict[Text, dict[Text, Text]]
    precedence_rules: list[Text] = Field(min_length=1)
    ambiguity_rules: list[Text] = Field(min_length=1)
    model_adapter: Literal["unconfigured"]
    approval: Approval

    @model_validator(mode="after")
    def valid(self):
        if set(self.label_definitions) != set(DIMENSIONS) or any(
            not definitions for definitions in self.label_definitions.values()
        ):
            raise ValueError("Reviewed definitions for all five dimensions required")
        require_approval(self)
        return self


def validate_route(route: list[str]) -> list[str]:
    if route != [a for a in AGENTS if a in route]:
        raise ValueError("Route must be a unique canonical subset: document, research, drafting")
    return route


class HumanReference(Record):
    route: list[str]
    annotator_pseudonym: Text
    guide_version: Text
    evidence_record: Text
    independence: Literal["declared_independent_of_predictions"]

    @model_validator(mode="after")
    def valid(self):
        validate_route(self.route)
        return self


class Task(Record):
    task_id: Text
    task_text: Text
    population: Population
    original_source: Text
    collection_method: Text
    source_origin_kind: Literal["professional_user", "public_post", "public_benchmark", "constructed", "unknown"]
    wording_origin: Literal["human_origin", "synthetic", "unknown"]
    wording_transformation: Literal["unchanged", "rewritten"]
    origin_evidence_record: Text
    rewrite_parent_id: Text | None = None
    domain: Text
    domain_label_basis: Text
    guide_version: Text
    human_reference: HumanReference | None = None

    @model_validator(mode="after")
    def valid(self):
        if (self.wording_transformation == "rewritten") != (self.rewrite_parent_id is not None):
            raise ValueError("Rewrites require their parent ID; other records must not claim one")
        if self.rewrite_parent_id == self.task_id:
            raise ValueError("A rewrite cannot be its own parent")
        if self.human_reference and self.human_reference.guide_version != self.guide_version:
            raise ValueError("Reference guide version mismatch")
        return self


class Manifest(Record):
    schema_version: Literal["weave-domain-experiment/1"]
    dataset_id: Text
    population: Population
    guide_version: Text
    tasks: list[Task] = Field(min_length=1)
    approval: Approval

    @model_validator(mode="after")
    def valid(self):
        if len({t.task_id for t in self.tasks}) != len(self.tasks):
            raise ValueError("Task IDs must be unique")
        if any(t.population != self.population or t.guide_version != self.guide_version for t in self.tasks):
            raise ValueError("Do not mix populations or annotation guides")
        by_id = {t.task_id: t for t in self.tasks}
        for task in self.tasks:
            seen, current = set(), task
            while current.rewrite_parent_id in by_id:
                if current.task_id in seen:
                    raise ValueError("Cyclic rewrite lineage")
                seen.add(current.task_id)
                parent = by_id[current.rewrite_parent_id]
                if (current.original_source, current.source_origin_kind, current.wording_origin) != (
                    parent.original_source, parent.source_origin_kind, parent.wording_origin
                ):
                    raise ValueError("Rewrite must preserve known parent source and origin lineage")
                current = parent
        require_approval(self)
        return self


def bind(spec: TaxonomySpec, manifest: Manifest) -> tuple[str, str]:
    # Revalidation catches mutation of nested lists/dicts even though models are frozen.
    spec = TaxonomySpec.model_validate_json(spec.model_dump_json())
    manifest = Manifest.model_validate_json(manifest.model_dump_json())
    if spec.evaluation_dataset_id != manifest.dataset_id or spec.guide_version != manifest.guide_version:
        raise ValueError("Taxonomy dataset/guide binding mismatch")
    return checksum(spec.model_dump(mode="json")), checksum(manifest.model_dump(mode="json"))


class Rating(Record):
    status: Literal["labelled", "uncertain", "missing"]
    label: Text | None
    note: str = ""
    event_evidence: str = ""

    @model_validator(mode="after")
    def valid(self):
        if (self.status == "labelled") != (self.label is not None):
            raise ValueError("Only labelled ratings have a category; uncertainty/missing stays explicit")
        return self


class ItemRating(Record):
    task_id: Text
    task_sha256: Digest
    ratings: dict[Text, Rating]


class Submission(Record):
    assignment_sha256: Digest
    annotator_pseudonym: Text
    round_id: Text
    guide_version: Text
    spec_sha256: Digest
    manifest_sha256: Digest
    submitted_at: AwareDatetime
    items: list[ItemRating]


def assignment(spec: TaxonomySpec, manifest: Manifest, annotator: str, round_id: str) -> dict:
    spec_hash, manifest_hash = bind(spec, manifest)
    nonblank(annotator); nonblank(round_id)
    # No reference labels, other annotators, model answers, or provenance free text.
    payload = {"annotator_pseudonym": annotator, "round_id": round_id,
               "guide_version": spec.guide_version, "spec_sha256": spec_hash,
               "manifest_sha256": manifest_hash,
               "tasks": [{"task_id": t.task_id, "task_text": t.task_text,
                          "task_sha256": checksum({"task_id": t.task_id, "task_text": t.task_text})}
                         for t in sorted(manifest.tasks, key=lambda t: t.task_id)],
               "label_definitions": spec.label_definitions,
               "precedence_rules": spec.precedence_rules, "ambiguity_rules": spec.ambiguity_rules}
    return {**payload, "assignment_sha256": checksum(payload)}


def submission_template(packet: dict) -> dict:
    """Blank missing entries are a worksheet, never submitted human ratings."""
    return {k: packet[k] for k in ("assignment_sha256", "annotator_pseudonym", "round_id",
                                   "guide_version", "spec_sha256", "manifest_sha256")} | {
        "submitted_at": None, "items": [
            {"task_id": t["task_id"], "task_sha256": t["task_sha256"], "ratings": {
                dim: {"status": "missing", "label": None, "note": "", "event_evidence": ""}
                for dim in DIMENSIONS}} for t in packet["tasks"]]}


def validate_submission(spec: TaxonomySpec, manifest: Manifest, record: Submission) -> None:
    record = Submission.model_validate_json(record.model_dump_json())
    packet = assignment(spec, manifest, record.annotator_pseudonym, record.round_id)
    if record.submitted_at < max(spec.approval.approved_at, manifest.approval.approved_at):
        raise ValueError("Submission predates input approvals")
    for key in ("assignment_sha256", "guide_version", "spec_sha256", "manifest_sha256"):
        if getattr(record, key) != packet[key]:
            raise ValueError("Submission assignment or version mismatch")
    expected = {t["task_id"]: t["task_sha256"] for t in packet["tasks"]}
    if len(record.items) != len(expected) or {i.task_id for i in record.items} != set(expected):
        raise ValueError("Each assigned immutable task ID must occur exactly once")
    for item in record.items:
        if item.task_sha256 != expected[item.task_id] or set(item.ratings) != set(DIMENSIONS):
            raise ValueError("Task hash or dimension mismatch")
        for dim, rating in item.ratings.items():
            if rating.label is not None and rating.label not in spec.label_definitions[dim]:
                raise ValueError("Rating outside the approved guide")


def anonymized_ratings(spec: TaxonomySpec, manifest: Manifest, submissions: list[Submission], key: bytes) -> str:
    if len(key) < 32:
        raise ValueError("Use an owner-managed anonymization key of at least 32 bytes")
    seen, rows = set(), []
    for sub in submissions:
        validate_submission(spec, manifest, sub)
        identity = (sub.round_id, sub.annotator_pseudonym)
        if identity in seen:
            raise ValueError("Duplicate annotator/round; no silent revision selection")
        seen.add(identity)
        alias = hmac.new(key, sub.annotator_pseudonym.encode(), hashlib.sha256).hexdigest()[:24]
        for item in sorted(sub.items, key=lambda i: i.task_id):
            for dim in DIMENSIONS:
                r = item.ratings[dim]
                rows.append({"dataset_id": manifest.dataset_id, "task_id": item.task_id,
                             "task_sha256": item.task_sha256, "annotator_id": alias,
                             "round_id": sub.round_id, "guide_version": sub.guide_version,
                             "spec_sha256": sub.spec_sha256, "manifest_sha256": sub.manifest_sha256,
                             "dimension": dim, "status": r.status, "label": r.label or ""})
    if not rows:
        raise ValueError("No genuine submitted records supplied")
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(sorted(rows, key=lambda r: (r["round_id"], r["annotator_id"], r["task_id"], r["dimension"])))
    return stream.getvalue()


class Prediction(Record):
    task_id: Text
    status: Literal["success", "error", "missing"]
    route: list[str] | None
    error: Text | None

    @model_validator(mode="after")
    def valid(self):
        if self.status == "success":
            if self.route is None or self.error is not None:
                raise ValueError("Success requires a route and no error")
            validate_route(self.route)
        elif self.route is not None or self.error is None:
            raise ValueError("Failed/missing predictions require error detail and no route")
        return self


class PredictionBatch(Record):
    schema_version: Literal["weave-experimental-predictions/1"]
    spec_sha256: Digest
    manifest_sha256: Digest
    experimental_router_version: Text
    producer_pseudonym: Text
    method: Literal["offline_ingest", "synthetic_mock"]
    predicted_at: AwareDatetime
    predictions: list[Prediction]


def _metrics(tasks: list[Task], predictions: dict[str, Prediction]) -> dict:
    counts = {a: Counter(tp=0, fp=0, fn=0) for a in AGENTS}
    exact = complete = errors = missing = 0
    for task in tasks:
        pred = predictions.get(task.task_id)
        success = pred is not None and pred.status == "success"
        complete += int(success)
        errors += int(pred is not None and pred.status == "error")
        missing += int(pred is None or pred.status == "missing")
        reference = task.human_reference.route
        exact += int(success and pred.route == reference)
        # Missing/error predictions cannot match even an empty reference route.
        selected = pred.route if success else []
        for agent in AGENTS:
            counts[agent]["tp"] += int(agent in selected and agent in reference)
            counts[agent]["fp"] += int(agent in selected and agent not in reference)
            counts[agent]["fn"] += int(agent not in selected and agent in reference)

    def scores(c):
        tp, fp, fn = c["tp"], c["fp"], c["fn"]
        return {**c, "predicted_positive": tp + fp, "reference_positive": tp + fn,
                "precision": tp / (tp + fp) if tp + fp else None,
                "recall": tp / (tp + fn) if tp + fn else None,
                "f1": 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else None}

    return {"n": len(tasks), "successful_predictions": complete, "errors": errors, "missing": missing,
            "exact_correct": exact, "exact_accuracy_all_tasks": exact / len(tasks),
            "exact_accuracy_successful_predictions": exact / complete if complete else None,
            "per_agent": {a: scores(c) for a, c in counts.items()},
            "micro": scores(Counter({k: sum(c[k] for c in counts.values()) for k in ("tp", "fp", "fn")})),
            "small_group_n_lt_5": len(tasks) < 5}


def evaluate(spec: TaxonomySpec, manifest: Manifest, batch: PredictionBatch, evaluated_at: AwareDatetime) -> dict:
    batch = PredictionBatch.model_validate_json(batch.model_dump_json())
    spec_hash, manifest_hash = bind(spec, manifest)
    if (batch.spec_sha256, batch.manifest_sha256, batch.experimental_router_version) != (
        spec_hash, manifest_hash, spec.experimental_router_version
    ):
        raise ValueError("Prediction batch version or input binding mismatch")
    if evaluated_at.tzinfo is None or evaluated_at < batch.predicted_at:
        raise ValueError("Evaluation needs an aware date at/after prediction time")
    if batch.predicted_at < max(spec.approval.approved_at, manifest.approval.approved_at):
        raise ValueError("Predictions predate input approvals")
    if any(t.human_reference is None for t in manifest.tasks):
        raise ValueError("Independent human reference records required for evaluation")
    if any(t.human_reference.annotator_pseudonym == batch.producer_pseudonym for t in manifest.tasks):
        raise ValueError("Reference annotator must differ from prediction producer")
    if batch.method == "synthetic_mock" and any(
        t.source_origin_kind != "constructed" or t.wording_origin != "synthetic" for t in manifest.tasks
    ):
        raise ValueError("Mock predictions are restricted to synthetic fixtures")
    predictions = {p.task_id: p for p in batch.predictions}
    if len(predictions) != len(batch.predictions) or not set(predictions) <= {t.task_id for t in manifest.tasks}:
        raise ValueError("Duplicate or unassigned prediction IDs")
    tasks = sorted(manifest.tasks, key=lambda t: t.task_id)
    def groups(field):
        return {value: _metrics([t for t in tasks if getattr(t, field) == value], predictions)
                for value in sorted({getattr(t, field) for t in tasks})}
    return {"dataset_id": manifest.dataset_id, "population": manifest.population,
            "guide_version": spec.guide_version, "experimental_router_version": spec.experimental_router_version,
            "spec_sha256": spec_hash, "manifest_sha256": manifest_hash,
            "prediction_batch_sha256": checksum(batch.model_dump(mode="json")),
            "evaluated_at": evaluated_at.isoformat(), "prediction_method": batch.method,
            "metric_policy": "All tasks in denominator; error/missing predictions cause reference-positive FN; no TN imputation.",
            "reference_status": ("synthetic fixture references; no human observations" if batch.method == "synthetic_mock"
                                 else "human independence declared by supplied records; not authenticated by software"),
            "overall": _metrics(tasks, predictions), "by_source": groups("original_source"),
            "by_domain": groups("domain"), "by_wording_origin": groups("wording_origin"),
            "by_wording_transformation": groups("wording_transformation"),
            "by_source_origin_kind": groups("source_origin_kind"),
            "rewrite_counts": {"rewritten_tasks": sum(t.wording_transformation == "rewritten" for t in tasks),
                               "parents_in_same_manifest": sum(t.rewrite_parent_id in {x.task_id for x in tasks} for t in tasks)},
            "reference_route_counts": {
                " -> ".join(route) or "empty": sum(t.human_reference.route == route for t in tasks)
                for route in ([a for i, a in enumerate(AGENTS) if mask & (1 << i)] for mask in range(8))},
            "records": [{"task": t.model_dump(mode="json", exclude={"task_text"}),
                         "prediction": predictions[t.task_id].model_dump(mode="json") if t.task_id in predictions
                         else {"task_id": t.task_id, "status": "missing", "route": None, "error": "No prediction supplied"}}
                        for t in tasks]}


def read_workspace(path: Path, workspace: Path) -> bytes:
    """Resolve symlinks and reject protected locations/names before any read."""
    path, workspace = path.resolve(), workspace.resolve()
    if not ((workspace.is_relative_to(Path("/tmp")) and workspace != Path("/tmp")) or
            (workspace.is_relative_to(ROOT / "research_workspaces") and workspace != ROOT / "research_workspaces")):
        raise ValueError("Use a dedicated workspace below /tmp or research_workspaces")
    if not path.is_relative_to(workspace) or path == workspace:
        raise ValueError("Input escapes the dedicated research workspace")
    if any(token in str(path).lower() for token in ("benchmark", "atlas_import", "naturalized_development", "source_register")):
        raise ValueError("Protected/mixed-role filename refused before reading")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() in PROTECTED_HASHES:
        raise ValueError("Protected input checksum refused before parsing")
    return raw


def _unique_pairs(pairs):
    result = {}
    for k, v in pairs:
        if k in result:
            raise ValueError("Duplicate JSON key")
        result[k] = v
    return result


def load_workspace(path: Path, workspace: Path, model):
    if path.suffix != ".json":
        raise ValueError("Only explicit JSON inputs accepted")
    raw = read_workspace(path, workspace)
    return decode_json(raw, model)


def decode_json(raw: bytes, model):
    payload = json.loads(raw, object_pairs_hook=_unique_pairs)
    return model.model_validate(payload)


def write_bundle(output: Path, workspace: Path, files: dict[str, bytes]) -> None:
    output, workspace = output.resolve(), workspace.resolve()
    # Validate root using a non-existent descendant without opening any input.
    if not ((workspace.is_relative_to(Path("/tmp")) and workspace != Path("/tmp")) or
            (workspace.is_relative_to(ROOT / "research_workspaces") and workspace != ROOT / "research_workspaces")):
        raise ValueError("Invalid workspace")
    if not output.is_relative_to(workspace) or output == workspace:
        raise ValueError("Output escapes workspace")
    if any(Path(name).name != name for name in files):
        raise ValueError("Bundle names must be simple filenames")
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    for name, raw in files.items():
        fd = os.open(output / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
