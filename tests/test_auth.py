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
