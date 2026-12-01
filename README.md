# AI Knowledge Assistant

A local document question-answering application. Upload PDF, DOCX, Markdown or text files, search their contents, and optionally generate answers with an Ollama language model. Responses include numbered source passages and PDF page numbers.

The application works without an API key or a language model in keyword-search mode. Documents are processed locally and their extracted text is stored in SQLite. An optional Ollama instance supplies embeddings and generated answers.

## Run locally

Python 3.11 or 3.12 is recommended. On Windows, open PowerShell in the project directory:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

On Linux or macOS:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open <http://127.0.0.1:8000>. Upload the fictional `examples/documents/leave-policy.txt` file and ask **How many annual leave days do employees receive?** The retrieved passage contains the answer (25 working days). No model is needed for this example.

FastAPI's interactive API documentation is available at <http://127.0.0.1:8000/docs>.

## Enable local AI

Install [Ollama](https://ollama.com/) and start its local service. Download the models:

```bash
ollama pull qwen2.5:3b
ollama pull nomic-embed-text
```

In PowerShell, stop the application and restart it with:

```powershell
$env:ENABLE_OLLAMA = "1"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

On Linux/macOS, set `export ENABLE_OLLAMA=1` before launching Uvicorn. Re-upload previously indexed documents to add embeddings (remove the old copy first). The default Ollama endpoint is `http://localhost:11434`; model names and the endpoint can be configured through `OLLAMA_CHAT_MODEL`, `OLLAMA_EMBED_MODEL` and `OLLAMA_URL`.

When enabled, the application combines keyword and vector search and passes retrieved passages to the model. If the model is unavailable or returns invalid citation numbers, the original excerpts are displayed instead. A generated answer may still misinterpret a valid citation; always review its sources.

## Docker

```bash
docker compose up --build
```

Open the same local URL. The Compose configuration defaults to keyword mode and persists SQLite in a named volume. To use host Ollama, set `ENABLE_OLLAMA=1` before launching Compose and ensure the Ollama service is reachable from the container at `OLLAMA_URL`. Its default address inside Compose is `http://host.docker.internal:11434`. Keep the model service private and do not expose it directly to the internet.

## Implementation

```text
app/          FastAPI, document parsing, SQLite and Ollama client
frontend/     TypeScript source
static/       Browser UI and compiled JavaScript
examples/     Fictional documents and retrieval evaluation
tests/        API and pipeline tests
docs/         Design decisions and limitations
```

The first version uses SQLite FTS5 with English stemming, optional cosine similarity over locally stored embeddings, and reciprocal rank fusion. The browser interface uses TypeScript without a framework. The compiled JavaScript is included, so running the app does not require Node.js.

To rebuild the frontend with a local TypeScript compiler (`tsc`):

```bash
tsc --project tsconfig.json
```

See [design notes](docs/design.md) for retrieval, security boundaries and planned improvements.

## Tests and evaluation

After activating the virtual environment (or using its Python executable directly):

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
python -m examples.evaluate
```

The evaluation checks top-ranked evidence for six questions across two small fictional documents and a no-match question. It is a retrieval smoke test, not a measure of model accuracy. The automated tests exercise the local API, document isolation, file validation, chunking and fallback logic; model calls are simulated.

## Scope

This is a local development prototype, not a production document service. It has bearer-token workspace isolation, not a full account system. The app does not perform OCR, verify the truth of generated answers, or defend against every prompt injection. Do not upload untrusted or confidential documents to a shared instance. The SQLite database is excluded from Git.
