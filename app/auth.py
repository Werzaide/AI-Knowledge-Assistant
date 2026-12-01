"""Account credentials and opaque, revocable sessions for both database backends."""
import re
import secrets
import time
from dataclasses import dataclass
from threading import Lock
from uuid import uuid4

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError, InvalidHashError

from .store import digest

SESSION_SECONDS = 24 * 60 * 60
REMEMBER_SECONDS = 30 * SESSION_SECONDS
USERNAME = re.compile(r'[a-z0-9][a-z0-9_.-]{2,31}\Z')
HASHER = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=2)
SCHEMA = (
    """CREATE TABLE IF NOT EXISTS accounts (
        workspace TEXT PRIMARY KEY REFERENCES workspaces(id) ON DELETE CASCADE,
        username TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS sessions (
        token_hash TEXT PRIMARY KEY,
        workspace TEXT NOT NULL REFERENCES accounts(workspace) ON DELETE CASCADE,
        expires_at BIGINT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS sessions_workspace ON sessions(workspace)",
    "CREATE INDEX IF NOT EXISTS sessions_expiry ON sessions(expires_at)",
)


@dataclass(frozen=True)
class Identity:
    workspace: str
    username: str
    expires_at: int


class AuthError(ValueError):
    pass


class AuthStore:
    def __init__(self, store):
        self.store = store
        self.postgres = getattr(store, 'backend', '') == 'postgresql'
        with store.connect() as db:
            for statement in SCHEMA:
                db.execute(statement)
        self.dummy_hash = HASHER.hash(secrets.token_urlsafe(32))

    def execute(self, db, sql, args=()):
        return db.execute(sql.replace('?', '%s') if self.postgres else sql, args)

    def lock_workspace(self, db, workspace):
        if self.postgres:
            self.execute(db, 'SELECT id FROM workspaces WHERE id=? FOR UPDATE', (workspace,))
        else:
            db.execute('BEGIN IMMEDIATE')

    def issue(self, db, workspace, username, remember=False):
        now = int(time.time())
        token = secrets.token_urlsafe(32)
        expiry = now + (REMEMBER_SECONDS if remember else SESSION_SECONDS)
        self.execute(db, 'DELETE FROM sessions WHERE expires_at<=?', (now,))
        # Cap active sessions per account (oldest sessions are revoked first).
        self.execute(db, '''
            DELETE FROM sessions WHERE token_hash IN (
                SELECT token_hash FROM sessions WHERE workspace=?
                ORDER BY expires_at DESC,token_hash OFFSET 9
            )
        ''' if self.postgres else '''
            DELETE FROM sessions WHERE token_hash IN (
                SELECT token_hash FROM sessions WHERE workspace=?
                ORDER BY expires_at DESC,token_hash LIMIT -1 OFFSET 9
            )
        ''', (workspace,))
        self.execute(db, 'INSERT INTO sessions VALUES (?,?,?)',
                     (digest(token.encode()), workspace, expiry))
        return {'token': token, 'username': username, 'expires_at': expiry, 'workspace': workspace}

    def register(self, username, password, legacy_token=None, remember=False):
        username = username.strip().lower()
        if not USERNAME.fullmatch(username):
            raise AuthError('Use a username of 3–32 letters, digits, dots, underscores or hyphens.')
        if not 12 <= len(password) <= 128:
            raise AuthError('Use a password of 12–128 characters.')
        password_hash = HASHER.hash(password)
        with self.store.connect() as db:
            if legacy_token:
                old_hash = digest(legacy_token.encode())
                row = self.execute(db, 'SELECT id FROM workspaces WHERE token_hash=?', (old_hash,)).fetchone()
                if not row:
                    raise AuthError('The old workspace token is invalid or already claimed.')
                workspace = row['id']
                self.lock_workspace(db, workspace)
                # Recheck after acquiring the write lock to prevent concurrent claims.
                row = self.execute(db, 'SELECT id FROM workspaces WHERE id=? AND token_hash=?',
                                   (workspace, old_hash)).fetchone()
                if not row:
                    raise AuthError('The old workspace token is invalid or already claimed.')
                self.execute(db, 'UPDATE workspaces SET token_hash=? WHERE id=?',
                             (digest(secrets.token_bytes(32)), workspace))
            else:
                workspace = uuid4().hex
                self.execute(db, 'INSERT INTO workspaces VALUES (?,?)',
                             (workspace, digest(secrets.token_bytes(32))))
            result = self.execute(db, '''
                INSERT INTO accounts(workspace,username,password_hash) VALUES (?,?,?)
                ON CONFLICT DO NOTHING
            ''', (workspace, username, password_hash))
            if result.rowcount != 1:
                raise AuthError('Unable to register with this username or workspace.')
            return self.issue(db, workspace, username, remember)

    def login(self, username, password, remember=False):
        username = username.strip().lower()
        with self.store.connect() as db:
            row = self.execute(db, 'SELECT * FROM accounts WHERE username=?', (username,)).fetchone()
        try:
            verified = HASHER.verify(row['password_hash'] if row else self.dummy_hash, password)
        except (VerificationError, InvalidHashError):
            verified = False
        if not row or not verified:
            raise AuthError('Invalid username or password.')
        with self.store.connect() as db:
            self.lock_workspace(db, row['workspace'])
            return self.issue(db, row['workspace'], username, remember)

    def import_workspace(self, identity, legacy_token):
        """Move documents into an existing account, proving ownership by the old secret."""
        old_hash = digest(legacy_token.encode())
        with self.store.connect() as db:
            if not self.postgres:
                db.execute('BEGIN IMMEDIATE')
            old = self.execute(db, 'SELECT id FROM workspaces WHERE token_hash=?', (old_hash,)).fetchone()
            if not old or old['id'] == identity.workspace:
                raise AuthError('Invalid or already imported workspace token.')
            source = old['id']
            if self.postgres:
                for workspace in sorted((source, identity.workspace)):
                    self.lock_workspace(db, workspace)
            old = self.execute(db, 'SELECT id FROM workspaces WHERE id=? AND token_hash=?',
                               (source, old_hash)).fetchone()
            claimed = self.execute(db, 'SELECT workspace FROM accounts WHERE workspace=?', (source,)).fetchone()
            if not old or claimed:
                raise AuthError('Invalid or already imported workspace token.')
            total = self.execute(db, 'SELECT count(*) AS n FROM documents WHERE workspace IN (?,?)',
                                 (source, identity.workspace)).fetchone()['n']
            if total > 50:
                raise AuthError('Import would exceed the 50-document workspace limit.')
            duplicate = self.execute(db, '''
                SELECT 1 FROM documents a JOIN documents b ON a.digest=b.digest
                WHERE a.workspace=? AND b.workspace=? LIMIT 1
            ''', (source, identity.workspace)).fetchone()
            if duplicate:
                raise AuthError('Duplicate documents exist in both workspaces. Resolve duplicates before importing.')
            moved = self.execute(db, 'UPDATE documents SET workspace=? WHERE workspace=?',
                                 (identity.workspace, source)).rowcount
            self.execute(db, 'DELETE FROM workspaces WHERE id=?', (source,))
            return moved

    def identify(self, token):
        if not token or len(token) > 128:
            return None
        with self.store.connect() as db:
            row = self.execute(db, '''
                SELECT s.workspace,a.username,s.expires_at FROM sessions s
                JOIN accounts a ON a.workspace=s.workspace
                WHERE s.token_hash=? AND s.expires_at>?
            ''', (digest(token.encode()), int(time.time()))).fetchone()
        return Identity(**dict(row)) if row else None

    def revoke(self, token, identity, all_sessions=False):
        with self.store.connect() as db:
            self.lock_workspace(db, identity.workspace)
            if all_sessions:
                self.execute(db, 'DELETE FROM sessions WHERE workspace=?', (identity.workspace,))
            else:
                self.execute(db, 'DELETE FROM sessions WHERE token_hash=? AND workspace=?',
                             (digest(token.encode()), identity.workspace))


class RateLimiter:
    """Bounded, process-local fixed-window limits; not a distributed abuse defense."""
    def __init__(self, max_keys=4096):
        self.entries = {}
        self.max_keys = max_keys
        self.lock = Lock()

    def allow(self, key, limit, seconds=60):
        now = time.monotonic()
        with self.lock:
            self.entries = {k: v for k, v in self.entries.items() if v[0] > now}
            deadline, count = self.entries.get(key, (now + seconds, 0))
            if count >= limit or (key not in self.entries and len(self.entries) >= self.max_keys):
                return False
            self.entries[key] = (deadline, count + 1)
            return True
