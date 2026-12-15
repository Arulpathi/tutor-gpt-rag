# Engineering Interview Guide — TutorGPT (`tutor-gpt-rag`)

Concise architectural explanations, failure modes, and measured tradeoffs for AI Engineer, Applied AI Engineer, and Python Backend Engineer interviews.

---

## 1. Why `FastEmbed` ONNX + `openai/gpt-oss-20b` Over Custom `httpx` Instead of LangChain / PyTorch?

- **Embeddings (`fastembed` + `Qdrant/bge-small-en-v1.5-onnx-Q`):** Eliminates PyTorch (~1.5+ GB) while keeping CPU RSS at `313.0 MB` and warm query latency at `16–25 ms`. Because `fastembed.TextEmbedding` exposes no `revision=` argument, we explicitly resolve `huggingface_hub.snapshot_download(repo_id=..., revision=...)` first and load via `specific_model_path` + `local_files_only=True`.
- **LLM Client (`httpx.Client(transport=HTTPTransport(retries=0))` vs. SDK):** Calling Groq's OpenAI-compatible Chat Completions API directly via already-audited `httpx==0.29.0` avoids hidden SDK retry loops that silently double API consumption or mask latency.
- **Groq Model & Structured Output Registry:** Verified Groq model `openai/gpt-oss-20b` (`131,072` context) supports native `response_format: {type: "json_schema", strict: true}`, whereas `llama-3.1-8b-instant` / `llama-3.3-70b-versatile` use `json_object` mode paired with bounded schema validation + at most one repair attempt.

---

## 2. Why Dual Storage (PostgreSQL + Qdrant) Without 2PC, and Generation-Fenced Outbox Cleanup?

- **PostgreSQL** owns sessions, document lifecycles, canonical chunks, conversations, and messages; **Qdrant** owns `384d` cosine vectors with minimal metadata (`session_id`, `document_id`, `indexing_generation`, `embedding_model`, `embedding_version` — zero raw text).
- **Concurrency Race Prevented in P1B Review:** If Indexing Attempt 1 fails (`generation=1`) and temporarily cannot delete Qdrant vectors, it queues `(doc_id, indexing_generation=1)` in `vector_cleanup_outbox`. When Retry Attempt 2 succeeds (`generation=2`), delayed Attempt 1 cleanup deletes **only** `indexing_generation=1`, leaving Attempt 2 vectors untouched. Moreover, retrieval always finishes with a PostgreSQL query revalidating `SessionRecord.expires_at > now`, `status == "ready"`, active `(embedding_model, embedding_version)`, and `indexing_generation`.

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
- **Honest Proxy Guardrails:** The proxy strictly allowlists path shapes (`isAllowedApiPath` with UUID checks) rather than acting as a wildcard HTTP forwarder (eliminating SSRF), and forwards `Set-Cookie` headers cleanly while checking `isHttpsRequest` so local `127.0.0.1` HTTP works without weakening production HTTPS `Secure` flags.
