# API Reference — TutorGPT (`tutor-gpt-rag`)

**Implemented Backend API Version:** `0.4.0` (P0–P1C)  
**Frontend Same-Origin Proxy Layer:** Next.js 15 App Router (`frontend/app/api/**`, P2 Implemented)  
**Planned (Post-V1):** Optional OCR / DOCX / Markdown ingestion.

---

## Common Headers & Error Envelope

- Every response includes a server-generated `X-Request-ID` header (32-char UUID hex).
- All error responses return a sanitized JSON envelope:

```json
{
  "error_code": "DOCUMENT_NOT_FOUND",
  "message": "Document not found.",
  "request_id": "a1b2c3d4e5f6..."
}
```

---

## 1. Health & Readiness

- `GET /health` — Process liveness probe (`200 OK`, zero external network, DB, or model calls).
- `GET /ready` — Non-blocking readiness probe for config, PostgreSQL, and Qdrant (`200 OK` / `503`).

---

## 2. Anonymous Sessions (`/api/v1/sessions`)

Server-issued `HttpOnly`, `SameSite=Lax` cookies backed by HMAC-SHA256 hashes, paired with `Origin`/`Sec-Fetch-Site`/`X-CSRF-Token` validation on cookie-authenticated mutations.

- `POST /api/v1/sessions` (`201 Created`)
- `GET /api/v1/sessions/current` (`200 OK`)
- `DELETE /api/v1/sessions/current` (`200 OK`, cascades documents, chunks, conversations, messages, and Qdrant vectors)

---

## 3. Documents & Indexing (`/api/v1/documents`)

All endpoints require an authenticated session and enforce strict ownership (`404 DOCUMENT_NOT_FOUND` on cross-session/missing IDs).

- `POST /api/v1/documents` — Upload & isolate-parse digital PDF (`201 Created`, lifecycle `uploaded -> parsing -> parsed | failed`; `MAX_UPLOAD_BYTES` default `10 MB` locally / `4 MB` recommended for Vercel Hobby in `.env.production.example`). When `PUBLIC_DEMO_ONLY_MODE=true`, non-allowlisted SHA-256 uploads return `403 PUBLIC_SYNTHETIC_DEMO_ONLY`. When `PROXY_SHARED_SECRET` is configured, `/api/v1/*` requests missing matching `X-TutorGPT-Proxy-Secret` return `403 FORBIDDEN_DIRECT_ACCESS`.
- `POST /api/v1/documents/{document_id}/index` — Idempotent FastEmbed + Qdrant vector indexing (`200 OK`, `parsed -> indexing -> ready`).
- `GET /api/v1/documents` / `GET /api/v1/documents/{document_id}` / `GET /api/v1/documents/{document_id}/chunks`
- `DELETE /api/v1/documents/{document_id}` — Enqueues generation-unscoped Qdrant deletion, deletes document + chunks, **conservatively redacts entire affected assistant responses (`SOURCE_DELETED_REDACTED`) and excludes them from future LLM context** (`200 OK`).

---

## 4. Scoped Retrieval (`/api/v1/retrieval/search`)

- `POST /api/v1/retrieval/search` — Authenticated `dense`, `bm25`, or `hybrid` RRF search returning canonical PostgreSQL chunks without LLM generation (`200 OK`, `409 NO_INDEXED_DOCUMENTS` / `DOCUMENT_NOT_READY` / `EMBEDDING_VERSION_MISMATCH`).

---

## 5. Conversations & Grounded Chat (`/api/v1/conversations*`, `/api/v1/chat`)

### `POST /api/v1/conversations` (`201 Created`)
Creates a session-owned conversation (`max_conversations_per_session=20`). Validates optional `document_ids` against the active session (`404` on cross-session IDs).

### `GET /api/v1/conversations` (`200 OK`)
Paginated conversation list (`limit` `1..100`, `offset` `>= 0`).

### `GET /api/v1/conversations/{conversation_id}` (`200 OK`)
Returns conversation summary + bounded chronological messages (`limit` `1..200`, `offset` `>= 0`; `404 CONVERSATION_NOT_FOUND` on missing/cross-session IDs).

### `DELETE /api/v1/conversations/{conversation_id}` (`200 OK`)
Deletes an owned conversation and cascade-deletes all its messages.

### `POST /api/v1/chat` (`200 OK`, non-streaming)
Executes one multi-turn grounded Q&A turn. Requires `X-CSRF-Token` for cookie auth.

- **Request (`application/json`):**
```json
{
  "conversation_id": null,
  "query": "What smoothing constant k is used in Reciprocal Rank Fusion?",
  "document_ids": ["b3b8c9d0-1111-4444-8888-1234567890ab"],
  "retrieval_mode": "hybrid",
  "top_k": 5,
  "external_processing_consented": true,
  "allow_retrieval_fallback": true
}
```
- **Response (`200 OK`):**
```json
{
  "conversation_id": "77a1fadd-2d05-4966-992f-781716677311",
  "user_message_id": "...",
  "message_id": "...",
  "answer_status": "answered",
  "answer_text": "Reciprocal Rank Fusion uses smoothing constant k = 60 [E1].",
  "segments": [
    {
      "claim": "Reciprocal Rank Fusion uses smoothing constant k = 60.",
      "citations": [
        {
          "evidence_id": "E1",
          "quote": "smoothing constant k = 60"
        }
      ]
    }
  ],
  "citations": [
    {
      "evidence_id": "E1",
      "chunk_id": "2c8d45f1-2222-4444-8888-1234567890cd",
      "chunk_uid": "p4_c0",
      "document_id": "b3b8c9d0-1111-4444-8888-1234567890ab",
      "filename": "cs204_lecture_notes.pdf",
      "page_number": 4,
      "chunk_index": 0,
      "char_start": 0,
      "char_end": 820,
      "excerpt": "smoothing constant k = 60",
      "source_deleted": false
    }
  ],
  "retrieval_mode": "hybrid",
  "retrieval_latency_ms": 21.4,
  "generation_latency_ms": 340.2,
  "provider": "groq",
  "model": "openai/gpt-oss-20b",
  "outbound_attempts": 1,
  "provider_invocations": 1,
  "external_http_attempts": 1,
  "fake_invocations": 0,
  "retry_attempts": 0,
  "repair_attempts": 0,
  "prompt_tokens": 520,
  "completion_tokens": 84,
  "total_tokens": 604,
  "fallback_used": false,
  "error_code": null
}
```
- **`answer_status` Values:** `"answered"`, `"insufficient_evidence"`, `"retrieval_only_fallback"`, or `"provider_error"`.
- **Request Accounting Notes:** `external_http_attempts` (`outbound_attempts`) counts actual external HTTP provider calls only (`0` under `llm_provider="fake"`), separate from `provider_invocations`, `fake_invocations`, `retry_attempts`, and `repair_attempts`.
- **Error Codes:** `401 UNAUTHORIZED`, `403 CSRF_VALIDATION_FAILED`, `404 CONVERSATION_NOT_FOUND` / `DOCUMENT_NOT_FOUND`, `409 NO_INDEXED_DOCUMENTS` / `DOCUMENT_NOT_READY` / `CONVERSATION_TURN_IN_PROGRESS` / `SOURCE_DELETED_DURING_GENERATION` / `CONVERSATION_MESSAGE_LIMIT_REACHED`, `422 EXTERNAL_PROCESSING_CONSENT_REQUIRED` / `PROMPT_CONTEXT_EXCEEDED` / `CONVERSATION_QUOTA_EXCEEDED`, `429 RATE_LIMIT_EXCEEDED` / `LLM_PROVIDER_RATE_LIMITED`, `502 LLM_MODEL_UNAVAILABLE`, `503 SERVICE_BUSY` / `LLM_PROVIDER_UNAVAILABLE`, `504 LLM_PROVIDER_TIMEOUT`.

---

## 6. Frontend Same-Origin BFF Routes (`frontend/app/api/*`, P2)

- **`GET /api/health`** — Proxies FastAPI `GET /ready` for full-stack readiness checks (`200 OK` / `503`) with a `5s` timeout and `Cache-Control: no-store`.
- **`/api/v1/[...path]` (`GET`, `POST`, `DELETE`)** — Same-origin reverse proxy strictly allowlisting documented FastAPI routes (`sessions*`, `documents*`, `retrieval/search`, `conversations*`, `chat`), enforcing per-endpoint streaming body caps (`4 KB` sessions, `64 KB` JSON, `10 MB + 256 KB` uploads -> `413 PAYLOAD_TOO_LARGE`), `10s`/`30s` upstream deadlines (`504 UPSTREAM_TIMEOUT`), `16 MB` response cap, `Cache-Control: no-store`, cookie forwarding (never stripping `Secure` in production without explicit local loopback opt-in `ALLOW_INSECURE_LOCAL_COOKIES=true`), and SSRF blocking.
- **`POST /api/demo`** — Idempotent, concurrency-coalesced session-isolated onboarding endpoint that enforces same-origin `Sec-Fetch-Site` and `X-CSRF-Token` on existing cookie sessions, bounds anonymous session creation (`30/min` process-local), matches the `4` synthetic PDFs (`cs204_lecture_notes.pdf`, `cs204_syllabus.pdf`, `cs204_benchmark_guide.pdf`, `untrusted_injection_sample.pdf`) by `content_sha256`, and indexes them before returning `DemoInitResponse`.
