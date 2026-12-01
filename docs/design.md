# Design notes

## Data flow

1. The API extracts text from an uploaded document. PDFs retain page numbers; Word documents and plain text do not have stable page numbers.
2. Each page is split into 180-word windows with 35 words of overlap. Original file bytes are not retained by the application.
3. SQLite stores the document metadata and text passages. FTS5 indexes the passages. When Ollama is enabled, embeddings and their model name are stored alongside each passage.
4. A question runs lexical search and, when possible, vector search. Reciprocal rank fusion combines the two rankings, returning up to five passages.
5. The optional chat model receives the question and retrieved evidence. NDJSON events stream evidence, provisional model text and a final result. The API normalizes common citation formats and retries once for out-of-range references. An answer with no numbered citations is labeled unverified; persistent invalid references or model failures fall back to source excerpts.

The small-corpus vector search uses exact cosine similarity, not a dedicated vector index. The similarity cutoff (0.45) and fusion constant (60) are initial heuristic settings. They should be tuned on a larger labeled corpus rather than treated as universal defaults. English stemming can hurt retrieval in other languages.

## Local security boundaries

Workspace access tokens are random and stored as SHA-256 digests in the database. Queries and deletes are scoped to the authenticated workspace. Browser output is rendered as text rather than HTML. Tokens are persisted in local storage and should be treated as credentials. The model has no executable tools, credentials or access to other workspaces. Document text is treated as untrusted evidence in the model prompt.

These controls are limited: a valid citation does not prove a claim is supported, and malicious instructions in documents can still affect generated output. The FTS index is shared across workspaces, including ranking statistics. There is no account management, token revocation, rate limiting, encryption at rest, hardened parser sandbox or secure deletion. Upload limits reduce accidental overload but are not a complete resource-exhaustion defense. Only run this version on a trusted local machine with documents you trust. When `OLLAMA_URL` is changed, document text and questions are sent to the configured endpoint; only use one you trust.

## Next steps

- Benchmark PostgreSQL exact search and consider approximate vector indexes and connection pooling for larger corpora.
- Introduce proper accounts, token rotation, upload quotas and rate limits before any public deployment.
- Expand the labeled evaluation with a larger held-out corpus, passage-level labels, multiple adversarial cases and independent human review. See [evaluation guide](evaluation.md).
- Add OCR for scanned PDFs and background indexing for large documents.

## Document analysis and interface

The health endpoint probes the configured Ollama service and distinguishes reachability, chat readiness and embedding readiness. A reindex operation updates embeddings for existing workspace-scoped passages without requiring the original file. Models are configured through the environment; the API does not automatically download them.

Automatic mode recognizes a small set of common broad questions in English and Portuguese. The web interface always uses automatic retrieval and requests generation when the model is available. Explicit search/document scopes and the generation flag remain available through the API. Small selected documents are included in passage order; longer documents are sampled at evenly spaced positions, bounded to ten passages and 12,000 characters, with truncation reported. Search mode uses the existing lexical/semantic fusion and can be restricted to one document. Recent user questions can be supplied as context for follow-ups. This is not a comprehensive conversation-memory or query-rewriting system.

The React frontend is built with Vite and served by FastAPI. The static fallback displays build instructions when the frontend is missing. Chat history is stored in the browser by workspace, with up to 30 conversations and 30 turns each. It includes retrieved excerpts; keep it private and clear it when no longer needed. Removing a document clears the current browser's history for that workspace but cannot erase copies in other browsers. No server-side conversation storage is added at this stage.

Streamed deltas are marked as provisional until a final citation-number check. Uncited answers are explicitly labeled unverified; no citation is fabricated to make a response pass. This check is not entailment verification. A model may still make unsupported claims, and prompt injection remains possible. Real Ollama behavior must be evaluated separately from mocked API tests.

## PostgreSQL backend

PostgreSQL is an optional backend selected by DATABASE_URL. It uses GIN-indexed full-text search and pgvector cosine distance with model and dimension filtering. SQLite remains the default. Existing data can be migrated into an empty PostgreSQL database while preserving workspace tokens and document IDs. See [database setup](database.md).

## Account security (v0.4)

The preceding workspace-token design describes earlier versions. Account authentication now replaces legacy bearer access by default. See [security notes](security.md) for the current model, account claiming and remaining security limitations.

## Persistent conversation history (v0.4.2)

Conversations are now stored per workspace in the selected database. The sidebar loads metadata first, then retrieves a snapshot when opened. Completed turns are saved by the client with an optimistic revision number; conflicting saves are rejected rather than silently overwritten. A failed save remains visible until retried or discarded. Up to 100 conversations per workspace and 30 turns per conversation are supported, with a 2 MiB serialized snapshot limit. History contains source excerpts and is retained until explicitly deleted. This replaces tab-only history; older browser copies can only be imported while still available.
