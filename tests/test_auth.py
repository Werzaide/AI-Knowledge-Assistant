import time

from fastapi.testclient import TestClient

from app.auth import AuthStore, RateLimiter
from app.main import create_app
from app.documents import Chunk
from app.store import Store, digest


class Disabled:
    enabled = False


def client_for(tmp_path):
    store = Store(tmp_path / 'auth.db')
    return TestClient(create_app(storage=store, provider=Disabled())), store


def register(client, name='test-user', password='long password 123!', **extra):
    return client.post('/api/auth/register', json={'username': name, 'password': password, **extra})


def headers(session):
    return {'Authorization': 'Bearer ' + session['token']}


def test_registration_login_logout(tmp_path):
    client, store = client_for(tmp_path)
    assert register(client, password='short').status_code == 400
    result = register(client)
    assert result.status_code == 201
    session = result.json()
    assert result.headers['cache-control'] == 'no-store'
    assert register(client, name='TEST-USER').status_code == 400
    with store.connect() as db:
        row = db.execute('SELECT password_hash FROM accounts').fetchone()
        assert row['password_hash'].startswith('$argon2id$')
        stored = db.execute('SELECT token_hash FROM sessions').fetchone()['token_hash']
        assert stored == digest(session['token'].encode())
    assert client.get('/api/auth/me', headers=headers(session)).json()['username'] == 'test-user'
    assert client.post('/api/auth/login', json={'username':'test-user','password':'wrong'}).status_code == 401
    second = client.post('/api/auth/login', json={'username':'TEST-USER','password':'long password 123!'}).json()
    assert client.post('/api/auth/logout', headers=headers(session), json={'all_sessions':False}).status_code == 204
    assert client.get('/api/documents', headers=headers(session)).status_code == 401
    assert client.get('/api/documents', headers=headers(second)).status_code == 200
    assert client.post('/api/auth/logout', headers=headers(second), json={'all_sessions':True}).status_code == 204
    assert client.get('/api/documents', headers=headers(second)).status_code == 401


def test_claim_and_account_isolation(tmp_path):
    client, store = client_for(tmp_path)
    legacy = store.create_workspace()
    owner = store.identify(legacy)
    doc = store.add(owner, 'cv.txt', b'private', [Chunk(None, 'Python developer')])
    assert client.get('/api/documents', headers={'Authorization':'Bearer '+legacy}).status_code == 401
    first = register(client, legacy_token=legacy).json()
    assert store.identify(legacy) is None
    assert first['workspace'] == owner
    assert client.get('/api/documents', headers=headers(first)).json()[0]['id'] == doc['id']
    assert register(client, name='second-user', legacy_token=legacy).status_code == 400
    second = register(client, name='second-user').json()
    assert client.get('/api/documents', headers=headers(second)).json() == []
    assert client.delete('/api/documents/'+doc['id'], headers=headers(second)).status_code == 404
    assert client.post('/api/ask', headers=headers(second), json={'question':'Python','document_id':doc['id']}).status_code == 404
    assert client.post('/api/workspaces').status_code in (404,405)


def test_expiry_and_limits(tmp_path):
    client, store = client_for(tmp_path)
    session = register(client).json()
    with store.connect() as db:
        db.execute('UPDATE sessions SET expires_at=?', (int(time.time())-1,))
    assert client.get('/api/documents', headers=headers(session)).status_code == 401
    for _ in range(9):
        assert client.post('/api/auth/login', json={'username':'missing','password':'wrong'}).status_code == 401
    assert client.post('/api/auth/login', json={'username':'missing','password':'wrong'}).status_code == 429
    limiter = RateLimiter(max_keys=2)
    assert limiter.allow('one', 1)
    assert not limiter.allow('one', 1)
    assert limiter.allow('two', 1)
    assert not limiter.allow('three', 1)


def test_validation_does_not_echo_password(tmp_path):
    client, _ = client_for(tmp_path)
    secret = 'private-secret-' * 20
    response = register(client, password=secret)
    assert response.status_code == 422
    assert secret not in response.text
    assert response.headers['x-content-type-options'] == 'nosniff'



def test_remember_cookie_and_csrf(tmp_path):
    client, store = client_for(tmp_path)
    browser = {'X-Knowledge-Client': 'browser', 'Origin': 'http://testserver'}
    response = client.post('/api/auth/register', headers=browser, json={
        'username': 'cookie-user', 'password': 'long password 123!',
        'browser_session': True, 'remember_me': True,
    })
    assert response.status_code == 201
    assert 'token' not in response.json()
    cookie = response.headers['set-cookie'].lower()
    assert 'httponly' in cookie and 'samesite=strict' in cookie and 'max-age=2592000' in cookie
    assert client.get('/api/auth/me').json()['username'] == 'cookie-user'
    assert client.get('/api/documents', headers={'X-Workspace':'wrong'}).status_code == 401
    assert client.post('/api/auth/logout', json={}).status_code == 403
    assert client.post('/api/auth/logout', headers={**browser,'Origin':'https://evil.example'}, json={}).status_code == 403
    assert client.post('/api/auth/logout', headers=browser, json={}).status_code == 204
    assert client.get('/api/auth/me').status_code == 401


def test_import_existing_account(tmp_path):
    client, store = client_for(tmp_path)
    old = store.create_workspace()
    source = store.identify(old)
    doc = store.add(source, 'old.txt', b'old', [Chunk(None, 'old evidence')], [[1,0]], 'model')
    session = register(client).json()
    owner = session['workspace']
    assert client.post('/api/auth/import-workspace', json={'legacy_token':old}).status_code == 401
    assert client.post('/api/auth/import-workspace', headers=headers(session), json={'legacy_token':source}).status_code == 400
    result = client.post('/api/auth/import-workspace', headers=headers(session), json={'legacy_token':old})
    assert result.status_code == 200 and result.json()['documents'] == 1
    assert store.identify(old) is None
    assert store.list(owner)[0]['id'] == doc['id']
    assert store.search(owner, 'unknown', [1,0], 'model')[0]['document_id'] == doc['id']
    assert client.post('/api/auth/import-workspace', headers=headers(session), json={'legacy_token':old}).status_code == 400
    second = register(client, name='another-user').json()
    assert client.get('/api/documents', headers=headers(second)).json() == []
    login = client.post('/api/auth/login', json={'username':'test-user','password':'long password 123!'}).json()
    assert client.get('/api/documents', headers=headers(login)).json()[0]['id'] == doc['id']


def test_import_conflict_preserves_both_workspaces(tmp_path):
    client, store = client_for(tmp_path)
    old = store.create_workspace()
    source = store.identify(old)
    session = register(client).json()
    for owner in (source, session['workspace']):
        store.add(owner, 'same.txt', b'same', [Chunk(None, 'same content')])
    result = client.post('/api/auth/import-workspace', headers=headers(session), json={'legacy_token':old})
    assert result.status_code == 400
    assert store.identify(old) == source
    assert len(store.list(source)) == len(store.list(session['workspace'])) == 1
