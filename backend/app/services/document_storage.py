"""Small, single-process local upload store. Files are never publicly served."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import threading
import time
from contextlib import contextmanager

from app.schemas.document import ProvidedFile

from app.document_limits import MAX_DOCUMENT_BYTES as MAX_UPLOAD_BYTES
MAX_STORED_BYTES = 100 * 1024 * 1024
MAX_STORED_FILES = 100
RETENTION_SECONDS = 24 * 60 * 60
UPLOAD_ID = re.compile(r"^[a-f0-9]{32}$")
SCOPE = re.compile(r"^[a-f0-9]{64}$")
MEDIA = {".txt": "text/plain", ".md": "text/markdown", ".csv": "text/csv",
         ".json": "application/json", ".pdf": "application/pdf",
         ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
COOKIE = "weave_upload_scope"


class UploadError(Exception):
    def __init__(self, code: str, message: str, status: int = 422, details: dict | None = None):
        super().__init__(message)
        self.code, self.status = code, status
        self.details = details or {}


def validate_filename(filename: str) -> str:
    if (not filename or len(filename.encode("utf-8")) > 180
        or filename in {".", ".."} or any(c in filename for c in '/\\:')
        or any(ord(c) < 32 or ord(c) == 127 for c in filename)
        or filename != filename.strip() or filename.startswith(".")):
        raise UploadError("invalid_filename", "Use a plain filename without paths or control characters")
    ext = Path(filename).suffix.lower()
    if ext not in MEDIA:
        raise UploadError("unsupported_format", "Supported formats: PDF, DOCX, TXT, MD, CSV, JSON")
    return ext


def validate_content(filename: str, media_type: str | None, raw: bytes) -> str:
    ext = validate_filename(filename)
    if not raw:
        raise UploadError("empty_file", "Empty documents are not accepted")
    if len(raw) > MAX_UPLOAD_BYTES:
        raise UploadError("file_too_large", "This file exceeds the 20 MB upload limit. Choose a smaller file.", 413)
    mime = (media_type or "application/octet-stream").split(";")[0].strip().lower()
    allowed = {MEDIA[ext], "application/octet-stream"}
    if ext in {".md", ".csv", ".json"}:
        allowed.add("text/plain")
    if mime not in allowed:
        raise UploadError("media_mismatch", "The declared media type does not match the filename")
    if ext == ".pdf" and not raw.startswith(b"%PDF-"):
        raise UploadError("invalid_pdf", "The file is not a supported PDF")
    if ext == ".docx" and not raw.startswith(b"PK\x03\x04"):
        raise UploadError("invalid_docx", "The file is not a supported DOCX")
    if ext not in {".pdf", ".docx"}:
        # Preserve the extractors' UTF-8 replacement behaviour, but reject obvious binary disguises.
        if b"\x00" in raw or raw.startswith((b"%PDF-", b"PK\x03\x04", b"MZ", b"\x7fELF")):
            raise UploadError("media_mismatch", "Binary content does not match the text filename")
    return MEDIA[ext]


class DocumentStorage:
    """Private sidecars, descriptor-relative I/O, bounded capacity and TTL.

    One application process is supported. The operator owns the trusted root.
    No client-controlled filename is ever used as a filesystem component.
    """
    def __init__(self, root: str | Path):
        path = Path(root)
        if not path.is_dir() or path.is_symlink() or path.resolve() == Path("/"):
            raise ValueError("Document storage requires a controlled existing directory")
        self.root = path.resolve(strict=True)
        self._lock = threading.RLock()

    @contextmanager
    def directory(self):
        root_fd = fd = None
        try:
            root_fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.mkdir(".weave-uploads", mode=0o700, dir_fd=root_fd)
            except FileExistsError:
                pass
            fd = os.open(".weave-uploads", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root_fd)
            if os.fstat(fd).st_mode & 0o077:
                raise UploadError("unsafe_storage", "Private document storage permissions are required", 503)
            yield fd
        except OSError:
            raise UploadError("storage_unavailable", "Controlled document storage is unavailable", 503) from None
        finally:
            if fd is not None: os.close(fd)
            if root_fd is not None: os.close(root_fd)

    @staticmethod
    def scope_hash(scope: str) -> str:
        if not SCOPE.fullmatch(scope):
            raise UploadError("upload_not_found", "Document is missing, expired or unavailable in this browser scope", 404)
        return hashlib.sha256(scope.encode()).hexdigest()

    @staticmethod
    def public(meta):
        return {k: meta[k] for k in ("id", "filename", "size_bytes", "media_type", "created_at", "expires_at")}

    @staticmethod
    def _read_meta(fd, name):
        descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(descriptor, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise UploadError("unsafe_storage", "Document metadata is unavailable", 503)
            raw = stream.read(4097)
        if len(raw) > 4096:
            raise UploadError("unsafe_storage", "Document metadata is unavailable", 503)
        return json.loads(raw)

    def _inventory(self, fd):
        now = time.time()
        metas = []
        for name in os.listdir(fd):
            # Entries and names are generated only by this store. Never follow a sidecar symlink.
            if not re.fullmatch(r"[a-f0-9]{32}\.(json|bin)", name):
                raise UploadError("unsafe_storage", "Unexpected entry in private document storage", 503)
            try: info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError: continue
            if not stat.S_ISREG(info.st_mode):
                raise UploadError("unsafe_storage", "Non-regular document storage entry rejected", 503)
            if name.endswith(".json"):
                try:
                    meta = self._read_meta(fd, name)
                    if meta["id"] != name[:-5] or not UPLOAD_ID.fullmatch(meta["id"]):
                        raise ValueError()
                    validate_filename(meta["filename"])
                    expired = now >= meta["expires_at"]
                except (ValueError, KeyError, TypeError):
                    raise UploadError("unsafe_storage", "Document metadata is unavailable", 503) from None
                if expired:
                    self._unlink(fd, meta["id"])
                else:
                    metas.append(meta)
        # Remove orphaned payloads from interrupted writes. Active writes hold the same lock.
        live = {m["id"] for m in metas}
        for name in os.listdir(fd):
            if name.endswith(".bin") and name[:-4] not in live:
                os.unlink(name, dir_fd=fd)
        return metas

    @staticmethod
    def _unlink(fd, identifier):
        for suffix in (".json", ".bin"):
            try: os.unlink(identifier + suffix, dir_fd=fd)
            except FileNotFoundError: pass

    def save(self, scope: str, filename: str, media_type: str | None, raw: bytes):
        owner = self.scope_hash(scope)
        actual_type = validate_content(filename, media_type, raw)
        # Validate binary formats using the same bounded parser before committing storage.
        if Path(filename).suffix.lower() in {".pdf", ".docx"}:
            from app.agents.document_binary import extract_binary
            from app.agents.document_extraction import ExtractionFailure
            try: extract_binary(raw, Path(filename).suffix.lower())
            except ExtractionFailure as exc:
                raise UploadError(
                    exc.code,
                    str(exc),
                    503 if exc.code == "extraction_capacity" else 422,
                    exc.details,
                ) from None
        with self._lock, self.directory() as fd:
            metas = self._inventory(fd)
            if len(metas) >= MAX_STORED_FILES or sum(m["size_bytes"] for m in metas) + len(raw) > MAX_STORED_BYTES:
                raise UploadError("storage_full", "Local document capacity reached; delete unused documents", 507)
            identifier = secrets.token_hex(16)
            meta = dict(id=identifier, filename=filename, media_type=actual_type, size_bytes=len(raw),
                        created_at=time.time(), expires_at=time.time() + RETENTION_SECONDS, scope_hash=owner)
            created = []
            try:
                for suffix, content in ((".bin", raw), (".json", json.dumps(meta).encode())):
                    name = identifier + suffix
                    descriptor = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
                    created.append(name)
                    with os.fdopen(descriptor, "wb") as stream:
                        stream.write(content); stream.flush(); os.fsync(stream.fileno())
            except BaseException:
                for name in created: os.unlink(name, dir_fd=fd)
                raise
            return self.public(meta)

    def list(self, scope: str):
        owner = self.scope_hash(scope)
        with self._lock, self.directory() as fd:
            return [self.public(m) for m in self._inventory(fd) if m["scope_hash"] == owner]

    def resolve(self, scope: str, identifiers: list[str]) -> list[ProvidedFile]:
        owner = self.scope_hash(scope)
        with self._lock, self.directory() as fd:
            metas = {m["id"]: m for m in self._inventory(fd)}
            result = []
            for identifier in identifiers:
                meta = metas.get(identifier)
                if not meta or meta["scope_hash"] != owner:
                    raise UploadError("upload_not_found", "Document is missing, expired or unavailable in this browser scope", 404)
                try: info = os.stat(identifier + ".bin", dir_fd=fd, follow_symlinks=False)
                except FileNotFoundError:
                    raise UploadError("upload_not_found", "Stored document is unavailable", 404) from None
                if not stat.S_ISREG(info.st_mode) or info.st_size != meta["size_bytes"]:
                    raise UploadError("unsafe_storage", "Stored document is unavailable", 409)
                result.append(ProvidedFile(id=identifier, filename=meta["filename"],
                    storage_path=f".weave-uploads/{identifier}.bin", media_type=meta["media_type"], size_bytes=info.st_size))
            return result

    def delete(self, scope: str, identifier: str):
        with self._lock:
            self.resolve(scope, [identifier])
            with self.directory() as fd: self._unlink(fd, identifier)

    def cleanup(self):
        with self._lock, self.directory() as fd: self._inventory(fd)

    def read(self,scope,identifier):
        owner=self.scope_hash(scope)
        if not UPLOAD_ID.fullmatch(identifier):raise UploadError('upload_not_found','Document is unavailable',404)
        with self._lock,self.directory() as fd:
            meta=next((m for m in self._inventory(fd) if m['id']==identifier and m['scope_hash']==owner),None)
            if not meta:raise UploadError('upload_not_found','Document is missing, expired or unavailable in this browser scope',404)
            try:
                descriptor=os.open(identifier+'.bin',os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
                with os.fdopen(descriptor,'rb') as stream:
                    if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):raise UploadError('unsafe_storage','Original file is unavailable',409)
                    raw=stream.read(MAX_UPLOAD_BYTES+1)
            except OSError:raise UploadError('upload_not_found','Original file is unavailable',404) from None
            if len(raw)!=meta['size_bytes'] or len(raw)>MAX_UPLOAD_BYTES:raise UploadError('unsafe_storage','Original file size could not be verified',409)
            return self.public(meta),raw

    def preview(self,scope,identifier,*,page=None,offset=0):
        meta,raw=self.read(scope,identifier);extension=Path(meta['filename']).suffix.lower()
        if extension in {'.pdf','.docx'}:
            from app.agents.document_binary import extract_binary
            from app.agents.document_extraction import ExtractionFailure
            try:parsed=extract_binary(raw,extension)
            except ExtractionFailure as exc:raise UploadError(exc.code,str(exc)) from None
            chunks=parsed['chunks'];selected=[c for c in chunks if page is None or c.get('page')==page][offset:offset+5]
            return dict(mode='text',document=meta,chunks=selected,total_chunks=len(chunks),offset=offset,page=page,coverage=parsed['coverage'],warnings=parsed['warnings'],notice='Extracted text preview only; active content is never rendered. Download Word originals for layout; upload PDF for physical page verification.')
        text=raw.decode('utf-8',errors='replace');start=offset*2000
        return dict(mode='text',document=meta,chunks=[{'id':'text','location':f'Characters {start+1}–{min(start+10000,len(text))}','section':'Text preview','page':None,'text':text[start:start+10000]}],total_chunks=(len(text)+1999)//2000,offset=offset,warnings=['Preview is limited to 10,000 characters; download the original for the complete content.'] if len(text)>10000 else [],notice='Plain text only. Markup and scripts are displayed as text, never executed.')
