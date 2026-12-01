# Architecture and security

## Data flow

React → FastAPI → document extraction → SQLite FTS5 or PostgreSQL full-text search and pgvector → Ollama → streamed answer with citations.

Documents are split into 180-word passages with 35-word overlap. PDF page numbers are retained. The app stores extracted text, not original file bytes. Keyword and exact cosine retrieval use reciprocal rank fusion. Automatic document analysis samples up to ten passages and 12,000 characters for broader questions.

The model receives untrusted evidence and recent questions. Invalid citation numbers trigger one retry; persistent errors fall back to excerpts. Uncited generated answers are marked unverified. Citation validity is not proof of factual support.

## Accounts and privacy

Passwords use Argon2id. Random session tokens are hashed in storage, expire after 24 hours or 30 days with Remember me, and can be revoked. Browser sessions use HttpOnly, SameSite=Strict cookies; HTTPS enables Secure cookies. Cookie-authenticated writes require a custom header and same-origin checks. API clients may use bearer tokens.

Document and conversation operations are scoped to the authenticated workspace. Process-local rate limits, security headers and validation protect the local API. Accounts can claim an old workspace using its original token once.

Conversation snapshots are stored in the account database (100 conversations, 30 turns each, 2 MiB per snapshot). Revision checks prevent stale overwrites. Deleting a document does not erase excerpts from saved conversations; delete them separately. Backups and databases contain private data and must not be committed.

## Limitations

This is a local development project. There is no public deployment, MFA, password recovery, encryption at rest, distributed abuse protection or hardened parser sandbox. Model output may hallucinate or follow malicious document instructions. Scanned PDFs require OCR beforehand. PostgreSQL uses exact vector search rather than an approximate index; no unmeasured speed or accuracy claims are made.
