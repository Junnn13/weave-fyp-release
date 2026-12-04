"""Resource-limited subprocess entry point for untrusted public PDF text."""

from __future__ import annotations

import io
import json
import re
import resource
import sys


MAX_PDF_PAGES = 40
MAX_PDF_TEXT_CHARACTERS = 40_000
MAX_DECLARED_STREAM_BYTES = 2 * 1024 * 1024
MAX_WORKER_MEMORY_BYTES = 384 * 1024 * 1024


def _run() -> dict[str, object]:
    resource.setrlimit(
        resource.RLIMIT_AS, (MAX_WORKER_MEMORY_BYTES, MAX_WORKER_MEMORY_BYTES)
    )
    resource.setrlimit(resource.RLIMIT_CPU, (6, 6))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))

    from pypdf import PdfReader, apply_configuration

    raw = sys.stdin.buffer.read(2 * 1024 * 1024 + 1)
    if len(raw) > 2 * 1024 * 1024 or not raw.startswith(b"%PDF-"):
        return {"error": "pdf_invalid"}

    with apply_configuration(
        maximum_declared_stream_length=MAX_DECLARED_STREAM_BYTES
    ):
        reader = PdfReader(io.BytesIO(raw), strict=True, root_object_recovery_limit=2000)
        if reader.is_encrypted:
            return {"error": "pdf_encrypted"}
        page_count = len(reader.pages)
        parts: list[str] = []
        used = 0
        pages_extracted = 0
        truncated = page_count > MAX_PDF_PAGES
        for index, page in enumerate(reader.pages[:MAX_PDF_PAGES], start=1):
            page_text = re.sub(r"\s+", " ", page.extract_text() or "").strip()
            if not page_text:
                continue
            prefix = f"[Page {index}] "
            remaining = MAX_PDF_TEXT_CHARACTERS - used
            if remaining <= len(prefix):
                truncated = True
                break
            excerpt = page_text[: remaining - len(prefix)]
            parts.append(prefix + excerpt)
            used += len(prefix) + len(excerpt) + 1
            pages_extracted += 1
            if len(excerpt) < len(page_text):
                truncated = True
                break
        if not parts:
            return {"error": "pdf_no_text"}
        return {
            "text": "\n".join(parts),
            "page_count": page_count,
            "pages_extracted": pages_extracted,
            "truncated": truncated,
        }


if __name__ == "__main__":
    try:
        result = _run()
    except Exception:
        result = {"error": "pdf_invalid"}
    sys.stdout.write(json.dumps(result, ensure_ascii=False))
