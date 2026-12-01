# Windows launcher

Double-click Start.cmd in the repository root, or run it from a terminal. Python 3.11/3.12 and Node.js 22 LTS must already be installed. For PostgreSQL, install Docker Desktop. Ollama and its models are optional.

On the first launch, choose the database you already use. If you have been using PostgreSQL, choose option 1 and enter the original PostgreSQL password from database setup (not your account password). The launcher uses the same compose.postgres.yaml, project directory, port and volume. Do not select SQLite to fix a PostgreSQL connection error: its data is separate. The launcher never resets a volume or runs a migration.

The launcher creates the virtual environment if needed, installs dependencies and rebuilds the frontend when source files change. It starts Docker Desktop if needed, starts the PostgreSQL service, checks the database connection, attempts to start the local Ollama server if installed, starts Uvicorn and opens http://localhost:8000 once the expected database is ready. It does not download Ollama models automatically.

Configuration and dependency fingerprints are kept in the ignored data/launcher directory. The PostgreSQL password is encrypted with Windows DPAPI using Export-Clixml on a SecureString. The saved credential is usable only under the same Windows account on the same machine; it is not protection against malware running as that user. It is passed to the local database through environment variables, not command-line arguments. Never publish this directory, or the database files.

For subsequent starts, double-click Start.cmd. No password prompt is needed for a successfully configured PostgreSQL database. The launcher's console remains open while the server runs; use Ctrl+C to stop the server. Docker and Ollama can remain running. To change the database or re-enter the PostgreSQL password, run:

```powershell
.\Start.cmd -Configure
```

The launcher does not pull changes automatically. Run git pull when you want to update, then launch again. If you use a custom external PostgreSQL endpoint or custom SQLite path, use the manual instructions instead. For browser session continuity, use the same hostname and port as before (localhost and 127.0.0.1 have separate browser cookies).
