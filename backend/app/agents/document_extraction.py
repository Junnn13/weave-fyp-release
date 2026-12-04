"""Safe, deterministic extractors for provided Document inputs."""

from __future__ import annotations

import csv
import json
import os
import stat
from dataclasses import dataclass, field
from io import StringIO
from pathlib import Path
from typing import Any

from app.schemas.document import DocumentSource, ProvidedFile


MAX_FILES_PER_TASK = 20
from app.document_limits import MAX_DOCUMENT_BYTES as MAX_FILE_SIZE_BYTES
MAX_INLINE_SIZE_BYTES = 5 * 1024 * 1024
MAX_EXTRACTED_CHARACTERS = 200_000
MAX_RECORDS_PER_SOURCE = 10_000
SUPPORTED_EXTENSIONS = frozenset({".txt", ".md", ".csv", ".json", ".pdf", ".docx"})


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"non-standard numeric constant {value}")


class ExtractionFailure(Exception):
    """An expected, source-local extraction failure."""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.details = details or {}


@dataclass
class Extraction:
    source: DocumentSource
    warnings: list[str] = field(default_factory=list)


def _truncate_text(text: str, source_id: str) -> tuple[str, bool, list[str]]:
    if len(text) <= MAX_EXTRACTED_CHARACTERS:
        return text, False, []
    warning = (
        f"Source {source_id!r} text was truncated to "
        f"{MAX_EXTRACTED_CHARACTERS} characters"
    )
    return text[:MAX_EXTRACTED_CHARACTERS], True, [warning]


def extract_inline(source_id: str, value: Any) -> Extraction:
    """Render supplied JSON-like data without interpreting its content."""

    if isinstance(value, str):
        if not value:
            raise ExtractionFailure("empty_input", "Inline text is empty")
        encoded_size = len(value.encode("utf-8"))
        if encoded_size > MAX_INLINE_SIZE_BYTES:
            raise ExtractionFailure(
                "size_limit_exceeded",
                f"Inline input exceeds the {MAX_INLINE_SIZE_BYTES}-byte limit",
            )
        text, truncated, warnings = _truncate_text(value, source_id)
        return Extraction(
            source=DocumentSource(
                id=source_id,
                kind="inline",
                format="text",
                size_bytes=encoded_size,
                extracted_text=text,
                truncated=truncated,
            ),
            warnings=warnings,
        )
    try:
        rendered = json.dumps(
            value, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False
        )
    except (TypeError, ValueError) as exc:
        raise ExtractionFailure(
            "invalid_inline_data", f"Inline value is not JSON-like: {exc}"
        ) from exc

    encoded_size = len(rendered.encode("utf-8"))
    if encoded_size > MAX_INLINE_SIZE_BYTES:
        raise ExtractionFailure(
            "size_limit_exceeded",
            f"Inline input exceeds the {MAX_INLINE_SIZE_BYTES}-byte limit",
        )

    warnings: list[str] = []
    truncated_records = False
    structured = value
    if isinstance(value, list) and len(value) > MAX_RECORDS_PER_SOURCE:
        structured = value[:MAX_RECORDS_PER_SOURCE]
        truncated_records = True
        warnings.append(
            f"Source {source_id!r} records were truncated to "
            f"{MAX_RECORDS_PER_SOURCE} items"
        )
        rendered = json.dumps(
            structured, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False
        )

    text, truncated_text, text_warnings = _truncate_text(rendered, source_id)
    warnings.extend(text_warnings)
    return Extraction(
        source=DocumentSource(
            id=source_id,
            kind="inline",
            format="json",
            size_bytes=encoded_size,
            extracted_text=text,
            structured_records=structured,
            truncated=truncated_records or truncated_text,
        ),
        warnings=warnings,
    )


class LocalFileExtractor:
    """Read supported files strictly beneath one controlled local root."""

    def __init__(self, allowed_root: str | Path) -> None:
        root = Path(allowed_root)
        if not root.is_dir():
            raise ValueError("Document allowed_root must be an existing directory")
        self.allowed_root = root.resolve(strict=True)

    def extract(self, provided: ProvidedFile) -> Extraction:
        extension = Path(provided.filename).suffix.lower()
        if extension not in SUPPORTED_EXTENSIONS:
            raise ExtractionFailure(
                "unsupported_format",
                f"Unsupported file format {extension or '<none>'!r}; supported formats: "
                + ", ".join(sorted(SUPPORTED_EXTENSIONS)),
            )

        path = self._resolve(provided.storage_path)
        try:
            file_stat = path.stat()
        except FileNotFoundError as exc:
            raise ExtractionFailure("missing_file", "Provided file does not exist") from exc
        except OSError as exc:
            raise ExtractionFailure("file_access_error", "Cannot inspect controlled document") from exc
        if not stat.S_ISREG(file_stat.st_mode):
            raise ExtractionFailure("not_a_file", "Provided path is not a regular file")
        if file_stat.st_size == 0:
            raise ExtractionFailure("empty_file", "Provided file is empty")
        if file_stat.st_size > MAX_FILE_SIZE_BYTES:
            raise ExtractionFailure(
                "size_limit_exceeded",
                f"File exceeds the {MAX_FILE_SIZE_BYTES}-byte limit",
            )

        raw = self._read_contained(provided.storage_path)
        if not raw:
            raise ExtractionFailure("empty_file", "Provided file is empty")
        if len(raw) > MAX_FILE_SIZE_BYTES:
            raise ExtractionFailure(
                "size_limit_exceeded",
                f"File exceeds the {MAX_FILE_SIZE_BYTES}-byte limit",
            )
        warnings: list[str] = []
        if provided.size_bytes is not None and provided.size_bytes != len(raw):
            warnings.append(
                f"Source {provided.id!r} declared size {provided.size_bytes} bytes "
                f"but stored file size is {len(raw)} bytes"
            )

        if extension in {".pdf", ".docx"}:
            from app.agents.document_binary import extract_binary
            parsed = extract_binary(raw, extension)
            return Extraction(source=DocumentSource(
                id=provided.id, kind="file", format=extension[1:], filename=provided.filename,
                media_type=provided.media_type, size_bytes=len(raw),
                extracted_text=parsed["text"], truncated=parsed["truncated"],
                chunks=parsed.get("chunks",[]),coverage=parsed.get("coverage",{}),
            ), warnings=[*warnings, *parsed["warnings"]])

        text, decode_warning = self._decode_utf8(raw, provided.id)
        if decode_warning:
            warnings.append(decode_warning)

        if extension in {".txt", ".md"}:
            extracted_text, truncated, limit_warnings = _truncate_text(text, provided.id)
            warnings.extend(limit_warnings)
            source = DocumentSource(
                id=provided.id,
                kind="file",
                format=extension[1:],
                filename=provided.filename,
                media_type=provided.media_type,
                size_bytes=len(raw),
                extracted_text=extracted_text,
                truncated=truncated,
            )
        elif extension == ".csv":
            source, limit_warnings = self._extract_csv(provided, text, len(raw))
            warnings.extend(limit_warnings)
        else:
            source, limit_warnings = self._extract_json(provided, text, len(raw))
            warnings.extend(limit_warnings)
        return Extraction(source=source, warnings=warnings)

    def _resolve(self, storage_path: str) -> Path:
        candidate = self.allowed_root.joinpath(*storage_path.split("/"))
        try:
            # strict=False still resolves existing symlink components while
            # allowing a missing final path to become a source-local error.
            resolved = candidate.resolve(strict=False)
        except (OSError, RuntimeError) as exc:
            raise ExtractionFailure("file_access_error", "Cannot resolve controlled document") from exc
        try:
            resolved.relative_to(self.allowed_root)
        except ValueError as exc:
            raise ExtractionFailure(
                "path_outside_allowed_root",
                "Provided file path is outside the allowed upload root",
            ) from exc
        return resolved

    def _read_contained(self, storage_path: str) -> bytes:
        # Walk descriptor-relative components: reject intermediate and final symlinks,
        # including swaps between the containment check and open.
        descriptors = []
        try:
            descriptor = os.open(self.allowed_root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            descriptors.append(descriptor)
            parts = storage_path.split("/")
            for part in parts[:-1]:
                descriptor = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor)
                descriptors.append(descriptor)
            leaf = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=descriptor)
            with os.fdopen(leaf, "rb") as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    raise ExtractionFailure("not_a_file", "Provided path is not a regular file")
                return stream.read(MAX_FILE_SIZE_BYTES + 1)
        except OSError as exc:
            raise ExtractionFailure("file_access_error", "Cannot read controlled document") from exc
        finally:
            for descriptor in reversed(descriptors): os.close(descriptor)

    @staticmethod
    def _decode_utf8(raw: bytes, source_id: str) -> tuple[str, str | None]:
        try:
            return raw.decode("utf-8-sig"), None
        except UnicodeDecodeError:
            return (
                raw.decode("utf-8-sig", errors="replace"),
                f"Source {source_id!r} contained invalid UTF-8; invalid bytes were replaced",
            )

    @staticmethod
    def _extract_csv(
        provided: ProvidedFile, text: str, size_bytes: int
    ) -> tuple[DocumentSource, list[str]]:
        try:
            reader = csv.DictReader(StringIO(text, newline=""), strict=True)
            if reader.fieldnames is None:
                raise ExtractionFailure("malformed_csv", "CSV has no header row")
            columns = list(reader.fieldnames)
            rows = []
            truncated_records = False
            for row_number, row in enumerate(reader, start=1):
                if row_number > MAX_RECORDS_PER_SOURCE:
                    truncated_records = True
                    break
                rows.append(dict(row))
        except csv.Error as exc:
            raise ExtractionFailure("malformed_csv", f"Malformed CSV: {exc}") from exc

        extracted_text, truncated_text, warnings = _truncate_text(text, provided.id)
        if truncated_records:
            warnings.append(
                f"Source {provided.id!r} records were truncated to "
                f"{MAX_RECORDS_PER_SOURCE} rows"
            )
        return (
            DocumentSource(
                id=provided.id,
                kind="file",
                format="csv",
                filename=provided.filename,
                media_type=provided.media_type,
                size_bytes=size_bytes,
                extracted_text=extracted_text,
                structured_records={"columns": columns, "rows": rows},
                truncated=truncated_text or truncated_records,
            ),
            warnings,
        )
    @staticmethod
    def _extract_json(
        provided: ProvidedFile, text: str, size_bytes: int
    ) -> tuple[DocumentSource, list[str]]:
        try:
            data = json.loads(
                text,
                parse_constant=_reject_json_constant,
            )
        except (json.JSONDecodeError, ValueError) as exc:
            if isinstance(exc, json.JSONDecodeError):
                location = f" at line {exc.lineno}, column {exc.colno}"
            else:
                location = f": {exc}"
            raise ExtractionFailure(
                "malformed_json",
                f"Malformed JSON{location}",
            ) from exc

        warnings: list[str] = []
        truncated_records = False
        structured = data
        if isinstance(data, list) and len(data) > MAX_RECORDS_PER_SOURCE:
            structured = data[:MAX_RECORDS_PER_SOURCE]
            truncated_records = True
            warnings.append(
                f"Source {provided.id!r} records were truncated to "
                f"{MAX_RECORDS_PER_SOURCE} items"
            )
        rendered = json.dumps(structured, ensure_ascii=False, indent=2, sort_keys=True)
        extracted_text, truncated_text, text_warnings = _truncate_text(
            rendered, provided.id
        )
        warnings.extend(text_warnings)
        return (
            DocumentSource(
                id=provided.id,
                kind="file",
                format="json",
                filename=provided.filename,
                media_type=provided.media_type,
                size_bytes=size_bytes,
                extracted_text=extracted_text,
                structured_records=structured,
                truncated=truncated_records or truncated_text,
            ),
            warnings,
        )
