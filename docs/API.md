# API Reference — TutorGPT (`tutor-gpt-rag`)

**Implemented API Version:** `0.2.0` (P0 + P1A)  
**Planned (Not Yet Implemented):** P1B retrieval/chat endpoints (`/api/v1/chat`), Qdrant indexing, and streaming.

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
Process liveness probe (`200 OK`, zero external network or database calls).

```json
{
  "status": "ok",
  "service": "TutorGPT",
  "version": "0.2.0",
  "environment": "development"
}
```

### `GET /ready`
Non-blocking readiness probe checking configuration and enabled backing services (`READINESS_CHECK_DB`, `READINESS_CHECK_QDRANT`). Returns `200 OK` (`status: "ready"`) or `503 Service Unavailable` (`status: "not_ready"`).

```json
{
  "status": "ready",
  "service": "TutorGPT",
  "version": "0.2.0",
  "checks": {
    "config": { "status": "ok" },
    "database": { "status": "ok" },
    "qdrant": { "status": "ok" }
  }
}
```

---

## 2. Anonymous Sessions (`/api/v1/sessions`)

Authentication uses server-issued `HttpOnly` session cookies (`tutorgpt_session`) backed by HMAC-SHA256 hashes in PostgreSQL, paired with `X-CSRF-Token` validation on cookie-authenticated `POST`/`DELETE` requests (or `Authorization: Bearer <token>` for programmatic clients).

### `POST /api/v1/sessions`
Creates an anonymous session, purges expired sessions, and sets `tutorgpt_session` (`HttpOnly`) + `tutorgpt_csrf` cookies. Rate-limited per client IP (`429 RATE_LIMIT_EXCEEDED`).

- **Response (`201 Created`):**
```json
{
  "session_id": "550e8400-e29b-41d4-a716-446655440000",
  "expires_at": "2026-12-15T18:00:00Z",
  "csrf_token": "...",
  "document_count": 0,
  "storage_used_bytes": 0,
  "max_documents": 5,
  "max_storage_bytes": 26214400,
  "max_upload_bytes": 10485760
}
```

### `GET /api/v1/sessions/current`
Returns metadata and quota usage for the authenticated session (`401 UNAUTHORIZED` if missing, invalid, or expired).

### `DELETE /api/v1/sessions/current`
Requires valid session + `X-CSRF-Token` (when cookie-authed). Deletes the session, cascade-deleting all owned documents and chunks, and clears cookies (`200 OK`).

```json
{
  "status": "deleted",
  "session_id": "550e8400-e29b-41d4-a716-446655440000"
}
```

---

## 3. Secure Document Ingestion (`/api/v1/documents`)

All document endpoints require an authenticated session and enforce strict session ownership (`404 DOCUMENT_NOT_FOUND` for both missing and cross-session document IDs).

### `POST /api/v1/documents`
Uploads and parses a single **digital PDF** (`multipart/form-data`, field name `file`). Requires `X-CSRF-Token` for cookie auth.

- **Guardrails & Lifecycle:**
  - ASGI `UploadRequestSizeLimitMiddleware` rejects oversized requests (`> MAX_UPLOAD_BYTES + MAX_MULTIPART_OVERHEAD_BYTES`) with `413 PAYLOAD_TOO_LARGE` before multipart disk/memory buffering.
  - Enforces `.pdf` extension, `%PDF-` signature, `10 MB` file cap, `5` active documents/session, `25 MB` session storage quota, bounded upload rate (`429`), and bounded ingestion concurrency (`503 INGESTION_BUSY`).
  - Parses in an isolated, killable subprocess (`pypdf`) with `30s` hard timeout (`504 PARSER_TIMEOUT`), `100`-page cap, `500,000`-char extraction cap, and scanned/image-only detection (`422 OCR_REQUIRED`).
  - Lifecycle: `uploaded -> parsing -> parsed` (or `failed` on parser/chunker rejection).
- **Response (`201 Created`):**
```json
{
  "id": "b3b8c9d0-1111-4444-8888-1234567890ab",
  "filename": "cs204_lecture_notes.pdf",
  "content_type": "application/pdf",
  "content_sha256": "...",
  "file_size_bytes": 4812,
  "page_count": 4,
  "extracted_char_count": 3210,
  "chunk_count": 5,
  "status": "parsed",
  "error_code": null,
  "error_message": null,
  "created_at": "2026-12-14T18:15:00Z",
  "updated_at": "2026-12-14T18:15:01Z"
}
```
- **Common Error Codes:** `400 EMPTY_FILE`, `401 UNAUTHORIZED`, `403 CSRF_VALIDATION_FAILED`, `409 DUPLICATE_DOCUMENT`, `413 PAYLOAD_TOO_LARGE` / `FILE_TOO_LARGE` / `SESSION_STORAGE_QUOTA_EXCEEDED`, `415 UNSUPPORTED_FILE_TYPE` / `INVALID_PDF_SIGNATURE`, `422 MALFORMED_PDF` / `PDF_ENCRYPTED` / `PAGE_LIMIT_EXCEEDED` / `EMPTY_DOCUMENT` / `OCR_REQUIRED` / `DOCUMENT_QUOTA_EXCEEDED`, `429 RATE_LIMIT_EXCEEDED`, `503 INGESTION_BUSY`, `504 PARSER_TIMEOUT`.

### `GET /api/v1/documents`
Lists documents owned by the active session ordered by `created_at` descending (`200 OK`).

### `GET /api/v1/documents/{document_id}`
Returns metadata for one owned document (`200 OK` or `404 DOCUMENT_NOT_FOUND`).

### `GET /api/v1/documents/{document_id}/chunks`
Returns deterministic page-aware chunks for an owned document (`200 OK` or `404 DOCUMENT_NOT_FOUND`).
- **Query Parameters:** `page_number` (optional, `>= 1`), `limit` (`1..200`, default `100`), `offset` (`>= 0`, default `0`).

### `DELETE /api/v1/documents/{document_id}`
Requires `X-CSRF-Token` (when cookie-authed). Deletes the owned document and cascade-deletes its persisted chunks (`200 OK` or `404 DOCUMENT_NOT_FOUND`).
