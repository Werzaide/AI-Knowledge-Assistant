import io
import json
import re
from pathlib import Path

import pytest
from docx import Document
from fastapi.testclient import TestClient
from pypdf import PdfWriter

from app.documents import chunk_pages, extract
from app.main import create_app
from app.ollama import ModelError


class FakeModel:
    enabled = True
    embedding_model = 'test-model'

    def __init__(self, answer='Employees receive 25 days [1].', offline=False):
        self.response = answer
        self.offline = offline

    def embed(self, texts):
        if self.offline:
            raise ModelError('offline')
        return [[1.0, 0.0] if 'leave' in text.lower() else [0.0, 1.0] for text in texts]

    def answer(self, question, sources):
        if self.offline:
            raise ModelError('offline')
        return self.response


class DisabledModel:
    enabled = False


def client_for(tmp_path, model=None):
    return TestClient(create_app(tmp_path / 'test.db', model or DisabledModel(), allow_legacy=True))


def workspace(client):
    response = client.post('/api/workspaces')
    assert response.status_code == 201
    return {'Authorization': 'Bearer ' + response.json()['token']}


def upload(client, headers, filename='leave.txt', content=b'Annual leave is 25 working days.'):
    return client.post('/api/documents', headers=headers, files={'file': (filename, content)})


def ask(client, headers, question='How much annual leave?', generate=True):
    response = client.post('/api/ask', headers=headers, json={'question': question, 'generate': generate})
    assert response.status_code == 200
    return response.json()


def test_keyword_search_and_citations(tmp_path):
    client = client_for(tmp_path)
    headers = workspace(client)
    assert upload(client, headers).status_code == 201
    result = ask(client, headers)
    assert result['mode'] == 'extractive'
    assert result['sources'][0]['filename'] == 'leave.txt'
    assert '[1]' in result['answer'] and '25 working days' in result['answer']
    assert ask(client, headers, 'quantum teleportation')['mode'] == 'no_match'


def test_workspace_isolation_and_delete(tmp_path):
    client = client_for(tmp_path)
    one, two = workspace(client), workspace(client)
    doc = upload(client, one).json()
    assert upload(client, two).status_code == 201
    assert client.get('/api/documents').status_code == 401
    assert client.get('/api/documents', headers={'Authorization': 'Bearer wrong'}).status_code == 401
    assert client.delete('/api/documents/' + doc['id'], headers=two).status_code == 404
    assert ask(client, two)['sources'][0]['document_id'] != doc['id']
    assert client.delete('/api/documents/' + doc['id'], headers=one).status_code == 204
    assert ask(client, one)['sources'] == []
    assert len(client.get('/api/documents', headers=two).json()) == 1


def test_bad_files_and_duplicates(tmp_path):
    client = client_for(tmp_path)
    headers = workspace(client)
    assert upload(client, headers).status_code == 201
    assert upload(client, headers, 'copy.txt').status_code == 409
    assert upload(client, headers, 'invalid.exe').status_code == 400
    assert upload(client, headers, 'blank.txt', b' ').status_code == 400
    assert upload(client, headers, 'big.txt', b'x' * (10 * 1024 * 1024 + 1)).status_code == 413
    assert client.post('/api/ask', headers=headers, json={'question': ' '}).status_code == 422


def test_docx_and_empty_pdf():
    doc = Document()
    doc.add_paragraph('Example policy text.')
    buf = io.BytesIO()
    doc.save(buf)
    assert extract('policy.docx', buf.getvalue()) == [(None, 'Example policy text.')]
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buf = io.BytesIO()
    writer.write(buf)
    with pytest.raises(ValueError, match='No readable text'):
        extract('blank.pdf', buf.getvalue())


def test_chunks_preserve_page_and_overlap():
    chunks = chunk_pages([(3, 'one two three four five six seven'), (4, 'eight nine')], size=4, overlap=1)
    assert [(c.page, c.text) for c in chunks] == [(3, 'one two three four'), (3, 'four five six seven'), (4, 'eight nine')]


def test_semantic_and_generated_response(tmp_path):
    client = client_for(tmp_path, FakeModel())
    headers = workspace(client)
    assert upload(client, headers).json()['semantic'] is True
    result = ask(client, headers, 'leave entitlement')
    assert result['mode'] == 'generated'
    assert result['retrieval'] == 'hybrid'
    assert result['answer'] == 'Employees receive 25 days [1].'
    assert ask(client, headers, generate=False)['mode'] == 'extractive'


def test_invalid_citation_and_offline_fallback(tmp_path):
    client = client_for(tmp_path, FakeModel('Invented [99].'))
    headers = workspace(client)
    upload(client, headers)
    assert ask(client, headers)['mode'] == 'extractive'
    offline = client_for(tmp_path, FakeModel(offline=True))
    assert ask(offline, headers)['mode'] == 'extractive'


def test_static_ui(tmp_path):
    client = client_for(tmp_path)
    assert 'Knowledge Assistant' in client.get('/').text
    script = re.search(r'<script[^>]+src="([^"]+)"', client.get('/').text)
    assert script and client.get(script.group(1)).status_code == 200


def test_fixture_retrieval(tmp_path):
    client = client_for(tmp_path)
    headers = workspace(client)
    for path in (Path(__file__).parents[1] / 'examples/documents').glob('*.txt'):
        assert upload(client, headers, path.name, path.read_bytes()).status_code == 201
    for question, filename in [('annual leave days', 'leave-policy.txt'), ('multi-factor authentication', 'it-policy.txt'), ('incident reporting', 'it-policy.txt')]:
        assert ask(client, headers, question)['sources'][0]['filename'] == filename



def test_document_overview_supports_open_questions(tmp_path):
    client = client_for(tmp_path, FakeModel('A junior developer role is a reasonable option [1].'))
    headers = workspace(client)
    doc = upload(client, headers, 'cv.txt', b'Python developer. Experience with Django and SQL.').json()
    response = client.post('/api/ask', headers=headers, json={
        'question': 'What jobs could I apply for?', 'document_id': doc['id'], 'scope': 'auto',
    })
    assert response.status_code == 200
    result = response.json()
    assert result['retrieval'] == 'document'
    assert result['sources'][0]['filename'] == 'cv.txt'
    assert result['mode'] == 'generated'


def test_selected_document_isolation(tmp_path):
    client = client_for(tmp_path)
    one, two = workspace(client), workspace(client)
    doc1 = upload(client, one, 'first.txt', b'Annual leave policy: 25 days.').json()
    doc2 = upload(client, two, 'second.txt', b'Annual leave policy: 10 days.').json()
    assert client.post('/api/ask', headers=one, json={
        'question': 'annual leave', 'document_id': doc2['id'],
    }).status_code == 404
    assert client.post('/api/documents/' + doc2['id'] + '/reindex', headers=one).status_code == 404
    result = client.post('/api/ask', headers=one, json={
        'question': 'Summarize', 'scope': 'document', 'document_id': doc1['id'],
    }).json()
    assert len(result['sources']) == 1 and '25 days' in result['sources'][0]['text']


def test_reindex_existing_document(tmp_path):
    model = FakeModel()
    model.enabled = False
    client = client_for(tmp_path, model)
    headers = workspace(client)
    doc = upload(client, headers).json()
    assert not doc['semantic']
    assert client.get('/api/health').json()['ai']['chat_ready'] is False
    assert client.post('/api/documents/' + doc['id'] + '/reindex', headers=headers).status_code == 503
    model.enabled = True
    assert client.post('/api/documents/' + doc['id'] + '/reindex', headers=headers).json()['embedded_chunks'] == 1
    assert client.get('/api/documents', headers=headers).json()[0]['embedded_chunks'] == 1
    assert client.get('/api/health').json()['ai']['chat_ready'] is True


def test_stream_and_final_citations(tmp_path):
    class StreamingModel(FakeModel):
        def stream_answer(self, question, sources):
            yield 'A possible answer '
            yield '[99].'

    client = client_for(tmp_path, StreamingModel())
    headers = workspace(client)
    upload(client, headers)
    response = client.post('/api/ask/stream', headers=headers, json={'question': 'annual leave'})
    events = [json.loads(line) for line in response.text.splitlines()]
    assert events[0]['type'] == 'sources'
    assert [event['text'] for event in events if event['type'] == 'delta'] == ['A possible answer ', '[99].']
    assert events[-1]['type'] == 'done'
    assert events[-1]['mode'] == 'extractive'
    assert '[99]' not in events[-1]['answer']
    assert events[-1]['warning']


def test_document_scope_requires_selection_for_multiple_docs(tmp_path):
    client = client_for(tmp_path)
    headers = workspace(client)
    upload(client, headers)
    upload(client, headers, 'other.txt', b'Another document.')
    assert client.post('/api/ask', headers=headers, json={'question': 'Summarize', 'scope': 'document'}).status_code == 422


def test_ollama_auto_detection(monkeypatch):
    import httpx
    from app.ollama import Ollama

    monkeypatch.delenv('ENABLE_OLLAMA', raising=False)
    monkeypatch.setenv('OLLAMA_CHAT_MODEL', 'qwen2.5:3b')
    monkeypatch.setenv('OLLAMA_EMBED_MODEL', 'nomic-embed-text')
    real_client = httpx.Client
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={
        'models': [{'name': 'qwen2.5:3b'}, {'name': 'nomic-embed-text:latest'}],
    }))
    monkeypatch.setattr('app.ollama.httpx.Client', lambda **kwargs: real_client(transport=transport, **kwargs))
    status = Ollama().status()
    assert status['reachable'] and status['chat_ready'] and status['embedding_ready']
    monkeypatch.setenv('ENABLE_OLLAMA', '0')
    assert Ollama().status()['chat_ready'] is False



def test_common_citation_formats():
    from app.assistant import normalize_citations

    assert normalize_citations('Use Python [1, 2] and SQL [Source 3].', 3) == (
        'Use Python [1][2] and SQL [3].', True, False)
    assert normalize_citations('See [1–3].', 3) == ('See [1][2][3].', True, False)
    assert normalize_citations('See [1, 99].', 3)[2] is True


def test_uncited_answer_is_visible_with_warning(tmp_path):
    client = client_for(tmp_path, FakeModel('Consider junior software developer roles.'))
    headers = workspace(client)
    doc = upload(client, headers, 'example-cv.txt', b'Python and SQL experience.').json()
    response = client.post('/api/ask', headers=headers, json={
        'question': 'What type of jobs can I apply for?',
        'scope': 'document',
        'document_id': doc['id'],
    }).json()
    assert response['mode'] == 'unverified'
    assert response['answer'] == 'Consider junior software developer roles.'
    assert 'unverified' in response['warning']
    assert response['sources'][0]['filename'] == 'example-cv.txt'


def test_retry_repairs_invalid_citation(tmp_path):
    class RetryModel(FakeModel):
        def answer(self, question, sources):
            if 'Never invent a citation.' in question:
                return 'Annual leave is 25 days [Source 1].'
            return 'Annual leave is 25 days [99].'

    client = client_for(tmp_path, RetryModel())
    headers = workspace(client)
    upload(client, headers)
    response = ask(client, headers)
    assert response['mode'] == 'generated'
    assert response['answer'] == 'Annual leave is 25 days [1].'


@pytest.mark.parametrize('question', ['What are the key points?', 'Quais são os pontos principais?'])
def test_automatic_key_points(tmp_path, question):
    client = client_for(tmp_path, FakeModel())
    headers = workspace(client)
    doc = upload(client, headers).json()
    result = client.post('/api/ask', headers=headers, json={
        'question': question, 'document_id': doc['id'],
        'scope': 'auto', 'generate': True,
    }).json()
    assert result['retrieval'] == 'document'
    assert result['mode'] == 'generated'
    assert result['sources'][0]['document_id'] == doc['id']
