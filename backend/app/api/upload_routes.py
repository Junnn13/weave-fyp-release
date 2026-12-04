"""Local browser-scoped uploads. Never accept or return filesystem paths."""
import secrets
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, Query
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.dependencies import get_document_storage
from app.services.document_storage import (
    COOKIE, SCOPE, UPLOAD_ID, DocumentStorage, UploadError, MAX_UPLOAD_BYTES,
    MAX_STORED_BYTES, MAX_STORED_FILES, RETENTION_SECONDS,
)
from app.services.task_storage import COOKIE as TASK_COOKIE
from app.agents.document_extraction import MAX_FILES_PER_TASK, SUPPORTED_EXTENSIONS
from app.agents.document_binary import MAX_PDF_PAGES
from app.schemas.document import UploadedDocument

router = APIRouter()


def upload_http_error(exc: UploadError):
    detail = {"code": exc.code, "message": str(exc)}
    detail.update({
        key: value for key, value in exc.details.items()
        if key in {"page_count", "page_limit"} and isinstance(value, int)
    })
    return HTTPException(exc.status, detail=detail)


@router.post("/api/documents", status_code=201, response_model=UploadedDocument,
    openapi_extra={"requestBody":{"required":True,"content":{"multipart/form-data":{"schema":{
        "type":"object","required":["file"],"properties":{"file":{"type":"string","format":"binary"}}
    }}}}})
async def upload_document(request: Request, response: Response,
    store: Annotated[DocumentStorage, Depends(get_document_storage)]):
    scope = request.cookies.get(COOKIE, "")
    if not SCOPE.fullmatch(scope): scope = secrets.token_hex(32)
    try:
        async with request.form(max_files=1, max_fields=0) as form:
            items = form.multi_items()
            if len(items) != 1 or items[0][0] != "file" or not isinstance(items[0][1], UploadFile):
                raise UploadError("invalid_multipart", "Send exactly one document in the file field")
            file = items[0][1]
            raw = bytearray()
            while chunk := await file.read(64 * 1024):
                raw.extend(chunk)
                if len(raw) > MAX_UPLOAD_BYTES:
                    raise UploadError("file_too_large", "This file exceeds the 20 MB upload limit. Choose a smaller file.", 413)
            saved = await run_in_threadpool(store.save, scope, file.filename or "", file.content_type, bytes(raw))
    except UploadError as exc: raise upload_http_error(exc) from None
    except (ValueError, StarletteHTTPException):
        raise HTTPException(422, detail={"code":"invalid_multipart", "message":"Invalid multipart document upload"}) from None
    response.set_cookie(COOKIE, scope, httponly=True, samesite="strict", max_age=86400, path="/")
    response.headers["Cache-Control"] = "no-store"
    return saved


@router.get("/api/documents")
async def list_documents(request: Request,
    store: Annotated[DocumentStorage, Depends(get_document_storage)]):
    scope = request.cookies.get(COOKIE, "")
    if not SCOPE.fullmatch(scope): return {"documents": []}
    try: return {"documents": await run_in_threadpool(store.list, scope)}
    except UploadError as exc: raise upload_http_error(exc) from None


def _document_policy():
    return {
        "supported_formats": sorted(extension.lstrip(".") for extension in SUPPORTED_EXTENSIONS),
        "max_file_bytes": MAX_UPLOAD_BYTES,
        "max_pdf_pages": MAX_PDF_PAGES,
        "max_files_per_task": MAX_FILES_PER_TASK,
        "max_stored_files": MAX_STORED_FILES,
        "max_stored_bytes": MAX_STORED_BYTES,
        "retention_seconds": RETENTION_SECONDS,
        "retention_hours": RETENTION_SECONDS // 3600,
        "expiry_behavior": "Uploaded originals expire and are removed from private storage after the retention period. Saved task evidence and result metadata remain in task history.",
    }


@router.get("/api/documents/library")
async def document_library(request: Request, store: Annotated[DocumentStorage, Depends(get_document_storage)]):
    scope = request.cookies.get(COOKIE, "")
    documents = await run_in_threadpool(store.list, scope) if SCOPE.fullmatch(scope) else []
    task_scope = request.cookies.get(TASK_COOKIE, "")
    task_store = getattr(request.app.state, "task_storage", None)
    usage = {}
    if task_store is not None and task_scope:
        try:
            usage = await run_in_threadpool(task_store.document_usage, task_scope)
        except Exception:
            usage = {}
    for document in documents:
        entry = usage.get(document["id"], {})
        error_codes = entry.get("extraction_error_codes", [])
        if entry.get("extracted"):
            processing_status = "extracted"
        elif error_codes:
            processing_status = "failed"
        else:
            processing_status = "accepted_not_processed"
        document["associated_task_count"] = len(entry.get("task_ids", []))
        document["processing"] = {
            "status": processing_status,
            "extracted": bool(entry.get("extracted")),
            "retrieved": bool(entry.get("retrieved")),
            "cited": bool(entry.get("cited")),
            "extraction_error_codes": error_codes,
        }
    policy = _document_policy()
    policy["current_stored_files"] = len(documents)
    policy["current_stored_bytes"] = sum(document.get("size_bytes", 0) for document in documents)
    return {"documents": documents, "policy": policy}


@router.delete("/api/documents/{upload_id}", status_code=204)
async def delete_document(upload_id: str, request: Request,
    store: Annotated[DocumentStorage, Depends(get_document_storage)]):
    if not UPLOAD_ID.fullmatch(upload_id):
        raise HTTPException(404, detail="Document is unavailable")
    try: await run_in_threadpool(store.delete, request.cookies.get(COOKIE, ""), upload_id)
    except UploadError as exc: raise upload_http_error(exc) from None
    return Response(status_code=204)


@router.get('/api/documents/{upload_id}/download')
def download_original(upload_id:str,request:Request,store:Annotated[DocumentStorage,Depends(get_document_storage)]):
    from urllib.parse import quote
    try:meta,raw=store.read(request.cookies.get(COOKIE,''),upload_id)
    except UploadError as exc:raise upload_http_error(exc) from None
    return Response(raw,media_type=meta['media_type'],headers={'Content-Disposition':"attachment; filename*=UTF-8''"+quote(meta['filename'],safe=''),'Cache-Control':'no-store','X-Content-Type-Options':'nosniff','X-Weave-Response':'application-v1','Content-Security-Policy':"sandbox; default-src 'none'"})


@router.get('/api/documents/{upload_id}/preview')
def preview_original(upload_id:str,request:Request,store:Annotated[DocumentStorage,Depends(get_document_storage)],page:Annotated[int|None,Query(ge=1,le=MAX_PDF_PAGES)]=None,offset:Annotated[int,Query(ge=0,le=1024)]=0):
    try:return store.preview(request.cookies.get(COOKIE,''),upload_id,page=page,offset=offset)
    except UploadError as exc:raise upload_http_error(exc) from None
