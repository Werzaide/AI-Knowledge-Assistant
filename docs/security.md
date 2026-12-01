# Security and accounts

Version 0.4 adds username/password registration, login and opaque bearer sessions. Argon2id hashes passwords with random salts. Session tokens have 256 bits of randomness, are stored as SHA-256 digests, expire after 24 hours and can be revoked individually or for the whole account. At most ten active sessions per account are retained.

The React client stores the current session in sessionStorage (per tab). New conversation history is also tab-local, not synchronized, and is cleared on sign-out. Do not treat browser storage as encrypted storage. The former workspace token is only used to claim existing documents during registration, then invalidated atomically. Register in the same browser and origin used before the upgrade to claim your workspace automatically. An optional manually entered old token supports another browser. Keep the old browser data until registration succeeds. Account credentials do not recover a lost, unclaimed workspace.

All document operations, retrieval, reindexing and deletion remain scoped to the authenticated workspace. Anonymous workspace creation and legacy bearer access are disabled by default; the explicit create_app test option exists only for regression tests. No production environment switch enables it.

The API limits authentication requests by client IP and expensive document/question requests by account. These are bounded, process-local fixed-window limits. It also sets no-store on API responses, sanitizes validation errors, applies browser security headers and logs authentication events without credentials or document content. Behind a reverse proxy, configure trusted proxy addresses and external rate limits. HTTPS is required outside loopback; a bearer token sent over plain HTTP can be stolen.

## Boundaries

This remains a local prototype. No MFA, password reset, email verification, administrator roles, distributed rate limiting, central audit store, encryption at rest, or hardened document parser sandbox is included. Registration is open; do not expose this version publicly. Prompt injection and hallucinations remain possible: document evidence is untrusted, generated text is rendered as text, and the model has no executable tools. Citation number validation does not establish factual support.

The database schema is extended on startup. Back up the database before upgrading. Existing PostgreSQL and SQLite workspaces can be claimed without reuploading. The SQLite-to-PostgreSQL migration tool also copies accounts when present, but not active sessions; sign in again after migration. Keep the database backups private.
