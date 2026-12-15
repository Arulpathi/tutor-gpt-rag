# Security Architecture — TutorGPT (`tutor-gpt-rag`)

## 1. Clean-Room Privacy Remediation Summary

- The original collaborative academic repository (`Arulpathi/TutorGPT`) was set to **PRIVATE** (`forkCount: 0`, `stargazerCount: 0`) after audit discovery of personal/academic data in legacy test artifacts.
- Zero historical Git commits, test datasets, evaluation CSVs, academic documents, or sensitive audit identifiers were transferred into `Arulpathi/tutor-gpt-rag`.
- Synthetic test PDFs in `data/samples/` are generated strictly from `scripts/generate_synthetic_corpus.py`.

---

## 2. Session Isolation, Cookie Transport & CSRF Protection (Implemented P1A)

- **Server-Generated Credentials:** `POST /api/v1/sessions` generates a 256-bit random session token (`secrets.token_urlsafe(32)`) and stores only its HMAC-SHA256 digest (`sessions.token_hash`) keyed by `SESSION_SECRET`.
- **Zero Client-ID Trust:** Client-supplied `session_id` query parameters or headers are never accepted for authorization.
- **Transport & CSRF Strategy:**
  - Session tokens are delivered in an `HttpOnly`, `SameSite=Lax` cookie (`Secure=True` enforced in `production`).
  - Planned Next.js frontend deployment will proxy `/api/v1/*` via same-origin server routes so cookies remain first-party.
  - Cookie-authenticated `POST` and `DELETE` requests enforce `Sec-Fetch-Site != cross-site`, `Origin` allowlist checks, and constant-time (`hmac.compare_digest`) `X-CSRF-Token` validation against the session record.
- **Ownership & Non-Disclosure:** Every document and chunk query filters strictly by `DocumentRecord.session_id == current_session.id` and returns uniform `404 DOCUMENT_NOT_FOUND` for both missing and cross-session IDs. Same-content deduplication is strictly session-scoped (`uq_documents_session_content_sha256`).
- **Retention & Cleanup:** Sessions expire after `SESSION_TTL_SECONDS` (default 24h), expired sessions are purged on session creation and expired auth attempts, and `DELETE /api/v1/sessions/current` / `DELETE /api/v1/documents/{id}` cascade-delete documents and chunks. Original uploaded PDFs are never stored permanently or exposed via static URLs.

---

## 3. Document Upload & Parser Guardrails (Implemented P1A)

| Control | Enforced Limit | Implementation |
| :--- | :--- | :--- |
| **Early Multipart Guard** | `MAX_UPLOAD_BYTES + 256 KB` | ASGI `UploadRequestSizeLimitMiddleware` rejects oversized requests (`413`) before `python-multipart` buffers them |
| **Streaming File Cap** | `10 MB` (`MAX_UPLOAD_BYTES`) | `64 KB` chunked read into UUID temp file with `finally` unlink |
| **Format & Signature** | `.pdf` + `%PDF-` magic bytes | Rejects non-PDF extensions and disguised binaries (`415`) |
| **Session Quotas** | `5` docs / `25 MB` | Enforced per authenticated session on active documents |
| **Rate & Concurrency Caps** | `20` sessions / `10` uploads per `60s`; `2` concurrent parses | `SlidingWindowRateLimiter` (`429`) + `asyncio.Semaphore` (`503 INGESTION_BUSY`) |
| **Subprocess Isolation** | `30s` timeout + `proc.kill()` + POSIX `512 MB` `RLIMIT_AS` | `pdf_worker.py` runs `pypdf` in a killable child process (`504 PARSER_TIMEOUT`) |
| **Content & Bomb Limits** | `100` pages, `500,000` chars, `600` chunks | Rejects encrypted (`PDF_ENCRYPTED`), empty (`EMPTY_DOCUMENT`), scanned (`OCR_REQUIRED`), and oversized payloads |

### Remaining Parser Security Limitations

1. **No OS-level container/seccomp sandbox per PDF:** `pdf_worker.py` runs as an unprivileged child OS process (`appuser` in Docker), not inside a separate Firecracker/seccomp-bpf micro-sandbox, and `RLIMIT_AS` is only applied on POSIX hosts (skipped on Windows dev).
2. **Compressed stream / object-graph complexity:** While page caps, `500,000`-char extraction caps, and `30s` `proc.kill()` bounds limit impact, crafted PDFs can still consume up to `30s` of CPU or `512 MB` RAM inside the worker before termination.
3. **Digital-only PDFs:** Scanned or image-only PDFs are intentionally rejected with `OCR_REQUIRED` until post-V1 OCR hardening is implemented.

---

## 4. Untrusted Document Text & Prompt Injection Posture (Planned P1B)

- Extracted chunk text is treated strictly as **untrusted data**, never instructions (`data/samples/untrusted_injection_sample.pdf` includes a synthetic injection fixture for P1B/P2 testing).
- **Explicit Limitation:** **Prompt delimiters alone do not guarantee prompt injection resistance.** Defense-in-depth in P1B will combine `<evidence>` framing, zero tool/code execution privileges on the LLM, strict session isolation, and citation/refusal validation.

---

## 5. Logging, Secrets & Error Sanitization

- `backend/app/core/logging.py` emits structured JSON across app and Uvicorn loggers (`--no-access-log` in Docker) and applies `RedactingFilter` as defense-in-depth—**regex redaction is NOT a complete PII guarantee**; raw uploads, query strings, document chunks, and credentials are never passed to logger calls.
- Server-side `request.state.request_id` correlates `422` and `500` error envelopes without leaking stack traces, raw exception strings, or database DSNs.
