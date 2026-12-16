# Engineering Interview Guide — TutorGPT (`tutor-gpt-rag`)

Concise architectural explanations, failure modes, and measured tradeoffs for AI Engineer, Applied AI Engineer, and Python Backend Engineer interviews.

---

## 1. Why `FastEmbed` ONNX + `openai/gpt-oss-20b` Over Custom `httpx` Instead of LangChain / PyTorch?

- **Embeddings (`fastembed` + `Qdrant/bge-small-en-v1.5-onnx-Q`):** Eliminates PyTorch (~1.5+ GB) while keeping CPU RSS at `313.0 MB` and warm query latency at `16–25 ms`. Because `fastembed.TextEmbedding` exposes no `revision=` argument, we explicitly resolve `huggingface_hub.snapshot_download(repo_id=..., revision=...)` first and load via `specific_model_path` + `local_files_only=True`.
- **LLM Client (`httpx.Client(transport=HTTPTransport(retries=0))` vs. SDK):** Calling Groq's OpenAI-compatible Chat Completions API directly via already-audited `httpx==0.29.0` avoids hidden SDK retry loops that silently double API consumption or mask latency.
- **Groq Model & Structured Output Registry:** Verified Groq model `openai/gpt-oss-20b` (`131,072` context) supports native `response_format: {type: "json_schema", strict: true}`, whereas `llama-3.1-8b-instant` / `llama-3.3-70b-versatile` use `json_object` mode paired with bounded schema validation + at most one repair attempt.

---

## 2. Dual Storage & Vector Adapter Pattern (`VectorStore`: Qdrant vs. Production `pgvector`)

- **Shared `VectorStore` Protocol (`vector_store.py`, `pgvector_store.py`):** Clean separation lets TutorGPT run **Qdrant (`v1.13.4`)** in local Docker Compose and CI while running **`pgvector` on Neon PostgreSQL Free** in production (`VECTOR_STORE_PROVIDER=pgvector`), preserving exact `384d` cosine similarity, zero raw text in vector tables/payloads, model/revision compatibility checks, and generation fencing (`indexing_generation`).
- **Why Both?** PostgreSQL owns sessions, document lifecycles, canonical chunks, conversations, and messages. When paired with external **Qdrant**, `vector_cleanup_outbox` solves cross-store retries without 2PC (`generation`-scoped cleanup guarantees Attempt 1 failure retries cannot delete Attempt 2's vectors). When running **`pgvector`** in production (adopted after Qdrant Cloud Free required a payment card and auto-deletes after 4 weeks of inactivity), foreign-key `ON DELETE CASCADE` on `(chunk_id, indexing_generation)` prevents zombie vectors inside the same database transaction while startup readiness validates the `vector` extension and schema compatibility. Every retrieval path still concludes with authoritative PostgreSQL revalidation (`SessionRecord.expires_at > now`, `status == "ready"`, `(embedding_model, embedding_version)`, `indexing_generation`).

---

## 3. Why Conservative Generation Token Budgeting Instead of Reusing the BGE Tokenizer?

- `BAAI/bge-small-en-v1.5` uses WordPiece (`512` token ceiling), whereas Groq LLMs (`GPT-OSS` / `Llama`) use distinct BPE vocabularies. Reusing BGE WordPiece counts as if they were Groq token counts risks off-by-15–30% prompt overflows on JSON/code symbols.
- `context_budget.py` uses a dedicated conservative upper-bound estimator (`ceil(max(chars/3.2, symbol_units*1.35)) + 4`), accounts for system prompt, question, `6` recent turns, `3,000` evidence tokens, `700` reserved completion tokens, and `512` safety margin, and admits/drops **whole chunks only** so citation offsets and verbatim quotes remain intact.

---

## 4. How Citation Verification Works — And What It Does NOT Prove

- **What Deterministic Verification Proves (`citation_verifier.py`):**
  1. Every cited `evidence_id` (`E1..En`) existed in this turn's prompt.
  2. Every `supporting_quote` actually appears (whitespace-normalized) inside that cited chunk's canonical PostgreSQL text.
  3. The session has not expired and every cited document is still `ready` in PostgreSQL (rejecting mid-generation deletions or expired sessions).
  4. Client-returned metadata (`filename`, `page_number`, `char_start`, `char_end`) is always rebuilt from PostgreSQL, never copied from LLM output.
- **What It Does NOT Prove:** Exact substring matching proves quote existence and source grounding provenance, **not full semantic entailment** (an LLM could quote a valid sentence while subtly over-extrapolating in prose). Claims of "hallucination-free" RAG are intentionally avoided; semantic faithfulness requires live human/LLM-judge evaluation.

---

## 5. Production Reliability, Quotas & Data Lifecycle

- **Zero-Refund Outbound Accounting:** Both logical session turn caps (`20`) and server-wide outbound attempt caps (`120`) decrement **before** every Groq HTTP request—including transient `429`/`503` retries and JSON repair attempts—preventing runaway loops from exhausting free-tier quotas.
- **Explicit Privacy & Deleted Document Scrubbing:** Groq transmission requires explicit `external_processing_consented=true`. When a user deletes a document (`DELETE /api/v1/documents/{id}`), TutorGPT both enqueues Qdrant deletion and conservatively redacts the entire affected assistant response (`SOURCE_DELETED_REDACTED`) and excludes redacted turns from future generation prompts.

---

## 6. Same-Origin Next.js BFF Proxy & Why Not Client-Side CORS + `localStorage`?

- **Why a Same-Origin Next.js Proxy (`frontend/app/api/v1/[...path]`):** Storing bearer tokens in `localStorage` exposes session credentials to any XSS vector, while cross-origin SPA requests trigger third-party cookie blocking and force looser CORS rules. Routing `/api/v1/*` through server Route Handlers on the same Next.js origin keeps backend cookies first-party (`HttpOnly`, `SameSite=Lax`, `Secure` on HTTPS) and keeps `GROQ_API_KEY`, `DATABASE_URL`, and `BACKEND_INTERNAL_URL` invisible to client bundles (`NEXT_PUBLIC_*` free).
- **Honest Proxy Guardrails:** The proxy strictly allowlists path shapes (`isAllowedApiPath` with UUID checks) rather than acting as a wildcard HTTP forwarder (eliminating SSRF), rejects oversized streams incrementally (`4 KB` / `64 KB` / `10 MB + 256 KB` or `4.25 MB` on Vercel), sets `Cache-Control: no-store`, and never trusts `X-Forwarded-Proto` when preserving production `Secure` cookies.

---

## 7. Production Deployment & Free-Tier Tradeoffs (P3)

- **Why Hugging Face `cpu-basic` (`16 GB RAM`) vs. Render Free (`512 MB RAM`) for the Backend?** FastEmbed ONNX (`BAAI/bge-small-en-v1.5`) measured `313.0 MB` peak RSS during baseline retrieval alone; paired with Uvicorn, SQLAlchemy, and isolated `pypdf` subprocesses, `512 MB` risks OOM kills under concurrent traffic unless uploads are severely capped, whereas HF Docker Spaces (`cpu-basic`) provides `16 GB RAM` (`$0/hr`) subject to `48h` sleep and account eligibility.
- **Why Must Vercel Hobby Proxied Uploads Drop from `10 MB` to `4 MB`?** Vercel Hobby enforces a hard `4.5 MB` serverless body limit. Pairing backend `MAX_UPLOAD_BYTES=4194304` with proxy `PROXY_MAX_UPLOAD_BYTES=4456448` keeps the entire upload path honest (`DocumentLibrary` derives its UI cap from `session.max_upload_bytes` automatically), while `PUBLIC_DEMO_ONLY_MODE=true` allows locking public environments strictly to the `4` curated synthetic SHA-256 PDFs.
- **Why Shared Proxy Secret (`PROXY_SHARED_SECRET`) + Groq `8,000 TPM` Budgeting?** CORS is not authentication—a shared `X-TutorGPT-Proxy-Secret` header ensures attackers cannot hit the FastAPI backend directly to bypass BFF upload/demo rate limits. Meanwhile, Groq's free `openai/gpt-oss-20b` `8,000 TPM` ceiling means keeping evidence budgets disciplined (`2,000–3,000` tokens) is critical alongside `retrieval_only_fallback`.
