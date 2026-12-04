"""Persistent synchronous execution and browser-scoped operational history."""
import asyncio
import logging
import secrets
from datetime import date, datetime, time as daytime, timezone, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from app.api.dependencies import get_document_storage, get_execution_service, get_workflow_runtime
from app.api.routes import execute_task
from app.schemas.task import TaskRequest
from app.services.document_storage import COOKIE as UPLOAD_COOKIE, SCOPE as UPLOAD_SCOPE, UploadError
from app.services.task_storage import COOKIE, SCOPE, IDENTIFIER, TaskStorage
from app.services.workflow_runtime import WorkflowRuntime

router = APIRouter(prefix='/api/tasks')
Status = Literal['pending','running','completed','failed','needs_review']


def get_store(request: Request) -> TaskStorage:
    return request.app.state.task_storage


def scope_for(request, response):
    scope = request.cookies.get(COOKIE, '')
    if not SCOPE.fullmatch(scope):
        scope = secrets.token_hex(32)
        response.set_cookie(COOKIE, scope, httponly=True, samesite='strict', max_age=365*86400, path='/')
    response.headers['Cache-Control'] = 'no-store'
    return scope


def checked_id(identifier):
    if not IDENTIFIER.fullmatch(identifier): raise HTTPException(404, 'Task is unavailable')
    return identifier


@router.get('/analytics')
def analytics(request:Request,response:Response,store:Annotated[TaskStorage,Depends(get_store)],since:date|None=None,until:date|None=None):
    if since and until and since>until:raise HTTPException(422,'Date range is reversed')
    timestamp=lambda value:datetime.combine(value,daytime.min,tzinfo=timezone.utc).timestamp() if value else None
    return store.analytics(scope_for(request,response),since=timestamp(since),until=timestamp(until+timedelta(days=1)) if until else None)


@router.get('/summary')
def summary(request: Request, response: Response, store: Annotated[TaskStorage, Depends(get_store)]):
    return store.summary(scope_for(request,response))


@router.get('')
def history(request: Request, response: Response, store: Annotated[TaskStorage, Depends(get_store)],
            page: Annotated[int, Query(ge=1)] = 1, page_size: Annotated[int, Query(ge=1,le=100)] = 20,
            search: Annotated[str, Query(max_length=500)] = '', status: Status | None = None,
            since: date | None = None, until: date | None = None, outcome:Literal['completed','partial','unable_to_answer','failed','unverified']|None=None):
    if since and until and since > until: raise HTTPException(422,'Date range is reversed')
    timestamp = lambda d: datetime.combine(d,daytime.min,tzinfo=timezone.utc).timestamp() if d else None
    return store.list(scope_for(request,response),page=page,page_size=page_size,search=search,status=status,outcome=outcome,
        since=timestamp(since),until=timestamp(until+timedelta(days=1)) if until else None)


@router.get('/intelligence')
def intelligence(request: Request, response: Response, store: Annotated[TaskStorage, Depends(get_store)],
                 since: date | None = None, until: date | None = None):
    if since and until and since > until:
        raise HTTPException(422, 'Date range is reversed')
    timestamp = lambda value: datetime.combine(value, daytime.min, tzinfo=timezone.utc).timestamp() if value else None
    scope = scope_for(request, response)
    current_documents = []
    upload_scope = request.cookies.get(UPLOAD_COOKIE, '')
    if UPLOAD_SCOPE.fullmatch(upload_scope):
        try:
            current_documents = get_document_storage().list(upload_scope)
        except (UploadError, RuntimeError):
            current_documents = []
    since_ts = timestamp(since)
    until_ts = timestamp(until + timedelta(days=1)) if until else None
    if since_ts is not None or until_ts is not None:
        current_documents = [item for item in current_documents if (since_ts is None or item.get('created_at', 0) >= since_ts) and (until_ts is None or item.get('created_at', 0) < until_ts)]
    return store.intelligence(scope, since=since_ts, until=until_ts, current_documents=current_documents)

@router.get('/{task_id}')
def detail(task_id: str, request: Request, response: Response, store: Annotated[TaskStorage, Depends(get_store)]):
    record = store.get(scope_for(request,response),checked_id(task_id))
    if not record: raise HTTPException(404,'Task is unavailable')
    available = set()
    upload_scope = request.cookies.get(UPLOAD_COOKIE,'')
    if record['attachments'] and UPLOAD_SCOPE.fullmatch(upload_scope):
        try: available = {d['id'] for d in get_document_storage().list(upload_scope)}
        except (UploadError, RuntimeError): pass
    sources={}
    for agent in (record.get('result') or {}).get('agent_results',[]):
        if agent.get('agent')=='document':
            import json
            try:sources={s['id']:s for s in json.loads(agent.get('output') or '{}').get('sources',[])}
            except (ValueError,TypeError,KeyError):pass
    for attachment in record['attachments']:
        attachment['available']=attachment['id'] in available
        source=sources.get(attachment['id']);coverage=(source or {}).get('coverage',{})
        attachment['used']=source is not None
        attachment['coverage']=coverage
        attachment['examination']='fully_examined' if coverage.get('fully_examined') else 'partially_examined' if source else 'unavailable'
        attachment['availability']='available' if attachment['available'] else 'expired' if attachment.get('expires_at',0)<=__import__('time').time() else 'unavailable'

    return record


class ReviewRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    status: Literal['reviewed','revision_required']
    note: str = Field(default='',max_length=2000)


@router.patch('/{task_id}/review')
def review(task_id: str, body: ReviewRequest, request: Request, response: Response,
           store: Annotated[TaskStorage, Depends(get_store)]):
    outcome = store.review(scope_for(request,response),checked_id(task_id),body.status,body.note.strip())
    if outcome == 'missing': raise HTTPException(404,'Task is unavailable')
    if outcome == 'conflict': raise HTTPException(409,'Only finished, reviewable executions can be reviewed')
    return detail(task_id,request,response,store)


class TaskSubmission(TaskRequest):
    output_format: Literal['auto','docx','xlsx','pptx','pdf','email'] = 'auto'


@router.post('')
async def submit(body: TaskSubmission, request: Request, response: Response,
                 store: Annotated[TaskStorage, Depends(get_store)],
                 runtime: Annotated[WorkflowRuntime, Depends(get_workflow_runtime)]):
    from app.artifacts.content import infer_format, ArtifactError
    try: output_format = infer_format(body.task_text,body.output_format)
    except ArtifactError as exc: raise HTTPException(422,{'code':exc.code,'message':str(exc)}) from None
    body = TaskRequest.model_validate(body.model_dump(exclude={'output_format'}))
    scope = scope_for(request,response)
    # Association remains under the P1 upload browser capability; never persist resolved paths.
    attachments = []
    if body.upload_ids:
        try:
            storage = get_document_storage()
            await run_in_threadpool(storage.resolve,request.cookies.get(UPLOAD_COOKIE,''),body.upload_ids)
            attachments = [m for m in await run_in_threadpool(storage.list,request.cookies.get(UPLOAD_COOKIE,'')) if m['id'] in body.upload_ids]
        except UploadError as exc:
            from app.api.upload_routes import upload_http_error
            raise upload_http_error(exc) from None
    identifier = await run_in_threadpool(store.create,scope,body.task_text,attachments)
    body = body.model_copy(update={'task_id':identifier})

    class RecordingService:
        def execute_task(self, validated):
            if not store.running(identifier): raise RuntimeError('Task no longer pending')
            try:
                overrides = request.app.dependency_overrides
                service = overrides.get(get_execution_service,get_execution_service)()
                result = service.execute_task(validated)
                store.finish(identifier,result)
                if result.orchestration_status == 'success':
                    try:
                        request.app.state.artifacts.generate(scope,store.get(scope,identifier),output_format)
                        store.delivery(identifier)
                    except ArtifactError as exc: store.delivery(identifier,exc.code)  # Separate rendering failure is retained for the result UI.
                    except Exception:
                        logging.getLogger(__name__).warning('Deliverable storage unavailable; completed task remains saved')
                return result
            except BaseException:
                store.fail(identifier,'Execution could not complete safely. Submit a new task to retry.')
                raise
    try:
        return await execute_task(body,RecordingService(),runtime,request)
    except asyncio.CancelledError:
        # Running workers own final persistence even if the browser disconnects.
        store.fail(identifier,'Request cancelled before execution started.',pending_only=True)
        raise
    except HTTPException as exc:
        store.fail(identifier,'Execution not admitted or request boundary rejected.')
        exc.headers = {**(exc.headers or {}), **dict(response.headers)}
        raise exc
    except Exception:
        store.fail(identifier,'Execution could not complete safely. Submit a new task to retry.')
        raise HTTPException(500,'Execution could not complete safely',headers=dict(response.headers)) from None
