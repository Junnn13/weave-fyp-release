"""No user-supplied authentication headers are accepted."""
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool
from app.services.authentication import COOKIE, SESSION_SECONDS

router = APIRouter(prefix='/api/auth')


def store_for(request):
    store = getattr(request.app.state, 'auth_store', None)
    if store is None:
        raise HTTPException(503, detail={'code':'authentication_unconfigured','message':'Sign-in is unavailable. Ask the researcher to configure authentication.'})
    return store


def require_session(request: Request):
    if request.url.path in {'/health', '/api/auth/login'}: return
    if not store_for(request).valid(request.cookies.get(COOKIE, '')):
        raise HTTPException(401, detail={'code':'authentication_required','message':'Your session has expired. Sign in again to continue.'}, headers={'Cache-Control':'no-store','X-Weave-Response':'application-v1'})


class Login(BaseModel):
    model_config = ConfigDict(extra='forbid')
    password: str = Field(min_length=1, max_length=1024)


@router.post('/login')
async def login(body: Login, request: Request, response: Response):
    token, wait = await run_in_threadpool(store_for(request).login, body.password, request.cookies.get(COOKIE, ''))
    if wait: raise HTTPException(429, detail={'code':'login_rate_limited'}, headers={'Retry-After':str(wait),'X-Weave-Response':'application-v1'})
    if not token: raise HTTPException(401, detail={'code':'invalid_credentials'},headers={'X-Weave-Response':'application-v1'})
    response.set_cookie(COOKIE, token, secure=True, httponly=True, samesite='strict', max_age=SESSION_SECONDS, path='/')
    response.headers['Cache-Control'] = 'no-store'
    response.headers['X-Weave-Response'] = 'application-v1'
    return {'authenticated':True}


@router.get('/session')
def session(response: Response):
    response.headers['Cache-Control'] = 'no-store'
    response.headers['X-Weave-Response'] = 'application-v1'
    return {'authenticated':True}


@router.post('/logout', status_code=204)
def logout(request: Request):
    store_for(request).logout(request.cookies.get(COOKIE, ''))
    response = Response(status_code=204, headers={'Cache-Control':'no-store','X-Weave-Response':'application-v1'})
    response.delete_cookie(COOKIE, path='/', secure=True, httponly=True, samesite='strict')
    return response
