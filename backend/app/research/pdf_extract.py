"""Bounded extraction adapter for already-fetched public PDFs."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from app.research.fetch import FetchError


PDF_WORKER_TIMEOUT_SECONDS = 10
_WORKER = Path(__file__).with_name("pdf_extract_worker.py")


def extract_pdf_text(raw: bytes) -> dict[str, object]:
    """Return bounded page-labelled text; never expose parser output on failure."""

    try:
        completed = subprocess.run(
            [sys.executable, "-I", str(_WORKER)],
            input=raw,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            cwd="/",
            env={"PATH": os.defpath, "PYTHONIOENCODING": "utf-8"},
            timeout=PDF_WORKER_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise FetchError("pdf_timeout", "PDF extraction exceeded its time limit") from exc
    except OSError as exc:
        raise FetchError("pdf_parser_unavailable", "PDF parser could not start") from exc
    if completed.returncode != 0:
        raise FetchError("pdf_resource_limit", "PDF extraction exceeded a resource limit")
    try:
        result = json.loads(completed.stdout)
    except (ValueError, UnicodeDecodeError) as exc:
        raise FetchError("pdf_invalid", "PDF parser returned no usable result") from exc
    if not isinstance(result, dict):
        raise FetchError("pdf_invalid", "PDF parser returned no usable result")
    error = result.get("error")
    if error in {"pdf_invalid", "pdf_encrypted", "pdf_no_text"}:
        raise FetchError(str(error), "PDF has no safely extractable public text")
    text = result.get("text")
    page_count = result.get("page_count")
    pages_extracted = result.get("pages_extracted")
    truncated = result.get("truncated")
    if (
        not isinstance(text, str)
        or not text
        or len(text) > 40_000
        or not isinstance(page_count, int)
        or not isinstance(pages_extracted, int)
        or not isinstance(truncated, bool)
        or page_count < pages_extracted
        or pages_extracted < 1
    ):
        raise FetchError("pdf_invalid", "PDF parser returned invalid bounded text")
    return result
