# Design notes

## Data flow

1. The API extracts text from an uploaded document. PDFs retain page numbers; Word documents and plain text do not have stable page numbers.
2. Each page is split into 180-word windows with 35 words of overlap. Original file bytes are not retained by the application.
3. SQLite stores the document metadata and text passages. FTS5 indexes the passages. When Ollama is enabled, embeddings and their model name are stored alongside each passage.
4. A question runs lexical search and, when possible, vector search. Reciprocal rank fusion combines the two rankings, returning up to five passages.
5. The optional chat model receives the question and retrieved evidence. The API accepts generated text only when it contains in-range numbered citations; otherwise it returns the retrieved excerpts.

The small-corpus vector search uses exact cosine similarity, not a dedicated vector index. The similarity cutoff (0.45) and fusion constant (60) are initial heuristic settings. They should be tuned on a larger labeled corpus rather than treated as universal defaults. English stemming can hurt retrieval in other languages.

## Local security boundaries

Workspace access tokens are random and stored as SHA-256 digests in the database. Queries and deletes are scoped to the authenticated workspace. Browser output is rendered as text rather than HTML. Tokens are persisted in local storage and should be treated as credentials. The model has no executable tools, credentials or access to other workspaces. Document text is treated as untrusted evidence in the model prompt.

These controls are limited: a valid citation does not prove a claim is supported, and malicious instructions in documents can still affect generated output. The FTS index is shared across workspaces, including ranking statistics. There is no account management, token revocation, rate limiting, encryption at rest, hardened parser sandbox or secure deletion. Upload limits reduce accidental overload but are not a complete resource-exhaustion defense. Only run this version on a trusted local machine with documents you trust. When `OLLAMA_URL` is changed, document text and questions are sent to the configured endpoint; only use one you trust.

## Next steps

- Replace the small-corpus SQLite vector scan with PostgreSQL and pgvector after measuring retrieval performance on larger document collections.
- Introduce proper accounts, token rotation, upload quotas and rate limits before any public deployment.
- Build a React frontend if the interface needs more complex state, routing or chat history.
- Expand the evaluation with diverse documents, negative queries, adversarial instructions and human-rated claim support. Compare lexical, semantic and hybrid retrieval separately.
- Add OCR for scanned PDFs and background indexing for large documents.
