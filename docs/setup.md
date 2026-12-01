# Setup

## Windows

Run `BuildLauncher.cmd` once. It uses the Windows .NET Framework C# compiler to produce `KnowledgeAssistant.exe` in the repository root and a desktop shortcut. Keep the executable in that folder; it is a launcher, not a standalone distribution. No extra compiler installation is normally required. If compilation fails, use `Start.cmd`.

Both launchers use the same startup script. On first run, choose the database you already use. PostgreSQL requires Docker Desktop and its original database password; SQLite does not require Docker. The password is saved using Windows DPAPI for the current Windows user, in the ignored `data/launcher/` directory. Never share that directory or database files.

The launcher installs missing project dependencies, rebuilds changed frontend files, starts local services and opens the browser. Install Python and Node.js first; Ollama and its models are installed separately. Press Ctrl+C in the console to stop the server. Docker and Ollama may remain running.

To update, stop the server, run `git pull` and launch again. Reconfigure with:

```powershell
.\KnowledgeAssistant.exe -Configure
# Or:
.\Start.cmd -Configure
```

If port 8000 is in use, stop the previous server. Keep the same browser hostname to retain cookies. Do not select SQLite to troubleshoot a PostgreSQL connection: the databases are separate.

## Manual setup

Requires Python 3.11/3.12 and Node.js 22 LTS. Create and activate a virtual environment:

```bash
python -m venv .venv
```

Windows: `.\.venv\Scripts\Activate.ps1`. Linux/macOS: `source .venv/bin/activate`.

```bash
python -m pip install -r requirements.txt
npm --prefix frontend install
npm --prefix frontend run build
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

For hot reload, run `npm --prefix frontend run dev` in another terminal. API docs are at <http://localhost:8000/docs>. Alternatively, `docker compose up --build` runs the application with persistent SQLite storage.

## PostgreSQL

The default database is SQLite. For local PostgreSQL, start Docker Desktop and set the original password (or choose a strong one for a new volume):

```powershell
$env:POSTGRES_PASSWORD = Read-Host 'PostgreSQL password'
docker compose -f compose.postgres.yaml up -d --wait
$encoded = [Uri]::EscapeDataString($env:POSTGRES_PASSWORD)
$env:DATABASE_URL = "postgresql://knowledge:$encoded@127.0.0.1:5433/knowledge"
```

The service uses a persistent volume and includes pgvector. Never regenerate the password for an existing volume. A failed connection does not silently fall back to SQLite. For external PostgreSQL, set DATABASE_URL manually and ensure pgvector is available.

Optional one-time migration into an empty PostgreSQL database (stop the app first):

```powershell
Copy-Item data\knowledge.db data\knowledge.backup.db
python -m app.migrate --source data/knowledge.db
```

Migration preserves documents, embeddings, accounts and saved conversations, not active sessions. Do not repeat it or delete the original database. The databases are not synchronized. `/api/health` reports the active backend.

## Ollama

Set OLLAMA_CHAT_MODEL, OLLAMA_EMBED_MODEL or OLLAMA_URL to customize the local model service. Only use trusted endpoints. ENABLE_OLLAMA=0 disables model usage. Click Refresh after starting Ollama; use Reindex on existing documents to add embeddings.
