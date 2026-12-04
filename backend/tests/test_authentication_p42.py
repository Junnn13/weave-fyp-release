"""Real ASGI authentication regression tests; no provider calls."""
import hashlib
import httpx
import pytest
from app.api.application import create_app

PASSWORD = 'synthetic-test-password-42-only'
@pytest.fixture
def anyio_backend(): return 'asyncio'
@pytest.fixture
async def browser(tmp_path, monkeypatch):
    salt = b'0123456789abcdef'
    digest = hashlib.scrypt(PASSWORD.encode(), salt=salt, n=131072, r=8, p=1, maxmem=256*1024*1024).hex()
    monkeypatch.setenv('WEAVE_PASSWORD_HASH', f'scrypt${salt.hex()}${digest}')
    from app.api.dependencies import get_document_storage
    get_document_storage.cache_clear()
    monkeypatch.setenv('WEAVE_DOCUMENT_ROOT', str(tmp_path))
    monkeypatch.setenv('WEAVE_AUTH_DB', str(tmp_path/'auth.sqlite3'))
    monkeypatch.setenv('WEAVE_TASK_DB', str(tmp_path/'tasks.sqlite3'))
    app = create_app()
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='https://localhost') as client:
            yield client, app

@pytest.mark.anyio
async def test_sensitive_routes_reject_unauthenticated_and_forged_headers(browser):
    c, _ = browser
    for method,path in [('GET','/api/tasks'),('GET','/api/documents'),('POST','/api/tasks/execute'),('PATCH','/api/tasks/'+'a'*32+'/review')]:
        response = await c.request(method,path,headers={'Authorization':'Bearer arbitrary','X-Authenticated-User':'researcher'})
        assert response.status_code == 401

@pytest.mark.anyio
async def test_login_persistence_upload_failure_and_logout(browser):
    c, _ = browser
    bad = await c.post('/api/auth/login',json={'password':'incorrect'})
    assert bad.status_code == 401
    assert 'set-cookie' not in bad.headers
    good = await c.post('/api/auth/login',json={'password':PASSWORD})
    assert good.status_code == 200
    cookie = good.headers['set-cookie']
    assert all(flag in cookie for flag in ('HttpOnly','Secure','SameSite=strict','Path=/'))
    token = c.cookies.get('weave_session')
    for _ in range(3):
        assert (await c.get('/api/auth/session')).status_code == 200
        assert (await c.get('/api/tasks')).status_code == 200
    assert (await c.post('/api/documents',files={'file':('invalid.exe',b'bad')})).status_code == 422
    assert (await c.get('/api/auth/session')).status_code == 200
    assert c.cookies.get('weave_session') == token
    assert (await c.post('/api/auth/logout')).status_code == 204
    c.cookies.set('weave_session',token)
    assert (await c.get('/api/tasks')).status_code == 401

@pytest.mark.anyio
async def test_rate_limit_cannot_be_bypassed_using_forwarded_headers(browser):
    c, _ = browser
    for _ in range(5):
        assert (await c.post('/api/auth/login',json={'password':'wrong'})).status_code == 401
    response = await c.post('/api/auth/login',json={'password':PASSWORD},headers={'X-Forwarded-For':'9.8.7.6'})
    assert response.status_code == 429
    assert int(response.headers['retry-after']) > 0

@pytest.mark.anyio
async def test_expired_session_and_fixation(browser):
    c, app = browser
    c.cookies.set('weave_session','a'*64)
    assert (await c.post('/api/auth/login',json={'password':PASSWORD})).status_code == 200
    assert c.cookies.get('weave_session',domain='localhost.local') != 'a'*64
    app.state.auth_store.connection.execute('UPDATE sessions SET expires_at = 0')
    app.state.auth_store.connection.commit()
    response = await c.get('/api/tasks')
    assert response.status_code == 401
    assert response.json()['detail']['code'] == 'authentication_required'

@pytest.mark.anyio
async def test_cross_origin_login_rejected(browser):
    c, _ = browser
    assert (await c.post('/api/auth/login',json={'password':PASSWORD},headers={'Origin':'https://evil.example'})).status_code == 403

@pytest.mark.anyio
async def test_untrusted_host_is_rejected(browser):
    c, _ = browser
    assert (await c.get('/health',headers={'Host':'evil.example'})).status_code == 400

@pytest.mark.anyio
async def test_successful_upload_preserves_session(browser):
    c, _ = browser
    assert (await c.post('/api/auth/login',json={'password':PASSWORD})).status_code == 200
    token = c.cookies.get('weave_session')
    for _ in range(2):
        uploaded = await c.post('/api/documents',files={'file':('terms.txt',b'Payment is due within 30 days.','text/plain')})
        assert uploaded.status_code == 201
        assert (await c.get('/api/auth/session')).status_code == 200
        assert c.cookies.get('weave_session') == token
        assert (await c.delete('/api/documents/'+uploaded.json()['id'])).status_code == 204

@pytest.mark.anyio
async def test_20mb_multipart_overhead_and_one_byte_over(browser):
    c, _ = browser
    await c.post('/api/auth/login',json={'password':PASSWORD})
    response = await c.post('/api/documents',files={'file':('limit.txt',b'x'*20_000_000,'text/plain')})
    assert response.status_code == 201
    response = await c.post('/api/documents',files={'file':('over.txt',b'x'*20_000_001,'text/plain')})
    assert response.status_code == 413
    assert (await c.get('/api/auth/session')).status_code == 200

@pytest.mark.anyio
async def test_session_authentication_has_application_provenance(browser):
    c, _ = browser
    response = await c.get('/api/auth/session')
    assert response.status_code == 401
    assert response.headers.get('x-weave-response') == 'application-v1'
    assert response.json()['detail']['code'] == 'authentication_required'
    await c.post('/api/auth/login',json={'password':PASSWORD})
    response = await c.get('/api/auth/session')
    assert response.status_code == 200
    assert response.headers.get('x-weave-response') == 'application-v1'
