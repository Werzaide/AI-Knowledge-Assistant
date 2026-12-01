# AI Knowledge Assistant

A local document assistant that combines keyword search, optional semantic retrieval and language-model answers with source citations. It supports PDF, DOCX, Markdown and text files.

The React interface supports multiple conversations, document selection, light and dark themes, model status and streamed responses. Documents are stored locally using SQLite or PostgreSQL with pgvector; no paid AI API is required.

## Quick start on Windows

Install Python 3.11 or 3.12 and Node.js 22 LTS. Clone the repository and double-click **Start.cmd**. On the first run, choose the existing database (PostgreSQL or SQLite). For PostgreSQL, enter the original database password once; Windows encrypts and remembers it locally. Docker Desktop is required for PostgreSQL, and Ollama is optional.

The launcher prepares dependencies, builds the frontend when needed, starts the selected local services and opens the application in your browser. Later launches reuse the same database. See [Windows launcher](docs/launcher.md) for reconfiguration and troubleshooting.

## Manual setup

Requires Python 3.11 or 3.12 and Node.js 22 LTS (with npm). In PowerShell, from the project directory:

```powershell
git clone https://github.com/Werzaide/AI-Knowledge-Assistant.git
cd AI-Knowledge-Assistant
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm.cmd --prefix frontend install
npm.cmd --prefix frontend run build
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

If you have already cloned the project and created the virtual environment, run `git pull`, reinstall Python dependencies, rebuild the frontend and restart Uvicorn. Existing workspaces can be claimed when registering an account.

On Linux/macOS, use `python3 -m venv .venv`, `source .venv/bin/activate`, `python -m pip install -r requirements.txt`, and `npm` instead of `npm.cmd`. Start Uvicorn with `python -m uvicorn app.main:app --host 127.0.0.1 --port 8000`.

Open <http://127.0.0.1:8000>. Build the React frontend before starting the server. Create an account on first launch; an existing workspace token is automatically offered for import in the same browser. Existing accounts can import an unclaimed workspace from their Account menu. Remember me keeps the browser session active for up to 30 days.

### Enable local AI

Install [Ollama](https://ollama.com/download) and start it. In a separate terminal:

```bash
ollama pull qwen2.5:3b
ollama pull nomic-embed-text
```

The backend automatically checks whether Ollama is reachable and the configured models are installed. Click **Refresh** in the UI after the downloads finish. The assistant uses Ollama automatically when available and falls back to source excerpts when it is unavailable. No server restart is needed in automatic mode. Click **Reindex** beside previously uploaded documents to generate embeddings for their existing passages.

The default models and endpoint are configurable with `OLLAMA_CHAT_MODEL`, `OLLAMA_EMBED_MODEL` and `OLLAMA_URL` (default: `http://localhost:11434`). Set `ENABLE_OLLAMA=0` to explicitly disable AI; the default is `auto`. Only configure endpoints you trust: text is sent to the configured model service.

### Try it

Upload `examples/documents/leave-policy.txt` and ask **How many annual leave days do employees receive?** The retrieved evidence contains the answer (25 working days).

For a broad question, upload your own CV, select it, and ask **Based on my CV, what jobs could I apply for?** Local AI is needed to generate recommendations. Automatic document analysis includes the full context of small documents and a bounded sample of longer ones; the UI indicates when context is truncated. The model must cite source evidence and label recommendations as inferences. It does not search for current job openings.

The interface streams preliminary text and validates citation numbers at completion. Common grouped citations are normalized. Out-of-range citations trigger one retry; if they remain invalid or generation fails, source excerpts are shown instead. Answers without numbered citations are displayed as unverified, with the retrieved evidence and an explicit warning. Valid citation numbers do not guarantee factual correctness.

## PostgreSQL and pgvector

SQLite works without extra configuration. For PostgreSQL setup, native vector search and migration of existing local documents, see [database setup](docs/database.md). The API health endpoint reports the selected database.

## AI evaluation

Run `python -m examples.benchmark` for the labeled keyword baseline. Compare keyword, semantic and hybrid retrieval, then evaluate installed Ollama models using the same evidence. Reports include retrieval metrics, latency, citation checks, answer-match heuristics and a human-review CSV. See [evaluation guide](docs/evaluation.md) for commands, methodology and limitations.

## Development

FastAPI serves the built frontend. To develop the React interface with hot reload, run Uvicorn on port 8000 in one terminal and the following in a second terminal:

```bash
npm --prefix frontend run dev
```

Open the URL printed by Vite. Its local development proxy forwards `/api` to FastAPI. API documentation is available at <http://127.0.0.1:8000/docs>.

```text
app/             FastAPI, retrieval, document parsing, SQLite and Ollama
frontend/src/    React and TypeScript
static/          Frontend build instructions
examples/        Fictional documents and retrieval evaluation
tests/           API and pipeline tests
docs/            Design and security notes
```

### Docker

```bash
docker compose up --build
```

The image builds the React application and serves it via FastAPI. SQLite is persisted in a named volume by default. To use host Ollama, ensure it is reachable from the container (default `http://host.docker.internal:11434`). Do not expose the Ollama service to the public internet.

### Tests

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
python -m examples.evaluate
npm --prefix frontend run build
```

GitHub Actions runs the frontend build, API tests, PostgreSQL integration tests and small retrieval evaluation. Model tests simulate Ollama responses; real model quality and speed depend on the machine and model. The original evaluation is a smoke test; the separate labeled benchmark supports retrieval and model comparisons without claiming general accuracy.

## Scope and privacy

This is a local development prototype, not a production service. Accounts use Argon2id password hashing and expiring, revocable bearer sessions. Document access is scoped to the account; process-local rate limits reduce abuse. Conversation history (including source excerpts) is saved in the account database and can be reopened or deleted after signing in again. Deleting a document does not automatically delete historical excerpts; remove the corresponding conversations separately. See [security notes](docs/security.md) for the threat model and upgrade instructions.

The model has no executable tools, but prompt injection can still affect output. There is no OCR for scanned PDFs, and there is no guarantee of accurate generated answers. See [design notes](docs/design.md) for limitations.
