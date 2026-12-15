# Engineering Interview Guide — TutorGPT (`tutor-gpt-rag`)

Concise architectural explanations and measured tradeoffs for AI Engineer, Applied AI Engineer, and Python Backend Engineer interviews.

---

## 1. Why FastEmbed ONNX + `BAAI/bge-small-en-v1.5` instead of PyTorch or Paid APIs?

- **Decision:** CPU ONNX inference via `fastembed==0.10.0` (`Qdrant/bge-small-en-v1.5-onnx-Q`, 384 dims) behind an `EmbeddingProvider` interface.
- **Measured Tradeoff:** Eliminates PyTorch (~1.5+ GB image bloat) and third-party embedding API costs/rate limits. Measured peak container RSS was `313.0 MB` with `~67 MB` quantized ONNX weight artifact (`191.52 MB` HF Hub cache) and `16–24 ms` warm query latency on 8 CPUs.
- **Important Detail Caught in Code Review:** `fastembed`'s `OnnxTextEmbedding` does **not** automatically prepend BGE's retrieval instruction (`"Represent this sentence for searching relevant passages: "`). We explicitly prepend it once in `embed_query()` (with `apply_query_prefix()` preventing double-prefixing) while leaving `embed_passages()` unprefixed, and enforce a `512`-token ceiling (`validate_token_budget`) using `tokenizers` so chunks never truncate silently.

---

## 2. Why Dual Storage (PostgreSQL Authoritative + Qdrant Vectors) Without Distributed 2PC?

- **PostgreSQL** owns sessions, document states (`uploaded -> parsing -> parsed -> indexing -> ready | failed`), ownership ACLs, and canonical chunk text (`document_chunks`).
- **Qdrant** stores **only** `384d` cosine vectors + minimal metadata payload (`session_id`, `document_id`, `chunk_id`, `page_number`, `chunk_index`, model/version)—**no raw text is duplicated in Qdrant**.
- **Failure & Consistency Strategy:** Two separate stores lack distributed atomicity. Instead of pretending we have distributed transactions:
  1. Point IDs use deterministic `uuid5(NAMESPACE_URL, f"tutorgpt:chunk:{chunk_id}")`, making retries idempotent without duplicate points.
  2. Document deletion, session expiry, and failed/interrupted indexing enqueue a durable `vector_cleanup_outbox` record inside the PostgreSQL transaction, execute Qdrant deletion post-commit, and retry with exponential backoff (`5s`..`300s`).
  3. **Authoritative Read-Time Revalidation:** Every retrieved Qdrant `chunk_id` is re-queried against PostgreSQL joining `DocumentRecord` (`session_id == current_session.id AND status == 'ready'`). Even if Qdrant temporarily holds an orphan or deleted vector before outbox drains, stale evidence can **never** reach callers.

---

## 3. Why Hybrid BM25 + Dense + Reciprocal Rank Fusion (`k=60`)?

- **Dense limitation:** Semantic embeddings smooth over exact course codes (`CS204-FICT`), error constants (`ERR_TOKEN_BUDGET`), and version tokens (`v1.5`).
- **BM25 limitation:** Pure lexical matching misses conceptual paraphrases (e.g., asking why chunks don't cross page boundaries vs. reading *"prevents citation drift"*).
- **Why RRF instead of summing raw scores:** Cosine similarity (`[-1, 1]`) and Okapi BM25 (`[0, +inf)`) live on incompatible, query-dependent scales. RRF fuses 1-based ordinal ranks via `1 / (60 + rank)` cleanly without score normalization calibration, deduplicating candidate chunks first and breaking ties deterministically (`(-rrf_score, min_rank, page_number, chunk_index, chunk_id)`).
- **Honest Benchmark Lesson:** On our `28`-query synthetic corpus (`11` chunks), `bm25` scored highest overall (`MRR@5 0.979` vs. `hybrid 0.958` vs. `dense 0.872`) due to heavy exact-ID queries in `dev`, whereas `hybrid` achieved **`1.000` MRR@5 (`0.958` R@1)** on untouched `held_out` queries—demonstrating why real evaluation must measure each mode honestly rather than assuming hybrid always wins on every slice.

---

## 4. Security & Reliability Boundaries Worth Highlighting

- **No Client-Supplied Authorization:** Anonymous sessions issue 256-bit `secrets.token_urlsafe(32)` tokens stored as HMAC-SHA256 digests (`HttpOnly`, `SameSite=Lax`, CSRF + `Origin`/`Sec-Fetch-Site`).
- **Uniform Non-Disclosure:** Cross-session access or cross-session `document_ids` filtering always returns `404 DOCUMENT_NOT_FOUND`.
- **Re-entrant Deadlock Fix Caught During QA:** `QdrantVectorStore.ensure_collection_ready()` called `_get_client()` while holding `threading.Lock()`, which we converted to `threading.RLock()` and caught immediately via in-memory integration tests.
- **Unbounded Ingestion Guardrails:** Streaming multipart cap (`UploadRequestSizeLimitMiddleware`), killable subprocess PDF parsing (`pdf_worker.py`), atomic `FOR UPDATE` session quota reservation, and bounded session LRU BM25 caching (`100` sessions / `3,000` chunks per session).
