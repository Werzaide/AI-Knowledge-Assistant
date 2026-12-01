import os
from pathlib import Path
from uuid import uuid4

import pytest

from app.documents import Chunk
from app.main import create_app
from app.migrate import migrate
from app.postgres import PostgresStore
from app.store import Store
from fastapi.testclient import TestClient

DSN = os.getenv('TEST_DATABASE_URL')
pytestmark = pytest.mark.skipif(not DSN, reason='Set TEST_DATABASE_URL to run PostgreSQL integration tests.')


@pytest.fixture
def postgres():
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import make_conninfo

    schema = 'test_' + uuid4().hex
    with psycopg.connect(DSN, autocommit=True) as db:
        db.execute('CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public')
        db.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
    try:
        yield PostgresStore(make_conninfo(DSN, options='-c search_path=' + schema + ',public'))
    finally:
        with psycopg.connect(DSN, autocommit=True) as db:
            db.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))


def test_native_retrieval_and_isolation(postgres):
    owner = postgres.identify(postgres.create_workspace())
    other = postgres.identify(postgres.create_workspace())
    first = postgres.add(owner, 'policy.txt', b'first', [Chunk(1, 'Annual leave is 25 days.')], [[1, 0]], 'model')
    second = postgres.add(owner, 'security.txt', b'second', [Chunk(None, 'Use MFA.')], [[0, 1]], 'model')
    postgres.add(other, 'private.txt', b'private', [Chunk(1, 'Annual leave is 99 days.')], [[1, 0]], 'model')
    postgres.add(owner, 'different.txt', b'different', [Chunk(None, 'Unrelated.')], [[1, 0, 0]], 'model')
    assert postgres.search(owner, 'annual leave')[0]['document_id'] == first['id']
    assert postgres.search(owner, 'unknown', [1, 0], 'model')[0]['document_id'] == first['id']
    assert postgres.search(owner, 'annual leave', [1, 0], 'model', document_id=second['id']) == []
    assert postgres.search(other, 'annual leave')[0]['filename'] == 'private.txt'
    assert not postgres.delete(other, first['id'])
    assert not postgres.document_chunks(other, first['id'])
    with pytest.raises(ValueError, match='already indexed'):
        postgres.add(owner, 'copy.txt', b'first', [Chunk(1, 'same')])
    chunks = postgres.document_chunks(owner, second['id'])
    postgres.set_embeddings(owner, second['id'], chunks, [[1, 0]], 'new-model')
    assert postgres.search(owner, 'unknown', [1, 0], 'new-model')[0]['document_id'] == second['id']
    assert postgres.delete(owner, first['id'])
    assert postgres.search(owner, 'annual leave') == []


def test_migration_preserves_tokens_ids_and_embeddings(tmp_path, postgres):
    path = tmp_path / 'old.db'
    sqlite = Store(path)
    token = sqlite.create_workspace()
    owner = sqlite.identify(token)
    doc = sqlite.add(owner, 'cv.txt', b'original', [Chunk(1, 'Python and SQL experience.')], [[1, 0]], 'test-model')
    old_id = sqlite.document_chunks(owner, doc['id'])[0]['id']
    assert migrate(path, postgres) == {'workspaces': 1, 'documents': 1, 'chunks': 1}
    assert postgres.identify(token) == owner
    assert postgres.list(owner)[0]['id'] == doc['id']
    assert postgres.search(owner, 'Python', [1, 0], 'test-model')[0]['id'] == old_id
    new_doc = postgres.add(owner, 'new.txt', b'new', [Chunk(None, 'Another document.')])
    assert postgres.document_chunks(owner, new_doc['id'])[0]['id'] > old_id
    with pytest.raises(ValueError, match='empty'):
        migrate(path, postgres)
    assert sqlite.list(owner)[0]['id'] == doc['id']
    assert len(postgres.list(owner)) == 2


def test_postgres_api(postgres):
    class Disabled:
        enabled = False

    client = TestClient(create_app(provider=Disabled(), storage=postgres, allow_legacy=True))
    assert client.get('/api/health').json()['database'] == 'postgresql'
    token = client.post('/api/workspaces').json()['token']
    headers = {'Authorization': 'Bearer ' + token}
    upload = client.post('/api/documents', headers=headers, files={'file': ('cv.txt', b'Python developer and SQL.')})
    assert upload.status_code == 201
    result = client.post('/api/ask', headers=headers, json={'question': 'Python', 'generate': False})
    assert result.status_code == 200
    assert result.json()['sources'][0]['filename'] == 'cv.txt'
    assert client.delete('/api/documents/' + upload.json()['id'], headers=headers).status_code == 204


def test_postgres_accounts(postgres):
    from app.auth import AuthStore
    from app.documents import Chunk
    auth = AuthStore(postgres)
    legacy = postgres.create_workspace()
    owner = postgres.identify(legacy)
    doc = postgres.add(owner, 'private.txt', b'private', [Chunk(None, 'private text')])
    session = auth.register('postgres-user', 'test password 123!', legacy)
    assert postgres.identify(legacy) is None
    identity = auth.identify(session['token'])
    assert identity.workspace == owner
    assert postgres.list(owner)[0]['id'] == doc['id']
    second = auth.login('postgres-user', 'test password 123!')
    auth.revoke(session['token'], identity, all_sessions=True)
    assert auth.identify(session['token']) is None
    assert auth.identify(second['token']) is None



def test_postgres_import_existing_account(postgres):
    from app.auth import AuthStore
    auth = AuthStore(postgres)
    token = postgres.create_workspace()
    source = postgres.identify(token)
    doc = postgres.add(source, 'cv.txt', b'cv', [Chunk(None, 'Python developer')], [[1,0]], 'model')
    session = auth.register('existing-user', 'test password 123!')
    identity = auth.identify(session['token'])
    assert auth.import_workspace(identity, token) == 1
    assert postgres.identify(token) is None
    assert postgres.list(identity.workspace)[0]['id'] == doc['id']
    assert postgres.search(identity.workspace, 'unknown', [1,0], 'model')[0]['document_id'] == doc['id']



def test_postgres_conversations(postgres):
    from app.auth import AuthStore
    from app.conversations import ConversationStore, ConversationSnapshot, HistoryConflict
    auth = AuthStore(postgres)
    owner = auth.register('history-user', 'test password 123!')['workspace']
    other = auth.register('other-history-user', 'test password 123!')['workspace']
    history = ConversationStore(postgres)
    chat_id = uuid4()
    body = ConversationSnapshot(title='Test', turns=[])
    assert history.save(owner, chat_id, body)['revision'] == 1
    assert history.get(other, chat_id) is None
    assert history.delete(other, chat_id) == 0
    assert ConversationStore(postgres).get(owner, chat_id)['title'] == 'Test'
    with pytest.raises(HistoryConflict):
        history.save(owner, chat_id, body)
    assert history.delete(owner, chat_id) == 1
