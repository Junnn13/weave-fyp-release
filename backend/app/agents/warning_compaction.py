"""Bounded warning compaction shared by Research and Drafting."""

from __future__ import annotations

import re

_PDF_PAGE_GRAPHIC = re.compile(
    r"^PDF page (\d+) contains image/embedded graphical or annotation content",
    re.IGNORECASE,
)
_PDF_PAGE_EMPTY = re.compile(
    r"^PDF page (\d+) has no embedded text", re.IGNORECASE
)


def compact_warning_messages(warnings: list[str], *, max_unique: int = 30) -> list[str]:
    """Groups repetitive per-page parser notices and bounds other duplicates."""

    graphics: list[int] = []
    empty: list[int] = []
    other: list[str] = []
    seen: set[str] = set()
    for warning in warnings:
        text = warning.strip()
        if not text:
            continue
        graphic = _PDF_PAGE_GRAPHIC.match(text)
        missing = _PDF_PAGE_EMPTY.match(text)
        if graphic:
            graphics.append(int(graphic.group(1)))
        elif missing:
            empty.append(int(missing.group(1)))
        elif text not in seen:
            seen.add(text)
            other.append(text)
    grouped: list[str] = []
    if graphics:
        pages = ", ".join(str(page) for page in sorted(set(graphics))[:12])
        suffix = "" if len(set(graphics)) <= 12 else f" and {len(set(graphics)) - 12} more pages"
        grouped.append(
            f"PDF pages {pages}{suffix} contain image/embedded graphical or annotation "
            "content; only extractable text is available. OCR is not implemented."
        )
    if empty:
        pages = ", ".join(str(page) for page in sorted(set(empty))[:12])
        suffix = "" if len(set(empty)) <= 12 else f" and {len(set(empty)) - 12} more pages"
        grouped.append(f"PDF pages {pages}{suffix} have no embedded text; OCR is unavailable.")
    grouped.extend(other[:max_unique])
    if len(other) > max_unique:
        grouped.append(
            f"{len(other) - max_unique} additional distinct notices remain in the saved task record."
        )
    return grouped
