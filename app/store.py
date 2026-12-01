import hashlib
import json
import math
import re
import secrets
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

SCHEMA = '''
CREATE TABLE IF NOT EXISTS workspaces (id TEXT PRIMARY KEY, token_hash TEXT UNIQUE NOT NULL);
CREATE TABLE IF NOT EXISTS documents (id TEXT PRIMARY KEY, workspace TEXT NOT NULL REFERENCES workspaces(id), filename TEXT NOT NULL, digest TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(workspace, digest));
CREATE TABLE IF NOT EXISTS chunks (id INTEGER PRIMARY KEY, document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE, page INTEGER, text TEXT NOT NULL, embedding TEXT, embedding_model TEXT);
CREATE VIRTUAL TABLE IF NOT EXISTS search_index USING fts5(text, content='chunks', content_rowid='id', tokenize='porter unicode61');
CREATE TRIGGER IF NOT EXISTS chunks_insert AFTER INSERT ON chunks BEGIN INSERT INTO search_index(rowid, text) VALUES (new.id, new.text); END;
CREATE TRIGGER IF NOT EXISTS chunks_delete AFTER DELETE ON chunks BEGIN INSERT INTO search_index(search_index, rowid, text) VALUES ('delete', old.id, old.text); END;
CREATE INDEX IF NOT EXISTS documents_workspace ON documents(workspace);
CREATE INDEX IF NOT EXISTS chunks_document ON chunks(document_id);
'''
STOP = set('a an the is are was were do does did how what which when where who why of in on for to from and or with can could should would tell me about please it its be i you your our this that de da do das dos e o os as um uma qual quais como que para em por é são'.split())


def digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def terms(question):
    return list(dict.fromkeys(t for t in re.findall(r'[^\W_]+', question.lower()) if t not in STOP))[:24]


def cosine(a, b):
    if len(a) != len(b):
        return 0.0
    denom = math.sqrt(sum(x*x for x in a) * sum(y*y for y in b))
    return sum(x*y for x, y in zip(a, b)) / denom if denom else 0.0


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        try:
            with db:
                yield db
        finally:
            db.close()

    def create_workspace(self):
        token, workspace = secrets.token_urlsafe(32), uuid4().hex
        with self.connect() as db:
            db.execute('INSERT INTO workspaces VALUES (?, ?)', (workspace, digest(token.encode())))
        return token

    def identify(self, token):
        with self.connect() as db:
            row = db.execute('SELECT id FROM workspaces WHERE token_hash=?', (digest(token.encode()),)).fetchone()
        return row['id'] if row else None

    def add(self, workspace, filename, data, chunks, vectors=None, model=None):
        doc_id = uuid4().hex
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT count(*) FROM documents WHERE workspace=?', (workspace,)).fetchone()[0] >= 50:
                raise ValueError('Workspace limit: 50 documents.')
            try:
                db.execute('INSERT INTO documents(id, workspace, filename, digest) VALUES (?, ?, ?, ?)', (doc_id, workspace, filename, digest(data)))
            except sqlite3.IntegrityError as exc:
                raise ValueError('This document is already indexed.') from exc
            db.executemany('INSERT INTO chunks(document_id,page,text,embedding,embedding_model) VALUES (?,?,?,?,?)', [(doc_id, c.page, c.text, json.dumps(vectors[i]) if vectors else None, model if vectors else None) for i, c in enumerate(chunks)])
        return {'id': doc_id, 'filename': filename, 'chunks': len(chunks), 'semantic': bool(vectors)}

    def list(self, workspace):
        with self.connect() as db:
            return [dict(row) for row in db.execute('SELECT d.id,d.filename,d.created_at,count(c.id) AS chunks, count(c.embedding) AS embedded_chunks FROM documents d LEFT JOIN chunks c ON c.document_id=d.id WHERE d.workspace=? GROUP BY d.id ORDER BY d.created_at DESC,d.id', (workspace,))]

    def delete(self, workspace, doc_id):
        with self.connect() as db:
            return db.execute('DELETE FROM documents WHERE id=? AND workspace=?', (doc_id, workspace)).rowcount == 1

    def search(self, workspace, question, vector=None, model=None, limit=5, document_id=None):
        words = terms(question)
        lexical, semantic = [], []
        with self.connect() as db:
            if words:
                # Only tokens constructed from alphanumeric words enter the FTS expression.
                query = ' OR '.join('"' + word + '"' for word in words)
                lexical = [dict(row) for row in db.execute('SELECT c.id,c.page,c.text,d.filename,d.id AS document_id FROM search_index JOIN chunks c ON c.id=search_index.rowid JOIN documents d ON d.id=c.document_id WHERE search_index MATCH ? AND d.workspace=? AND (? IS NULL OR d.id=?) ORDER BY bm25(search_index),c.id LIMIT 30', (query, workspace, document_id, document_id))]
            if vector:
                for row in db.execute('SELECT c.id,c.page,c.text,c.embedding,d.filename,d.id AS document_id FROM chunks c JOIN documents d ON d.id=c.document_id WHERE d.workspace=? AND c.embedding_model=? AND (? IS NULL OR d.id=?)', (workspace, model, document_id, document_id)):
                    item = dict(row)
                    score = cosine(vector, json.loads(item.pop('embedding')))
                    if score >= 0.45:
                        semantic.append((score, item))
                semantic.sort(key=lambda pair: (-pair[0], pair[1]['id']))
        # Reciprocal rank fusion combines scores without assuming comparable scales.
        scores, items = {}, {}
        for ranking in [lexical, [item for _, item in semantic[:30]]]:
            for rank, item in enumerate(ranking, 1):
                key = item['id']
                items[key] = item
                scores[key] = scores.get(key, 0) + 1 / (60 + rank)
        return [items[key] for key in sorted(scores, key=lambda key: (-scores[key], key))[:limit]]


    def document_chunks(self, workspace, document_id):
        with self.connect() as db:
            return [dict(row) for row in db.execute(
                'SELECT c.id,c.page,c.text,d.filename,d.id AS document_id FROM chunks c JOIN documents d ON d.id=c.document_id WHERE d.workspace=? AND d.id=? ORDER BY c.id',
                (workspace, document_id))]

    def set_embeddings(self, workspace, document_id, chunks, vectors, model):
        if len(chunks) != len(vectors):
            raise ValueError('Embedding count does not match passage count.')
        with self.connect() as db:
            for chunk, vector in zip(chunks, vectors):
                db.execute(
                    'UPDATE chunks SET embedding=?,embedding_model=? WHERE id=? AND document_id IN (SELECT id FROM documents WHERE workspace=? AND id=?)',
                    (json.dumps(vector), model, chunk['id'], workspace, document_id))
