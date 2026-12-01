import io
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
    return TestClient(create_app(tmp_path / 'test.db', model or DisabledModel()))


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
    assert client.get('/app.js').status_code == 200


def test_fixture_retrieval(tmp_path):
    client = client_for(tmp_path)
    headers = workspace(client)
    for path in (Path(__file__).parents[1] / 'examples/documents').glob('*.txt'):
        assert upload(client, headers, path.name, path.read_bytes()).status_code == 201
    for question, filename in [('annual leave days', 'leave-policy.txt'), ('multi-factor authentication', 'it-policy.txt'), ('incident reporting', 'it-policy.txt')]:
        assert ask(client, headers, question)['sources'][0]['filename'] == filename
