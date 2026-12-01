import json
import logging
import time
from pathlib import Path

from fastapi import Depends, FastAPI, File, HTTPException, UploadFile, Request
from fastapi.responses import StreamingResponse, JSONResponse
from fastapi.exceptions import RequestValidationError
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from typing import Literal, Annotated

from .assistant import answer_events, model_status, prepare
from .documents import MAX_BYTES, chunk_pages, extract
from .ollama import ModelError, Ollama
from .database import open_store
from .auth import AuthStore, AuthError, RateLimiter

ROOT = Path(__file__).resolve().parents[1]


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    generate: bool = True
    scope: Literal['auto', 'search', 'document'] = 'auto'
    document_id: str | None = Field(default=None, max_length=64)
    history: list[Annotated[str, Field(max_length=1000)]] = Field(default_factory=list, max_length=4)


class Credentials(BaseModel):
    username: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=1, max_length=128)


class Registration(Credentials):
    legacy_token: str | None = Field(default=None, max_length=128)


class Logout(BaseModel):
    all_sessions: bool = False


logger = logging.getLogger('knowledge.security')


def create_app(db_path=None, provider=None, storage=None, *, allow_legacy=False):
    store = storage if storage is not None else open_store(db_path)
    auth = AuthStore(store)
    limiter = RateLimiter()
    model = provider or Ollama()
    api = FastAPI(title='AI Knowledge Assistant', version='0.4.0')
    bearer = HTTPBearer(auto_error=False)

    @api.middleware('http')
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['X-Frame-Options'] = 'DENY'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['Permissions-Policy'] = 'camera=(), microphone=(), geolocation=()'
        if request.url.path.startswith('/api/'):
            response.headers['Cache-Control'] = 'no-store'
        elif request.url.path not in {'/docs', '/redoc', '/docs/oauth2-redirect', '/openapi.json'}:
            response.headers['Content-Security-Policy'] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        return response

    @api.exception_handler(RequestValidationError)
    async def invalid_input(request: Request, exc: RequestValidationError):
        return JSONResponse({'detail': 'Invalid request fields.'}, status_code=422)

    def check_limit(key, maximum):
        if not limiter.allow(key, maximum):
            raise HTTPException(429, 'Too many requests. Try again shortly.', headers={'Retry-After': '60'})

    def auth_limit(request):
        check_limit(('auth', request.client.host if request.client else 'unknown'), 10)

    def identity(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
        user = auth.identify(credentials.credentials) if credentials else None
        if not user:
            raise HTTPException(401, 'Sign in again. Your session is missing or expired.')
        return user

    def workspace(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
        token = credentials.credentials if credentials else ''
        user = auth.identify(token)
        if user:
            return user.workspace
        owner = store.identify(token) if allow_legacy and token and len(token) <= 128 else None
        if not owner:
            raise HTTPException(401, 'Sign in again. Your session is missing or expired.')
        return owner

    @api.post('/api/auth/register', status_code=201)
    def register(body: Registration, request: Request):
        auth_limit(request)
        try:
            result = auth.register(body.username, body.password, body.legacy_token)
        except AuthError as exc:
            logger.info('registration rejected')
            raise HTTPException(400, str(exc)) from exc
        logger.info('account registered')
        return result

    @api.post('/api/auth/login')
    def login(body: Credentials, request: Request):
        auth_limit(request)
        try:
            result = auth.login(body.username, body.password)
        except AuthError as exc:
            logger.info('login rejected')
            raise HTTPException(401, str(exc)) from exc
        logger.info('login succeeded')
        return result

    @api.get('/api/auth/me')
    def me(user=Depends(identity)):
        return {'username': user.username, 'workspace': user.workspace, 'expires_at': user.expires_at}

    @api.post('/api/auth/logout', status_code=204)
    def logout(body: Logout, user=Depends(identity), credentials=Depends(bearer)):
        auth.revoke(credentials.credentials, user, body.all_sessions)
        logger.info('session revoked')

    @api.get('/api/health')
    def health():
        status = model_status(model)
        return {'status': 'ok', 'ollama_enabled': status['chat_ready'], 'ai': status, 'database': getattr(store, 'backend', 'sqlite')}

    if allow_legacy:
        @api.post('/api/workspaces', status_code=201)
        def new_workspace():
            return {'token': store.create_workspace()}

    @api.get('/api/documents')
    def documents(owner=Depends(workspace)):
        return store.list(owner)

    @api.post('/api/documents', status_code=201)
    def upload(file: UploadFile = File(...), owner=Depends(workspace)):
        check_limit(('upload', owner), 6)
        filename = (file.filename or 'document').replace('\\', '/').rsplit('/', 1)[-1][:200]
        data = file.file.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise HTTPException(413, 'File exceeds 10 MiB.')
        try:
            chunks = chunk_pages(extract(filename, data))
        except Exception as exc:
            raise HTTPException(400, str(exc) if isinstance(exc, ValueError) else 'Document could not be parsed.') from exc
        vectors = None
        if model_status(model)['embedding_ready']:
            try:
                vectors = model.embed([chunk.text for chunk in chunks])
            except ModelError:
                pass
        try:
            return store.add(owner, filename, data, chunks, vectors, model.embedding_model if vectors else None)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @api.post('/api/documents/{doc_id}/reindex')
    def reindex(doc_id: str, owner=Depends(workspace)):
        check_limit(('reindex', owner), 6)
        chunks = store.document_chunks(owner, doc_id)
        if not chunks:
            raise HTTPException(404, 'Document not found.')
        if not model_status(model)['embedding_ready']:
            raise HTTPException(503, 'The Ollama embedding model is not ready.')
        try:
            vectors = model.embed([chunk['text'] for chunk in chunks])
            store.set_embeddings(owner, doc_id, chunks, vectors, model.embedding_model)
        except (ModelError, ValueError) as exc:
            raise HTTPException(503, 'Could not index embeddings. Check Ollama and try again.') from exc
        return {'id': doc_id, 'embedded_chunks': len(chunks)}

    @api.delete('/api/documents/{doc_id}', status_code=204)
    def remove(doc_id: str, owner=Depends(workspace)):
        if not store.delete(owner, doc_id):
            raise HTTPException(404, 'Document not found.')

    def events(body, owner):
        check_limit(('ask', owner), 20)
        start = time.perf_counter()
        body.question = body.question.strip()
        if not body.question:
            raise HTTPException(422, 'Enter a question.')
        if body.scope == 'document' and not body.document_id and len(store.list(owner)) != 1:
            raise HTTPException(422, 'Select one document to analyze.')
        try:
            prepared = prepare(store, model, owner, body)
        except KeyError as exc:
            raise HTTPException(404, 'Document not found.') from exc

        def generate():
            for event in answer_events(model, body, prepared):
                if event['type'] == 'done':
                    event['latency_ms'] = round((time.perf_counter() - start) * 1000)
                yield event
        return generate()

    @api.post('/api/ask')
    def ask(body: Question, owner=Depends(workspace)):
        result = None
        for event in events(body, owner):
            if event['type'] == 'done':
                result = {key: value for key, value in event.items() if key != 'type'}
        return result

    @api.post('/api/ask/stream')
    def stream(body: Question, owner=Depends(workspace)):
        iterator = events(body, owner)
        return StreamingResponse((json.dumps(event, ensure_ascii=False) + '\n' for event in iterator),
                                 media_type='application/x-ndjson',
                                 headers={'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no'})

    frontend = ROOT / 'frontend' / 'dist'
    api.mount('/', StaticFiles(directory=frontend if frontend.is_dir() else ROOT / 'static', html=True), name='web')
    return api


app = create_app()
