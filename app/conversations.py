"""Account-scoped conversation snapshots with optimistic concurrency control."""
import json
import time
from uuid import UUID

from pydantic import BaseModel, Field
from typing import Literal

MAX_CONVERSATIONS = 100
MAX_SNAPSHOT_BYTES = 2 * 1024 * 1024


class SourceSnapshot(BaseModel):
    number: int = Field(ge=1, le=30)
    filename: str = Field(max_length=200)
    page: int | None = None
    text: str = Field(max_length=12000)


class AnswerSnapshot(BaseModel):
    answer: str = Field(max_length=100000)
    sources: list[SourceSnapshot] = Field(max_length=10)
    mode: Literal['generated', 'unverified', 'extractive', 'no_match']
    retrieval: str = Field(max_length=32)
    latency_ms: int = Field(ge=0)
    context_truncated: bool = False
    warning: str | None = Field(default=None, max_length=1000)


class TurnSnapshot(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    result: AnswerSnapshot


class ConversationSnapshot(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    turns: list[TurnSnapshot] = Field(max_length=30)
    revision: int = Field(default=0, ge=0)


class HistoryConflict(ValueError):
    pass


class ConversationStore:
    def __init__(self, store):
        self.store = store
        self.postgres = getattr(store, 'backend', '') == 'postgresql'
        with store.connect() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS conversations (
                    workspace TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
                    id TEXT NOT NULL, title TEXT NOT NULL, payload TEXT NOT NULL,
                    revision INTEGER NOT NULL, updated_at BIGINT NOT NULL,
                    PRIMARY KEY(workspace,id)
                )
            """)
            db.execute('CREATE INDEX IF NOT EXISTS conversations_recent ON conversations(workspace,updated_at)')

    def execute(self, db, sql, args=()):
        return db.execute(sql.replace('?', '%s') if self.postgres else sql, args)

    def lock(self, db, workspace):
        if self.postgres:
            self.execute(db, 'SELECT id FROM workspaces WHERE id=? FOR UPDATE', (workspace,))
        else:
            db.execute('BEGIN IMMEDIATE')

    def list(self, workspace):
        with self.store.connect() as db:
            return [dict(row) for row in self.execute(db, '''
                SELECT id,title,revision,updated_at FROM conversations
                WHERE workspace=? ORDER BY updated_at DESC,id
            ''', (workspace,)).fetchall()]

    def get(self, workspace, chat_id):
        with self.store.connect() as db:
            row = self.execute(db, '''
                SELECT id,title,payload,revision,updated_at FROM conversations
                WHERE workspace=? AND id=?
            ''', (workspace, str(chat_id))).fetchone()
        if not row:
            return None
        result = dict(row)
        result['turns'] = json.loads(result.pop('payload'))
        return result

    def save(self, workspace, chat_id, snapshot):
        chat_id = str(chat_id)
        payload = json.dumps([turn.model_dump() for turn in snapshot.turns], ensure_ascii=False)
        if len(payload.encode()) > MAX_SNAPSHOT_BYTES:
            raise ValueError('Conversation is too large. Start a new conversation.')
        now = time.time_ns() // 1_000_000
        with self.store.connect() as db:
            self.lock(db, workspace)
            old = self.execute(db, 'SELECT revision FROM conversations WHERE workspace=? AND id=?',
                               (workspace, chat_id)).fetchone()
            if old:
                if old['revision'] != snapshot.revision:
                    raise HistoryConflict('Conversation changed in another tab. Reopen it before saving.')
                revision = snapshot.revision + 1
                self.execute(db, '''
                    UPDATE conversations SET title=?,payload=?,revision=?,updated_at=?
                    WHERE workspace=? AND id=?
                ''', (snapshot.title, payload, revision, now, workspace, chat_id))
            else:
                if snapshot.revision != 0:
                    raise HistoryConflict('Conversation was deleted. Start a new one.')
                count = self.execute(db, 'SELECT count(*) AS n FROM conversations WHERE workspace=?',
                                     (workspace,)).fetchone()['n']
                if count >= MAX_CONVERSATIONS:
                    raise ValueError('Conversation limit reached. Delete an old conversation first.')
                revision = 1
                self.execute(db, '''
                    INSERT INTO conversations(workspace,id,title,payload,revision,updated_at)
                    VALUES (?,?,?,?,?,?)
                ''', (workspace, chat_id, snapshot.title, payload, revision, now))
        return {'id': chat_id, 'title': snapshot.title, 'turns': json.loads(payload),
                'revision': revision, 'updated_at': now}

    def delete(self, workspace, chat_id=None):
        with self.store.connect() as db:
            self.lock(db, workspace)
            if chat_id is None:
                return self.execute(db, 'DELETE FROM conversations WHERE workspace=?', (workspace,)).rowcount
            return self.execute(db, 'DELETE FROM conversations WHERE workspace=? AND id=?',
                                (workspace, str(chat_id))).rowcount
