# Security Architecture — TutorGPT (`tutor-gpt-rag`)

## 1. Clean-Room Privacy Remediation Summary

- The original collaborative academic repository (`Arulpathi/TutorGPT`) was set to **PRIVATE** (`forkCount: 0`, `stargazerCount: 0`) after audit discovery of personal/academic data in test artifacts and benchmark CSVs.
- Zero historical Git commits, test datasets, evaluation CSVs, academic documents, or sensitive audit identifiers were transferred into `Arulpathi/tutor-gpt-rag`.
- All future development, tests, and demo workspaces use **synthetic or clearly permissively licensed sample documents only**.

---

## 2. Session Isolation & Ownership Controls (Planned P1)

- **Server-Generated Session Credentials:** Sessions will be issued using cryptographically random tokens (`secrets.token_urlsafe`) signed/bound via HMAC (`SESSION_SECRET`) in `HttpOnly`, `SameSite=Lax` cookies (or signed session tokens).
- **Zero Client-Supplied Trust:** Arbitrary client-provided `session_id` query/body fields will **never** be trusted as authorization.
- **Per-Operation Ownership Enforcement:** Every document upload, list, metadata lookup, deletion, retrieval query (`Qdrant` payload filter `session_id` + `doc_id`), and conversation read/write will verify ownership against the authenticated server session.
- **Retention, Expiry & Cleanup:**
  - Sessions expire after `SESSION_TTL_SECONDS` (default 24h).
  - Document deletion (`DELETE /documents/{doc_id}`) and session expiry cascade-delete Qdrant vectors, metadata rows, and any temporary files.
  - Original uploaded files are **never** served over static or public URLs.

---

## 3. Planned Document Upload & Parser Guardrails

Configuration bounds are enforced at startup in `backend/app/core/config.py` and will gate P1 ingestion endpoints:

| Control | Default Limit | Purpose |
| :--- | :--- | :--- |
| **File Size Cap** | `MAX_UPLOAD_BYTES=10485760` (10 MB) | Prevents memory exhaustion and upload DoS |
| **Content Validation** | Extension + magic-byte / MIME verification | Rejects disguised executables or unsupported binaries |
| **PDF Page Cap** | `MAX_PDF_PAGES=100` | Prevents decompression/page-bomb resource exhaustion |
| **Image Pixel Cap** | `MAX_IMAGE_PIXELS=25000000` | Mitigates decompression bombs during future OCR |
| **Parser Timeout** | `PARSER_TIMEOUT_SECONDS=30` | Prevents hung parser workers on malformed PDFs |
| **Concurrency Cap** | `MAX_CONCURRENT_INGESTIONS=2` | Bounds CPU/RAM spikes on free-tier containers |
| **Temp File Hygiene** | UUID filenames in isolated temp dir + `finally` unlink | Prevents path traversal and disk leakage |

---

## 4. Untrusted Document Text & Prompt Injection Posture

- **Untrusted Data Rule:** All extracted document chunks and user prompts are treated strictly as **untrusted data**, never system instructions.
- **Layered Mitigation (P1):**
  1. System instructions are separated from retrieved context using explicit `<evidence>` delimiters and source metadata tags.
  2. Output citation verification ensures cited sources belong to the session's retrieved chunk set.
  3. Insufficient-evidence refusal instructs the model to abstain rather than extrapolate.
- **Explicit Limitation:** **Prompt delimiters alone do not guarantee prompt injection resistance.** Adversarial text inside uploaded PDFs can still attempt to manipulate LLM outputs; defense-in-depth relies on session isolation, strict output scoping (no tool execution/code eval privileges on the LLM), citation verification, and avoiding privileged actions from model output.

---

## 5. Logging, Secrets & Supply-Chain Hygiene

- **Log Redaction (Defense-in-Depth Only):** `backend/app/core/logging.py` enforces structured JSON logging across application and Uvicorn loggers (`--no-access-log` in Docker so access logs pass through middleware) with `RedactingFilter` masking common patterns (`Bearer` tokens, `gsk_`, `hf_`, `sk-`, `AIza` keys, database DSN passwords, and `api_key`/`secret`/`password` assignments). **Regex redaction is strictly a defense-in-depth guardrail and does NOT guarantee complete PII or secret protection.**
- **No Content Logging:** Primary privacy protection comes from never passing raw uploaded text, user documents, query strings, headers, API credentials, or personal information to logger calls.
- **Sanitized Errors & Server-Side Request IDs:** Middleware generates a fresh server-side UUID `request.state.request_id` on every request (ignoring client-supplied IDs). `backend/app/core/errors.py` strips stack traces, raw exception strings, and validation input echoes from HTTP responses, returning only `error_code`, safe `message`, and correlated `request_id` (and logs only the exception class name on unexpected `500` errors).
- **Production Config Enforcement:** `Settings` rejects `app_env="production"` if `SESSION_SECRET` is missing/weak (<32 chars) or `ALLOWED_ORIGINS` contains `*`.
- **CI Auditing:** `pip-audit` runs in GitHub Actions on every PR/push.
