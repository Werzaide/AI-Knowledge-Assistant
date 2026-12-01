import json
import logging
import time
from pathlib import Path
from uuid import UUID

from fastapi import Depends, FastAPI, File, HTTPException, UploadFile, Request
from fastapi.responses import StreamingResponse, JSONResponse, Response
from fastapi.exceptions import RequestValidationError
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from typing import Literal, Annotated

from .assistant import answer_events, model_status, prepare
from .documents import MAX_BYTES, chunk_pages, extract
from .ollama import ModelError, Ollama
from .database import open_store
from .conversations import ConversationStore, ConversationSnapshot, HistoryConflict
from .auth import AuthStore, AuthError, RateLimiter, REMEMBER_SECONDS

ROOT = Path(__file__).resolve().parents[1]
SESSION_COOKIE = 'knowledge_session'


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    generate: bool = True
    scope: Literal['auto', 'search', 'document'] = 'auto'
    document_id: str | None = Field(default=None, max_length=64)
    history: list[Annotated[str, Field(max_length=1000)]] = Field(default_factory=list, max_length=4)


class Credentials(BaseModel):
    username: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=1, max_length=128)
    browser_session: bool = False
    remember_me: bool = False


class Registration(Credentials):
    legacy_token: str | None = Field(default=None, max_length=128)


class WorkspaceImport(BaseModel):
    legacy_token: str = Field(min_length=1, max_length=128)


class Logout(BaseModel):
    all_sessions: bool = False


logger = logging.getLogger('knowledge.security')


def create_app(db_path=None, provider=None, storage=None, *, allow_legacy=False):
    store = storage if storage is not None else open_store(db_path)
    auth = AuthStore(store)
    conversations = ConversationStore(store)
    limiter = RateLimiter()
    model = provider or Ollama()
    api = FastAPI(title='AI Knowledge Assistant', version='0.4.2')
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

    def browser_guard(request):
        origin = request.headers.get('origin')
        expected = f'{request.url.scheme}://{request.url.netloc}'
        if (request.headers.get('x-knowledge-client') != 'browser'
                or request.headers.get('sec-fetch-site') == 'cross-site'
                or (origin is not None and origin != expected)):
            raise HTTPException(403, 'Cross-origin browser request rejected.')

    def session_token(request, credentials):
        if credentials:
            return credentials.credentials
        token = request.cookies.get(SESSION_COOKIE, '')
        if token and request.method not in {'GET', 'HEAD', 'OPTIONS'}:
            browser_guard(request)
        return token

    def authenticated(request, credentials):
        user = auth.identify(session_token(request, credentials))
        expected = request.headers.get('x-workspace')
        if not user or (expected and expected != user.workspace):
            raise HTTPException(401, 'Sign in again. Your session is missing, changed or expired.')
        return user

    def identity(request: Request, credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
        return authenticated(request, credentials)

    def workspace(request: Request, credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
        if allow_legacy and credentials and len(credentials.credentials) <= 128:
            owner = store.identify(credentials.credentials)
            if owner:
                return owner
        return authenticated(request, credentials).workspace

    def browser_result(result, body, request, response):
        if not body.browser_session:
            return result
        response.set_cookie(SESSION_COOKIE, result['token'], httponly=True,
                            secure=request.url.scheme == 'https', samesite='strict',
                            path='/api', max_age=REMEMBER_SECONDS if body.remember_me else None)
        return {key: value for key, value in result.items() if key != 'token'}

    @api.post('/api/auth/register', status_code=201)
    def register(body: Registration, request: Request, response: Response):
        if body.browser_session:
            browser_guard(request)
        auth_limit(request)
        try:
            result = auth.register(body.username, body.password, body.legacy_token, body.remember_me and body.browser_session)
        except AuthError as exc:
            logger.info('registration rejected')
            raise HTTPException(400, str(exc)) from exc
        logger.info('account registered')
        return browser_result(result, body, request, response)

    @api.post('/api/auth/login')
    def login(body: Credentials, request: Request, response: Response):
        if body.browser_session:
            browser_guard(request)
        auth_limit(request)
        try:
            result = auth.login(body.username, body.password, body.remember_me and body.browser_session)
        except AuthError as exc:
            logger.info('login rejected')
            raise HTTPException(401, str(exc)) from exc
        logger.info('login succeeded')
        return browser_result(result, body, request, response)

    @api.get('/api/auth/me')
    def me(user=Depends(identity)):
        return {'username': user.username, 'workspace': user.workspace, 'expires_at': user.expires_at}

    @api.post('/api/auth/import-workspace')
    def import_workspace(body: WorkspaceImport, user=Depends(identity)):
        check_limit(('import', user.workspace), 5)
        try:
            moved = auth.import_workspace(user, body.legacy_token)
        except AuthError as exc:
            raise HTTPException(400, str(exc)) from exc
        logger.info('legacy workspace imported')
        return {'documents': moved}

    @api.post('/api/auth/logout', status_code=204)
    def logout(body: Logout, request: Request, response: Response, user=Depends(identity), credentials=Depends(bearer)):
        auth.revoke(session_token(request, credentials), user, body.all_sessions)
        if not credentials:
            response.delete_cookie(SESSION_COOKIE, path='/api', httponly=True, samesite='strict',
                                   secure=request.url.scheme == 'https')
        logger.info('session revoked')

    @api.get('/api/health')
    def health():
        status = model_status(model)
        return {'status': 'ok', 'ollama_enabled': status['chat_ready'], 'ai': status, 'database': getattr(store, 'backend', 'sqlite')}

    if allow_legacy:
        @api.post('/api/workspaces', status_code=201)
        def new_workspace():
            return {'token': store.create_workspace()}

    @api.get('/api/conversations')
    def list_conversations(user=Depends(identity)):
        return conversations.list(user.workspace)

    @api.get('/api/conversations/{chat_id}')
    def get_conversation(chat_id: UUID, user=Depends(identity)):
        result = conversations.get(user.workspace, chat_id)
        if result is None:
            raise HTTPException(404, 'Conversation not found.')
        return result

    @api.put('/api/conversations/{chat_id}')
    def save_conversation(chat_id: UUID, body: ConversationSnapshot, user=Depends(identity)):
        check_limit(('history', user.workspace), 120)
        try:
            return conversations.save(user.workspace, chat_id, body)
        except HistoryConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @api.delete('/api/conversations', status_code=204)
    def clear_conversations(user=Depends(identity)):
        conversations.delete(user.workspace)

    @api.delete('/api/conversations/{chat_id}', status_code=204)
    def delete_conversation(chat_id: UUID, user=Depends(identity)):
        if not conversations.delete(user.workspace, chat_id):
            raise HTTPException(404, 'Conversation not found.')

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
