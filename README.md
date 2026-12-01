# AI Knowledge Assistant

A local retrieval-augmented generation (RAG) application for asking questions about PDF, DOCX, Markdown and text documents. It combines full-text search, vector retrieval and local LLM responses with source citations.

## Features

- Automatic keyword and semantic retrieval, document analysis and streamed answers.
- Private user accounts and persistent conversation history.
- PostgreSQL with pgvector or SQLite.
- React interface with light and dark themes.
- Reproducible retrieval and model evaluation.

## Tech stack

Python · FastAPI · React · TypeScript · PostgreSQL · pgvector · SQLite · Ollama · Docker

## Screenshots

**Document assistant** — Main workspace with local AI and PostgreSQL enabled.

![Main workspace](docs/screenshots/dashboard.webp)

**RAG response** — An answer grounded in the sample IT security policy, with numbered citations and expandable source passages.

![RAG response with source citations](docs/screenshots/rag-answer.webp)

**Account login** — Sign-in screen with persistent session option.

<img src="docs/screenshots/login.webp" alt="Account sign-in screen" width="380">

## Quick start

**Windows:** install Python 3.11/3.12 and Node.js 22 LTS. Clone the repository:

```bash
git clone https://github.com/Werzaide/AI-Knowledge-Assistant.git
cd AI-Knowledge-Assistant
```

Double-click `BuildLauncher.cmd` once to build `KnowledgeAssistant.exe` and create a desktop shortcut. Open that shortcut to start the application. Alternatively, run `Start.cmd` directly.

Choose SQLite for a minimal setup or PostgreSQL if Docker Desktop is installed. Existing users should select their original database and reuse its database password. The launcher installs project dependencies and opens <http://localhost:8000>.

For AI-generated answers, install [Ollama](https://ollama.com/download) and pull the models:

```bash
ollama pull qwen2.5:3b
ollama pull nomic-embed-text
```

Without Ollama, the assistant returns matching document excerpts. Try uploading `examples/documents/leave-policy.txt` and asking how many annual leave days employees receive.

## Development

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
python -m examples.benchmark
```

GitHub Actions runs the frontend build, API tests, PostgreSQL integration tests, evaluation and Windows launcher build. The project is intended for local use, not public production deployment.

## Documentation

- [Setup and troubleshooting](docs/setup.md)
- [Architecture and security](docs/architecture.md)
- [AI evaluation](docs/evaluation.md)
