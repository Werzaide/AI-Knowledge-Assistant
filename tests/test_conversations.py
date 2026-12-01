from uuid import uuid4

from fastapi.testclient import TestClient

from app.main import create_app
from app.store import Store


class Disabled:
    enabled = False


def register(client, name):
    response = client.post('/api/auth/register', json={
        'username': name, 'password': 'long password 123!',
    })
    assert response.status_code == 201
    return {'Authorization': 'Bearer ' + response.json()['token']}


def snapshot(revision=0, title='CV analysis'):
    return {'title': title, 'revision': revision, 'turns': [{
        'question': 'What jobs can I apply for?',
        'result': {'answer': 'Consider junior developer roles [1].',
                   'sources': [{'number': 1, 'filename': 'cv.txt', 'page': None, 'text': 'Python developer'}],
                   'mode': 'generated', 'retrieval': 'document', 'latency_ms': 100,
                   'context_truncated': False, 'warning': None},
    }]}


def test_persistent_history_and_isolation(tmp_path):
    path = tmp_path / 'history.db'
    client = TestClient(create_app(path, Disabled()))
    one = register(client, 'first-user')
    two = register(client, 'second-user')
    chat_id = str(uuid4())
    endpoint = '/api/conversations/' + chat_id
    assert client.get('/api/conversations').status_code == 401
    result = client.put(endpoint, headers=one, json=snapshot())
    assert result.status_code == 200 and result.json()['revision'] == 1
    assert client.get('/api/conversations', headers=two).json() == []
    assert client.get(endpoint, headers=two).status_code == 404
    assert client.delete(endpoint, headers=two).status_code == 404
    assert client.post('/api/auth/logout', headers=one, json={}).status_code == 204
    client = TestClient(create_app(path, Disabled()))
    login = client.post('/api/auth/login', json={
        'username': 'first-user', 'password': 'long password 123!',
    }).json()
    one = {'Authorization': 'Bearer ' + login['token']}
    items = client.get('/api/conversations', headers=one).json()
    assert items[0]['id'] == chat_id and 'turns' not in items[0]
    assert client.get(endpoint, headers=one).json()['turns'] == snapshot()['turns']
    assert client.put(endpoint, headers=one, json=snapshot()).status_code == 409
    assert client.put(endpoint, headers=one, json=snapshot(1, 'Updated')).json()['revision'] == 2
    assert client.delete(endpoint, headers=one).status_code == 204
    assert client.put(endpoint, headers=one, json=snapshot(2)).status_code == 409
    assert client.get(endpoint, headers=one).status_code == 404


def test_clear_only_own_history(tmp_path):
    client = TestClient(create_app(tmp_path / 'history.db', Disabled()))
    one = register(client, 'first-user')
    two = register(client, 'second-user')
    for headers in (one, two):
        for _ in range(2):
            assert client.put('/api/conversations/' + str(uuid4()), headers=headers, json=snapshot()).status_code == 200
    assert client.delete('/api/conversations', headers=one).status_code == 204
    assert client.get('/api/conversations', headers=one).json() == []
    assert len(client.get('/api/conversations', headers=two).json()) == 2
