# Security Architecture — TutorGPT (`tutor-gpt-rag`)

## 1. Clean-Room Privacy Remediation Summary

- The original collaborative academic repository (`Arulpathi/TutorGPT`) was set to **PRIVATE** (`forkCount: 0`, `stargazerCount: 0`) after audit discovery of personal/academic data in legacy test artifacts.
- Zero historical Git commits, test datasets, evaluation CSVs, academic documents, or sensitive audit identifiers were transferred into `Arulpathi/tutor-gpt-rag`.
- Synthetic test PDFs in `data/samples/` are generated strictly from `scripts/generate_synthetic_corpus.py`.

---

## 2. Session Isolation, Cookie Transport & CSRF Protection (Implemented P1A–P1B)

- **Server-Generated Credentials:** `POST /api/v1/sessions` generates a 256-bit random session token (`secrets.token_urlsafe(32)`) and stores only its HMAC-SHA256 digest (`sessions.token_hash`) keyed by `SESSION_SECRET`. `POST /api/v1/sessions` also enforces `Sec-Fetch-Site` and `Origin` checks to prevent cross-site replacement of browser session cookies.
- **Zero Client-ID Trust:** Client-supplied `session_id` query parameters, JSON body fields, or headers are never accepted for authorization.
- **Transport, Same-Origin Proxy & CSRF Strategy:**
  - Session tokens are delivered in an `HttpOnly`, `SameSite=Lax` cookie (`Secure=True` enforced in `production`).
  - Planned Next.js frontend deployment will proxy `/api/v1/*` via same-origin server Route Handlers so `HttpOnly` and CSRF cookies remain first-party without wildcard CORS (`*`).
  - Cookie-authenticated `POST` and `DELETE` mutations—including `POST /api/v1/documents/{id}/index` and `POST /api/v1/retrieval/search`—enforce `Sec-Fetch-Site != cross-site`, `Origin` allowlist checks, and constant-time (`hmac.compare_digest`) `X-CSRF-Token` validation against the session record.
- **Ownership & Non-Disclosure:** Every document, chunk, indexing, and retrieval operation filters strictly by `DocumentRecord.session_id == current_session.id` and returns uniform `404 DOCUMENT_NOT_FOUND` for both missing and cross-session IDs (including unauthorized `document_ids` filters on retrieval). Same-content deduplication is strictly session-scoped (`uq_documents_session_content_sha256`).
- **Retention, Quotas & Cleanup:** Sessions expire after `SESSION_TTL_SECONDS` (default 24h), expired sessions and stale `uploaded`/`parsing`/`indexing` records are cleaned up on startup and periodically on lifespan, and `DELETE /api/v1/sessions/current` / `DELETE /api/v1/documents/{id}` cascade-delete PostgreSQL rows while enqueuing Qdrant vector deletions. Failed documents are excluded from the active `5`-doc / `25 MB` quota while retention is bounded to the newest `5` failed records per session. Original uploaded PDFs are never persisted permanently or exposed via static URLs.

---

## 3. Document Upload, Parsing & Indexing Guardrails (Implemented P1A–P1B)

| Control | Enforced Limit | Implementation |
| :--- | :--- | :--- |
| **Early Multipart Guard** | `MAX_UPLOAD_BYTES + 256 KB` | ASGI `UploadRequestSizeLimitMiddleware` rejects oversized requests (`413`) before `python-multipart` buffers them |
| **Streaming File Cap** | `10 MB` (`MAX_UPLOAD_BYTES`) | `64 KB` chunked read into UUID temp file with `finally` unlink |
| **Format & Signature** | `.pdf` + `%PDF-` magic bytes | Rejects non-PDF extensions and disguised binaries (`415`) |
| **Session Quotas** | `5` docs / `25 MB` | Atomic `FOR UPDATE` enforcement per authenticated session on active documents |
| **Rate & Concurrency Caps** | `20` sessions / `10` uploads per `60s`; `2` parses; `2` indexes | Bounded `SlidingWindowRateLimiter` (`max_keys=10,000`, `429`) + `asyncio.Semaphore` (`503`) |
| **Subprocess Isolation** | `30s` timeout + `proc.kill()` + best-effort POSIX `512 MB` `RLIMIT_AS` | `pdf_worker.py` runs `pypdf` in a killable child process (`504 PARSER_TIMEOUT`) |
| **Content & Token Limits** | `100` pages, `500,000` chars, `600` chunks, `<= 512` input tokens | Rejects encrypted, empty, scanned (`OCR_REQUIRED`), and over-budget inputs |
| **Qdrant Scoping & Storage** | Mandatory `session_id`, `document_id`, & model/version filter; zero raw text in payload | Stores only IDs, `indexing_generation`, page/chunk & model metadata in Qdrant; revalidates `SessionRecord.expires_at > now`, `status == "ready"`, model/version, and `indexing_generation` against PostgreSQL before returning evidence |
| **Eventual Vector Cleanup** | Generation-fenced durable `vector_cleanup_outbox` + exponential backoff | Retries failed Qdrant deletes targeting the recorded `collection_name` and `indexing_generation` so delayed failure cleanup never damages retried ready vectors |

### Remaining Security Limitations

1. **No OS-level container/seccomp sandbox per PDF:** `pdf_worker.py` runs as an unprivileged child OS process (`appuser` in Docker), not inside a separate Firecracker/seccomp-bpf micro-sandbox. **POSIX `RLIMIT_AS` (`512 MB`) is best-effort only and is NOT enforced on Windows hosts.**
2. **Non-hard-cancellable synchronous ONNX inference:** `asyncio.wait_for` returns `504 INDEXING_TIMEOUT` promptly on overrun and sets cooperative cancellation flags before Qdrant batch upserts, while generation fencing prevents late workers from finalizing or mutating newer indexing attempts—however, an in-flight native ONNX inference thread finishes in the background rather than being pre-emptively killed at the C++ layer.
3. **Compressed stream / object-graph complexity:** Crafted PDFs can still consume up to `30s` of CPU or `512 MB` RAM inside the worker before termination.
4. **Process-local rate limiting & BM25 cache:** `SlidingWindowRateLimiter` and `SessionBM25Cache` live in single-process memory; multi-worker horizontal scaling would require shared state.
5. **PostgreSQL + Qdrant eventual consistency:** Document deletion immediately commits inside PostgreSQL and attempts Qdrant deletion post-commit via `vector_cleanup_outbox`. If Qdrant is temporarily unreachable, stale vectors may remain in Qdrant until backoff reconciliation succeeds, though PostgreSQL revalidation guarantees they are never returned by retrieval.
6. **Digital-only PDFs:** Scanned or image-only PDFs are intentionally rejected with `OCR_REQUIRED` until post-V1 OCR hardening is implemented.

---

## 4. Untrusted Document Text, Prompt Injection & Privacy Boundaries (Implemented P1C)

- Extracted chunk text and prior conversation history are treated strictly as **untrusted data**, never executable instructions (`data/samples/untrusted_injection_sample.pdf` tests adversarial delimiter resistance).
- `prompting.py` escapes XML-like delimiter characters (`&`, `<`, `>`, `"`) via `escape_untrusted_text()` inside `<evidence>` and `<conversation_history>` blocks so uploaded documents cannot close delimiters or inject role tags.
- The generation model is given **zero tools, zero filesystem access, zero SQL access, and zero environment/secret access**.
- **Explicit Limitation (Prompt Injection):** Escaping delimiters and deterministic citation checking **do not guarantee complete immunity to indirect prompt injection or subtle semantic misinterpretation** by a live LLM. Prompt boundaries reduce risk in depth and verify quote provenance against PostgreSQL, but live-model robustness depends on the underlying provider and was not tested against live Groq in this offline environment.
- **External Provider Disclosure & Consent Gate:** When `LLM_PROVIDER=groq`, selected document excerpts, questions, and recent history are transmitted to Groq (`api.groq.com`). `POST /api/v1/chat` enforces explicit `external_processing_consented=true` (`422 EXTERNAL_PROCESSING_CONSENT_REQUIRED` otherwise). Complete system prompts, API keys, raw session tokens, and unredacted provider errors are **never persisted or logged**.
- **Conversation Retention & Deleted Document Redaction Policy:** Conversations and messages are session-scoped, capped at `20` conversations/session (enforced atomically under `SessionRecord FOR UPDATE` on both creation paths) and `100` messages/conversation (enforced atomically with `ConversationTurnGuard` + `SessionRecord FOR UPDATE -> ConversationRecord FOR UPDATE`), and cascade-deleted on session delete or expiry. When ANY cited document is deleted (`DELETE /api/v1/documents/{id}`), TutorGPT synchronously clears all evidence excerpts **and conservatively redacts the entire affected assistant response (`"[Response redacted because a cited source document was deleted.]"`, `SOURCE_DELETED_REDACTED`)**, excluding redacted assistant turns from future LLM `<conversation_history>` context. **Explicit Retention Scope:** User-authored prompt messages, conversation titles, selected document scope IDs (`selected_document_ids_json`), and non-content citation pointers (`document_id`, sanitized `filename`, `page_number`, `chunk_id`, `source_deleted=true`) remain stored until conversation deletion or session deletion/expiry—V1 does **not** claim retroactive erasure of user prompts or source metadata.
- **Authorization Linearization & Transmission Honesty:** Session expiry, conversation ownership, document readiness, and evidence availability are revalidated immediately before each external HTTP provider call, before retrieval-only fallback, and inside the final PostgreSQL persistence transaction (the commit linearization point). While deleted or expired evidence is never persisted or returned to callers, an already dispatched HTTPS request to Groq cannot be recalled mid-flight if deletion occurs simultaneously.
- **Process-Local Quotas & Separated Accounting:** Logical turn quotas (`llm_session_chat_turn_limit=20`) and external outbound HTTP budgets (`llm_server_outbound_limit=120`, reserved immediately before external calls with zero refunds; `FakeLLMProvider` reports `0` outbound attempts) rely on process-local `SlidingWindowRateLimiter`. Standalone live evaluation adds a hard cumulative request counter (`max_requests`) independent of the sliding window.

---

## 5. Logging, Secrets & Error Sanitization

- `backend/app/core/logging.py` emits structured JSON across app and Uvicorn loggers (`--no-access-log` in Docker) and applies `RedactingFilter` as defense-in-depth—**regex redaction is NOT a complete PII guarantee**; raw uploads, query strings, document chunks, and credentials are never passed to logger calls.
- Server-side `request.state.request_id` correlates `422` and `500` error envelopes without leaking stack traces, raw exception strings, or database DSNs.

---

## 6. Frontend Proxy, XSS, Storage & Dependency Review (Implemented P2)

- **SSRF, Open-Proxy & Request Bounding:** `frontend/app/api/v1/[...path]/route.ts` resolves upstream base URL exclusively from server environment `BACKEND_INTERNAL_URL` (never client headers or query params), enforces `isAllowedApiPath` (exact route structure + UUID segment checks, blocking `..` traversal), applies per-endpoint request byte caps (`4 KB` sessions, `64 KB` JSON endpoints, `10 MB + 256 KB` uploads) via streaming reader `readBoundedRequestBody` (`413 PAYLOAD_TOO_LARGE` without buffering unbounded streams), enforces `10s`/`30s` upstream timeouts (`504 UPSTREAM_TIMEOUT`), caps upstream responses at `16 MB`, and sets `Cache-Control: no-store` on all proxy responses.
- **Production Cookie Security & Browser Credential Hygiene:** Session auth uses backend `HttpOnly` `SameSite=Lax` cookies via same-origin proxy; `X-CSRF-Token` is held strictly in JS memory (`lib/api/client.ts`). Neither session tokens nor CSRF tokens are ever stored in `localStorage`/`sessionStorage` (only `tutorgpt-theme` for light/dark scheme override). `isLocalInsecureCookieAllowed` never trusts `X-Forwarded-Proto` and preserves `Secure` unconditionally in production unless `ALLOW_INSECURE_LOCAL_COOKIES="true"` is explicitly configured for loopback `127.0.0.1`/`localhost`/`::1` local Compose testing.
- **Demo Route Concurrency & Identity:** `frontend/app/api/demo/route.ts` rejects cross-site `Sec-Fetch-Site` requests, enforces `X-CSRF-Token` matching whenever a session cookie is sent (`403 CSRF_VALIDATION_FAILED`, never minting duplicate sessions on CSRF failure), identifies existing synthetic documents by SHA-256 content hash (`content_sha256`), coalesces concurrent clicks per session (`inFlightDemoBySession`), and enforces a process-local per-minute cap on new demo session creation (`30/min`).
- **XSS, External Resources & Frame Defenses:** Model output and filenames render through React text escaping or `react-markdown` without `rehype-raw` (`dangerouslySetInnerHTML` is used only for the static `THEME_INIT_SCRIPT` constant in `layout.tsx`, never on user/document/model strings), and `SafeMarkdown` overrides `img` rendering to block third-party tracking images in model responses. `sanitizeMarkdownUrl` permits only `http:`, `https:`, `mailto:`, `#`, and `/`, blocking `javascript:` and `data:` URIs. `next.config.ts` sets `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: same-origin`, `Permissions-Policy`, and strict `Content-Security-Policy` (`default-src 'self'`, `img-src 'self' data: blob:`, `connect-src 'self'`, `frame-ancestors 'none'`).
- **NPM Dependency Audit Status:** Upgraded `next` and `eslint-config-next` to `16.5.1`, resolving all bundled `postcss <= 8.5.22` advisories. `npm audit` and `npm audit --omit=dev --audit-level=high` report `0` vulnerabilities across all `571` resolved packages.

---

## 7. Production Public Backend Hardening (Implemented P3)

- **BFF-to-Backend Shared Secret (`PROXY_SHARED_SECRET` / `BACKEND_PROXY_SECRET`):** When configured, `request_context_middleware` in `backend/app/main.py` requires `X-TutorGPT-Proxy-Secret` matched in constant time (`secrets.compare_digest`) on `/api/v1/*` requests, rejecting direct unproxied calls with `403 FORBIDDEN_DIRECT_ACCESS` while leaving `/health` and `/ready` open for platform liveness/readiness probes.
- **Fail-Closed Production Config (`APP_ENV=production`):** Rejects SQLite fallback (`sqlite://`), insecure cookies (`session_cookie_secure=False`), wildcard CORS (`*`), short `SESSION_SECRET` (`< 32` chars), disabled `READINESS_CHECK_DB`, and short `PROXY_SHARED_SECRET` (`< 24` chars when `REQUIRE_PROXY_SHARED_SECRET=true`). When `VECTOR_STORE_PROVIDER=qdrant`, requires `QDRANT_MODE=remote`, non-empty `QDRANT_API_KEY`, and `READINESS_CHECK_QDRANT=true`; when `VECTOR_STORE_PROVIDER=pgvector`, `/ready` validates active PostgreSQL `vector` extension and `chunk_embeddings` table without exposing Qdrant credentials, while foreign-key constraints on `chunk_embeddings` prevent concurrent indexing from inserting orphan vectors for deleted documents or sessions.
- **Private Hugging Face Gateway Token Hygiene:** Server-only `HF_SPACE_TOKEN` (`Authorization: Bearer`) and `BACKEND_PROXY_SECRET` are forwarded strictly with `redirect: "manual"` across `/api/v1/*`, `/api/demo`, and `/api/health`, never exposed in `NEXT_PUBLIC_*` or browser storage, and `get_current_session` prioritizes `HttpOnly` session cookies (while enforcing CSRF validation) whenever both cookie and proxy-gateway `Authorization` headers are present.
- **Public Synthetic Demo-Only Safeguard (`PUBLIC_DEMO_ONLY_MODE`):** When enabled, `POST /api/v1/documents` checks streamed SHA-256 digests against `public_demo_allowed_sha256s` (`4` curated synthetic PDFs) and rejects unapproved uploads with `403 PUBLIC_SYNTHETIC_DEMO_ONLY`.
- **Server-Enforced Workspace Modes (`sessions.mode` & `PERSONAL_WORKSPACE_ENABLED`):** `POST /api/v1/sessions` only allows `mode="personal"` when `settings.allow_personal_workspaces` is true (`PUBLIC_DEMO_ONLY_MODE=false` and `PERSONAL_WORKSPACE_ENABLED=true`); otherwise personal session creation and new uploads/indexing in existing personal sessions fail closed (`403 PERSONAL_WORKSPACE_DISABLED`); existing data can still be inspected and deleted. Demo sessions (`mode="demo"`) enforce `public_demo_allowed_sha256s` regardless of feature flags (`403 PUBLIC_SYNTHETIC_DEMO_ONLY`), preventing mode-escalation uploads. Personal limits (`2` docs, `2 MiB` PDF, `4 MiB` storage, `20` pages, `40` chunks, `2h` expiry, `5` persisted AI questions) are monotonically clamped via `resolve_session_limits` so stricter global limits always win.
- **Persistent Cross-Restart Global Budgets (`global_budget_windows`):** `budgets.py` enforces PostgreSQL row-locked windowed budgets (`global:personal_sessions`, `global:ingestions`, `global:indexing`, `global:outbound_llm`) across restarts and session churn (`429` + `Retry-After`), complementing process-local per-IP/session `SlidingWindowRateLimiter` controls.
- **Hosting Upload Ceiling Alignment:** To stay safely under Vercel Hobby's `4.5 MB` serverless payload limit when deployed there, `.env.production.example` and `frontend/.env.production.example` set `MAX_UPLOAD_BYTES=4194304` (`4 MB`), `PERSONAL_MAX_UPLOAD_BYTES=2097152` (`2 MiB`), and `PROXY_MAX_UPLOAD_BYTES=4456448` (`4 MB + 256 KB`), which `DocumentLibrary` reflects dynamically from `session.max_upload_bytes`.

- **Low-memory production safety:** when both document concurrency limits equal 1, parsing, indexing, retrieval and grounded chat share one process-local heavy-work slot. Actual indexing attempts (including retries) have a separate persistent window capped by `GLOBAL_MAX_INGESTIONS_PER_WINDOW`. Personal workspaces expire logically at their TTL; physical cleanup requires a running backend, and provider-side processing or database backups are not covered by session deletion. This is not a zero-retention service.
