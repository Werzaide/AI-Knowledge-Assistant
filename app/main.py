import os
import re
import time
from pathlib import Path

from fastapi import Depends, FastAPI, File, HTTPException, UploadFile
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .documents import MAX_BYTES, chunk_pages, extract
from .ollama import ModelError, Ollama
from .store import Store

ROOT = Path(__file__).resolve().parents[1]


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    generate: bool = True


def create_app(db_path=None, provider=None):
    store = Store(db_path or os.getenv('DATABASE_PATH', str(ROOT / 'data' / 'knowledge.db')))
    model = provider or Ollama()
    api = FastAPI(title='AI Knowledge Assistant', version='0.1.0')
    bearer = HTTPBearer(auto_error=False)

    def workspace(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
        owner = store.identify(credentials.credentials) if credentials and len(credentials.credentials) <= 128 else None
        if not owner:
            raise HTTPException(401, 'Invalid workspace token.')
        return owner

    @api.get('/api/health')
    def health():
        return {'status': 'ok', 'ollama_enabled': model.enabled}

    @api.post('/api/workspaces', status_code=201)
    def new_workspace():
        return {'token': store.create_workspace()}

    @api.get('/api/documents')
    def documents(owner=Depends(workspace)):
        return store.list(owner)

    @api.post('/api/documents', status_code=201)
    def upload(file: UploadFile = File(...), owner=Depends(workspace)):
        filename = (file.filename or 'document').replace('\\', '/').rsplit('/', 1)[-1][:200]
        data = file.file.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise HTTPException(413, 'File exceeds 10 MiB.')
        try:
            chunks = chunk_pages(extract(filename, data))
        except Exception as exc:
            raise HTTPException(400, str(exc) if isinstance(exc, ValueError) else 'Document could not be parsed.') from exc
        vectors = None
        if model.enabled:
            try:
                vectors = model.embed([chunk.text for chunk in chunks])
            except ModelError:
                pass
        try:
            return store.add(owner, filename, data, chunks, vectors, model.embedding_model if vectors else None)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @api.delete('/api/documents/{doc_id}', status_code=204)
    def remove(doc_id: str, owner=Depends(workspace)):
        if not store.delete(owner, doc_id):
            raise HTTPException(404, 'Document not found.')

    @api.post('/api/ask')
    def ask(body: Question, owner=Depends(workspace)):
        start = time.perf_counter()
        question = body.question.strip()
        if not question:
            raise HTTPException(422, 'Enter a question.')
        vector = None
        if model.enabled:
            try:
                vector = model.embed([question])[0]
            except ModelError:
                pass
        sources = store.search(owner, question, vector, model.embedding_model if vector else None)
        sources = [{'number': i, **source} for i, source in enumerate(sources, 1)]
        mode = 'extractive'
        if not sources:
            answer = 'No matching passages were found in this workspace.'
            mode = 'no_match'
        else:
            answer = '\n\n'.join(f'[{source["number"]}] {source["text"]}' for source in sources)
            if body.generate and model.enabled:
                try:
                    candidate = model.answer(question, sources)
                    citations = [int(n) for n in re.findall(r'\[(\d+)\]', candidate)]
                    if citations and all(1 <= n <= len(sources) for n in citations):
                        answer, mode = candidate, 'generated'
                except ModelError:
                    pass
        return {'answer': answer, 'sources': sources, 'mode': mode, 'retrieval': 'hybrid' if vector else 'keyword', 'latency_ms': round((time.perf_counter() - start) * 1000)}

    api.mount('/', StaticFiles(directory=ROOT / 'static', html=True), name='web')
    return api


app = create_app()
