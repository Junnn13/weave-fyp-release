"""Owner-authorized exports; rendering choices never enter classifier or router."""
from typing import Literal
from fastapi import APIRouter, Request, Response, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from app.api.task_routes import checked_id, scope_for
from .content import ArtifactError

Format=Literal['auto','docx','xlsx','pptx','pdf','email']
class ExportRequest(BaseModel):
    model_config=ConfigDict(extra='forbid')
    format:Format
    filename:str|None=Field(default=None,max_length=100)
    email_to:str|None=Field(default=None,max_length=254)

router=APIRouter(prefix='/api/tasks')

def context(task_id,request,response):
    response.headers['X-Weave-Response']='application-v1'
    scope=scope_for(request,response)
    record=request.app.state.task_storage.get(scope,checked_id(task_id))
    if not record:raise HTTPException(404,'Task is unavailable')
    return scope,record,request.app.state.artifacts

def failure(exc):
    return HTTPException(404 if exc.code=='not_found' else 422,{'code':exc.code,'message':str(exc)},headers={'X-Weave-Response':'application-v1','Cache-Control':'no-store'})

@router.get('/{task_id}/artifacts')
def listing(task_id:str,request:Request,response:Response):
    scope,record,service=context(task_id,request,response)
    return service.list(scope,record['id'])

@router.post('/{task_id}/artifacts')
def generate(task_id:str,body:ExportRequest,request:Request,response:Response):
    scope,record,service=context(task_id,request,response)
    try:
        artifact=service.generate(scope,record,body.format,body.filename,body.email_to)
        request.app.state.task_storage.delivery(task_id)
        return artifact
    except ArtifactError as exc:
        request.app.state.task_storage.delivery(task_id,exc.code)
        raise failure(exc) from None

@router.get('/{task_id}/artifacts/{artifact_id}/download')
def download(task_id:str,artifact_id:str,request:Request,response:Response):
    scope,record,service=context(task_id,request,response);checked_id(artifact_id)
    try:metadata,raw=service.download(scope,record['id'],artifact_id)
    except ArtifactError as exc:raise failure(exc) from None
    return Response(raw,media_type=metadata['mime_type'],headers={'X-Weave-Response':'application-v1','Content-Disposition':'attachment; filename="'+metadata['filename']+'"','X-Content-Type-Options':'nosniff','Cache-Control':'no-store'})
