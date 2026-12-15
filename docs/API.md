# API Reference — TutorGPT (`tutor-gpt-rag`)

**Implemented API Version:** `0.3.0` (P0 + P1A + P1B)  
**Planned (Not Yet Implemented):** P1C Groq LLM answer generation & streaming (`/api/v1/chat`).

---

## Common Headers & Error Envelope

- Every response includes a server-generated `X-Request-ID` header (32-char UUID hex). Client-supplied `X-Request-ID` headers are ignored.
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

### `GET /health`
Process liveness probe (`200 OK`, zero external network, DB, or model calls).

### `GET /ready`
Non-blocking readiness probe checking configuration and enabled backing services (`READINESS_CHECK_DB`, `READINESS_CHECK_QDRANT`). Returns `200 OK` (`status: "ready"`) or `503 Service Unavailable` (`status: "not_ready"`).

---

## 2. Anonymous Sessions (`/api/v1/sessions`)

Authentication uses server-issued `HttpOnly` session cookies (`tutorgpt_session`) backed by HMAC-SHA256 hashes in PostgreSQL, paired with `X-CSRF-Token` validation on cookie-authenticated `POST`/`DELETE` requests (or `Authorization: Bearer <token>` for programmatic clients).

### `POST /api/v1/sessions`
Enforces `Origin`/`Sec-Fetch-Site` validation, purges expired sessions, creates an anonymous session (`201 Created`), and sets `tutorgpt_session` (`HttpOnly`) + `tutorgpt_csrf`. Rate-limited per client IP (`429 RATE_LIMIT_EXCEEDED`).

### `GET /api/v1/sessions/current`
Returns metadata and quota usage for the authenticated session (`401 UNAUTHORIZED` if missing, invalid, or expired).

### `DELETE /api/v1/sessions/current`
Requires valid session + `X-CSRF-Token` (when cookie-authed). Deletes the session, cascade-deletes all owned documents/chunks, enqueues + runs Qdrant vector cleanup, invalidates the session BM25 cache, and clears cookies (`200 OK`).

---

## 3. Document Ingestion & Vector Indexing (`/api/v1/documents`)

All document endpoints require an authenticated session and enforce strict ownership (`404 DOCUMENT_NOT_FOUND` for both missing and cross-session IDs).

### `POST /api/v1/documents`
Uploads and parses a single **digital PDF** (`multipart/form-data`, field name `file`). Requires `X-CSRF-Token` for cookie auth.
- Lifecycle: `uploaded -> parsing -> parsed` (or `failed` with `failure_stage: "parsing"`).
- Key error codes: `400 EMPTY_FILE`, `401 UNAUTHORIZED`, `403 CSRF_VALIDATION_FAILED` / `CSRF_ORIGIN_DENIED`, `409 DUPLICATE_DOCUMENT`, `413 PAYLOAD_TOO_LARGE` / `FILE_TOO_LARGE` / `SESSION_STORAGE_QUOTA_EXCEEDED`, `415 UNSUPPORTED_FILE_TYPE` / `INVALID_PDF_SIGNATURE`, `422 MALFORMED_PDF` / `PDF_ENCRYPTED` / `PAGE_LIMIT_EXCEEDED` / `EMPTY_DOCUMENT` / `OCR_REQUIRED` / `DOCUMENT_QUOTA_EXCEEDED`, `429 RATE_LIMIT_EXCEEDED`, `503 INGESTION_BUSY`, `504 PARSER_TIMEOUT`.

### `POST /api/v1/documents/{document_id}/index`
Embeds and upserts an owned `parsed` (or retryable `failed`/`indexing`) document into Qdrant idempotently, transitioning `parsed -> indexing -> ready` (`200 OK`). Requires `X-CSRF-Token` for cookie auth.
- **Response (`200 OK`):**
```json
{
  "id": "b3b8c9d0-1111-4444-8888-1234567890ab",
  "filename": "cs204_lecture_notes.pdf",
  "content_type": "application/pdf",
  "content_sha256": "...",
  "file_size_bytes": 4812,
  "page_count": 4,
  "extracted_char_count": 5320,
  "chunk_count": 4,
  "indexed_chunk_count": 4,
  "embedding_model": "BAAI/bge-small-en-v1.5",
  "embedding_version": "5c38ec7c405ec4b44b94cc5a9bb96e735b38267a",
  "indexed_at": "2026-12-15T06:20:01Z",
  "status": "ready",
  "failure_stage": null,
  "error_code": null,
  "error_message": null,
  "created_at": "2026-12-15T06:19:59Z",
  "updated_at": "2026-12-15T06:20:01Z"
}
```
- **Error Codes:** `404 DOCUMENT_NOT_FOUND`, `409 INDEXING_IN_PROGRESS` / `DOCUMENT_NOT_PARSED`, `500 INDEXING_FAILED` (partial upsert), `503 SERVICE_BUSY` / `DEPENDENCY_UNAVAILABLE`, `504 INDEXING_TIMEOUT`.

### `GET /api/v1/documents`
Lists documents owned by the active session ordered by `created_at` descending (`200 OK`).

### `GET /api/v1/documents/{document_id}`
Returns metadata and indexing status for one owned document (`200 OK` or `404 DOCUMENT_NOT_FOUND`).

### `GET /api/v1/documents/{document_id}/chunks`
Returns deterministic page-aware chunks (`page_number`, `limit`, `offset`) for an owned document (`200 OK` or `404 DOCUMENT_NOT_FOUND`).

### `DELETE /api/v1/documents/{document_id}`
Requires `X-CSRF-Token` (when cookie-authed). Enqueues `vector_cleanup_outbox`, cascade-deletes the document and chunks in PostgreSQL, invalidates the session BM25 cache, and executes vector cleanup (`200 OK`).

---

## 4. Scoped Retrieval (`/api/v1/retrieval/search`)

### `POST /api/v1/retrieval/search`
Executes `dense`, `bm25`, or `hybrid` RRF retrieval over `ready` documents owned by the authenticated session without calling any LLM. Requires `X-CSRF-Token` for cookie auth.

- **Request (`application/json`):**
```json
{
  "query": "What latency budget is reserved for lexical and vector retrieval?",
  "document_ids": ["b3b8c9d0-1111-4444-8888-1234567890ab"],
  "retrieval_mode": "hybrid",
  "top_k": 5
}
```
- Validation: `query` trimmed length `1..1000` (max `20` `document_ids`, `top_k` `1..20`).
- **Response (`200 OK`):**
```json
{
  "retrieval_mode": "hybrid",
  "top_k": 5,
  "retrieval_latency_ms": 18.42,
  "results": [
    {
      "rank": 1,
      "chunk_id": "2c8d45f1-2222-4444-8888-1234567890cd",
      "chunk_uid": "p1_c0",
      "document_id": "b3b8c9d0-1111-4444-8888-1234567890ab",
      "filename": "cs204_lecture_notes.pdf",
      "page_number": 1,
      "chunk_index": 0,
      "char_start": 0,
      "char_end": 1842,
      "text": "Section 1.1 Architecture Overview...",
      "dense_score": 0.7812,
      "dense_rank": 1,
      "bm25_score": 11.45,
      "bm25_rank": 1,
      "rrf_score": 0.032787
    }
  ]
}
```
- **Error Codes:** `401 UNAUTHORIZED`, `403 CSRF_VALIDATION_FAILED` / `CSRF_ORIGIN_DENIED`, `404 DOCUMENT_NOT_FOUND` (missing or cross-session filter ID), `409 NO_INDEXED_DOCUMENTS` / `DOCUMENT_NOT_READY`, `422` validation error (`top_k > 20`, blank query, `QUERY_TOO_LONG`), `503 DEPENDENCY_UNAVAILABLE`.
