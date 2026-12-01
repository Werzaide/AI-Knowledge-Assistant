# Database configuration

SQLite remains the default. PostgreSQL is selected when DATABASE_URL is set, and the server fails on connection errors rather than silently switching databases.

## Local PostgreSQL on Windows

For an existing local database, [Start.cmd](launcher.md) can start the same Docker service and remember the original password securely. The following commands remain available for manual setup and initial migration.

Install Docker Desktop and start its engine. Stop Uvicorn before migrating. From the repository root in PowerShell:

```powershell
$env:POSTGRES_PASSWORD = [guid]::NewGuid().ToString("N")
docker compose -f compose.postgres.yaml up -d --wait
$env:DATABASE_URL = "postgresql://knowledge:$($env:POSTGRES_PASSWORD)@127.0.0.1:5433/knowledge"
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Save the generated password securely: the PostgreSQL volume keeps its initial password. Reuse that same password on subsequent launches. Do not generate a new password for an existing volume.

This development database listens on loopback only. The image includes pgvector and the application creates its schema and extension on first connection. For an existing managed PostgreSQL instance, have the administrator enable pgvector before starting the application.

## Migrate existing documents

Stop the application and make a backup of the SQLite database first. For the default location:

```powershell
Copy-Item data\knowledge.db data\knowledge.backup.db
.\.venv\Scripts\python.exe -m app.migrate --source data/knowledge.db
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Migration copies workspace IDs, token hashes, document IDs, text, page references, timestamps and existing embeddings in a single transaction. It refuses to copy into a non-empty database. It does not delete or modify the source. Keep using the same browser and port to retain workspace access and browser-stored conversations. The health endpoint reports the active database.

If starting from scratch, skip migration and start the application directly. To return to SQLite, stop the server, remove DATABASE_URL from the environment, and restart; documents added to PostgreSQL are not synchronized back automatically.

```powershell
Remove-Item Env:DATABASE_URL -ErrorAction SilentlyContinue
```

## Retrieval design

PostgreSQL uses a stored tsvector column and GIN index for full-text search, with English stemming. Semantic retrieval uses pgvector's cosine-distance operator. Candidates are filtered by workspace, selected document, embedding model and vector dimensions before distance calculation. Reciprocal rank fusion combines lexical and semantic ranks. Unlike SQLite, PostgreSQL computes cosine distances inside the database rather than sending each stored vector to Python.

The implementation uses exact vector search rather than HNSW or IVFFlat. This supports different embedding dimensions without requiring a fixed-dimensional index and is appropriate for the small workspace limit. No performance gain is claimed without measurement. Approximate indexes, connection pooling and schema-versioned migrations are future work.

## Integration tests

Use a separate disposable PostgreSQL database with pgvector installed. Set TEST_DATABASE_URL to its DSN, then run:

```bash
python -m pytest -q
```

Tests create and delete dedicated temporary schemas. Never point test configuration at a production database. GitHub Actions starts a separate pgvector service for these tests.
