"""Copy an existing SQLite database into an empty PostgreSQL database."""
import argparse
import json
import os
import sqlite3
from pathlib import Path

from .auth import AuthStore
from .conversations import ConversationStore
from .postgres import PostgresStore, vector_literal


def migrate(source, target):
    path = Path(source).resolve()
    if not path.is_file():
        raise FileNotFoundError('SQLite source does not exist.')
    counts = {}
    AuthStore(target)
    ConversationStore(target)
    # Read a consistent snapshot; the source database is never modified.
    with sqlite3.connect(path.as_uri() + '?mode=ro', uri=True) as src:
        src.row_factory = sqlite3.Row
        src.execute('BEGIN')
        with target.connect() as dst:
            dst.execute('LOCK TABLE workspaces, documents, chunks IN ACCESS EXCLUSIVE MODE')
            if dst.execute('SELECT EXISTS(SELECT 1 FROM workspaces) OR EXISTS(SELECT 1 FROM documents) OR EXISTS(SELECT 1 FROM chunks) AS occupied').fetchone()['occupied']:
                raise ValueError('Target database must be empty. No data was copied.')
            for table, columns, statement in (
                ('workspaces', 'id,token_hash', 'INSERT INTO workspaces(id,token_hash) VALUES (%s,%s)'),
                ('documents', 'id,workspace,filename,digest,created_at', 'INSERT INTO documents(id,workspace,filename,digest,created_at) VALUES (%s,%s,%s,%s,%s::timestamp AT TIME ZONE \'UTC\')'),
                ('chunks', 'id,document_id,page,text,embedding,embedding_model', 'INSERT INTO chunks(id,document_id,page,text,embedding,embedding_model) VALUES (%s,%s,%s,%s,%s::vector,%s)'),
            ):
                count = 0
                # Table and column names are fixed constants, not input.
                rows = src.execute(f'SELECT {columns} FROM {table}')
                with dst.cursor() as cursor:
                    while batch := rows.fetchmany(200):
                        values = []
                        for row in batch:
                            item = list(row)
                            if table == 'chunks' and item[4] is not None:
                                item[4] = vector_literal(json.loads(item[4]))
                            values.append(tuple(item))
                        cursor.executemany(statement, values)
                        count += len(values)
                counts[table] = count
            if src.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='accounts'").fetchone():
                accounts = src.execute('SELECT workspace,username,password_hash FROM accounts')
                count = 0
                with dst.cursor() as cursor:
                    while batch := accounts.fetchmany(200):
                        cursor.executemany('INSERT INTO accounts(workspace,username,password_hash) VALUES (%s,%s,%s)', [tuple(row) for row in batch])
                        count += len(batch)
                counts['accounts'] = count
            if src.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='conversations'").fetchone():
                rows = src.execute('SELECT workspace,id,title,payload,revision,updated_at FROM conversations')
                count = 0
                with dst.cursor() as cursor:
                    while batch := rows.fetchmany(100):
                        cursor.executemany('INSERT INTO conversations(workspace,id,title,payload,revision,updated_at) VALUES (%s,%s,%s,%s,%s,%s)', [tuple(row) for row in batch])
                        count += len(batch)
                counts['conversations'] = count
            dst.execute("SELECT setval(pg_get_serial_sequence('chunks','id'), COALESCE(max(id),1), count(*)>0) FROM chunks")
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', default='data/knowledge.db')
    args = parser.parse_args()
    url = os.getenv('DATABASE_URL')
    if not url:
        parser.error('Set DATABASE_URL before migrating.')
    try:
        if not Path(args.source).is_file():
            raise FileNotFoundError('SQLite source does not exist.')
        counts = migrate(args.source, PostgresStore(url))
    except (ValueError, FileNotFoundError) as exc:
        parser.exit(1, str(exc) + '\n')
    print(json.dumps(counts, indent=2))


if __name__ == '__main__':
    main()
