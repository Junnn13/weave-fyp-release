"""Read-only research evaluation evidence for the application workspace."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, Response

router = APIRouter(prefix="/api/research")
EVIDENCE_PATH = Path(__file__).resolve().parents[1] / "evaluation" / "evidence" / "research_evaluation_v1.json"


@lru_cache(maxsize=1)
def _evidence():
    data = json.loads(EVIDENCE_PATH.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not data.get("read_only"):
        raise RuntimeError("Research evaluation evidence must be read-only JSON")
    return data


@router.get("/evaluation")
def research_evaluation(response: Response):
    response.headers["Cache-Control"] = "no-store"
    return {
        **_evidence(),
        "source_file": "backend/app/evaluation/evidence/research_evaluation_v1.json",
        "loaded_from_read_only_evidence": True,
    }
