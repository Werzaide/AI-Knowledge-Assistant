import os
from pathlib import Path

from .store import Store


def open_store(db_path=None):
    if db_path is not None:
        return Store(db_path)
    url = os.getenv('DATABASE_URL', '').strip()
    if url:
        from .postgres import PostgresStore
        return PostgresStore(url)
    return Store(os.getenv('DATABASE_PATH') or str(Path(__file__).resolve().parents[1] / 'data' / 'knowledge.db'))
