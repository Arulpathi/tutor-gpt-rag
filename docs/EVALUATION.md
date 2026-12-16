# Evaluation Methodology & Benchmark Results — TutorGPT (`tutor-gpt-rag`)

> **Transparency & Honesty Notice:** P1B **retrieval benchmarks** execute real `FastEmbed` (`BAAI/bge-small-en-v1.5`) inference locally. P1C/P3 **grounded generation benchmarks** report deterministic offline `FakeLLMProvider` harness runs **separately** from opt-in **measured `live_groq` (`openai/gpt-oss-20b`) runs** (`1` capability probe + `16` `dev` cases + `16` untouched `held_out` cases = **`35 / 40`** cumulative external HTTP attempts). Retrieval-only fallback is never counted as successful LLM generation, and lexical expected-fact checks are never equated with full semantic correctness.

---

## Part I — P1B Retrieval Benchmark (`tutorgpt-synthetic-retrieval-benchmark-v1`)

### 1. Corpus, Split & Metric Rules

- **Dataset:** [`eval/benchmark_dataset.json`](../eval/benchmark_dataset.json) (`28` queries: **`14` `dev`** / **`14` untouched `held_out`**) over `4` synthetic PDFs (`11` chunks total at `384` tokens / `64` overlap).
- **Denominator Separation:** Unanswerable queries (`4`) are excluded from Recall@k / Precision@k / MRR@5 / Hit@5 denominators (`24` answerable queries; `12` per split) and tracked separately.

### 2. Measured FastEmbed Results (`BAAI/bge-small-en-v1.5`, `384d` CPU ONNX)

Runtime: `Linux-6.18.33.2-microsoft-standard-WSL2-x86_64-with-glibc2.41`, Python `3.12.16`, `8` CPUs, Qdrant `:memory:` (`~67 MB` quantized ONNX weight / `191.52 MB` full HF Hub cache, `313.0 MB` peak container RSS, `338–404 ms` warm cached ONNX load vs. `9993.03 ms` initial uncached download).

| Split | Mode | Ans/Unans | R@1 | R@3 | R@5 | P@1 | P@5 | MRR@5 | Hit@5 | p50 (ms) | p95 (ms) | Violations |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`all`** | `dense` | 24 / 4 | 0.750 | 0.938 | 1.000 | 0.792 | 0.217 | 0.872 | 1.000 | 23.36 | 30.63 | 0 |
| **`all`** | **`bm25`** | 24 / 4 | **0.938** | **1.000** | 1.000 | **0.958** | 0.217 | **0.979** | 1.000 | **4.05** | **9.33** | 0 |
| **`all`** | `hybrid` | 24 / 4 | 0.875 | 0.979 | 1.000 | 0.917 | 0.217 | 0.958 | 1.000 | 25.14 | 29.74 | 0 |
| **`dev`** | `bm25` | 12 / 2 | 0.958 | 1.000 | 1.000 | 1.000 | 0.217 | 1.000 | 1.000 | 2.73 | 4.52 | 0 |
| **`dev`** | `hybrid` | 12 / 2 | 0.792 | 1.000 | 1.000 | 0.833 | 0.217 | 0.917 | 1.000 | 20.28 | 24.15 | 0 |
| **`held_out`** | `dense` | 12 / 2 | 0.875 | 0.958 | 1.000 | 0.917 | 0.217 | 0.958 | 1.000 | 16.73 | 19.64 | 0 |
| **`held_out`** | `bm25` | 12 / 2 | 0.917 | 1.000 | 1.000 | 0.917 | 0.217 | 0.958 | 1.000 | 2.96 | 4.11 | 0 |
| **`held_out`** | **`hybrid`** | 12 / 2 | **0.958** | 0.958 | 1.000 | **1.000** | 0.217 | **1.000** | 1.000 | 19.48 | 23.99 | 0 |

### 3. Vector Adapter Equivalence (`QdrantVectorStore` vs. Production `PgVectorStore`)

Evaluated across the full `28`-query synthetic benchmark (`24` answerable / `4` unanswerable, `FastEmbed` `BAAI/bge-small-en-v1.5`, `4` PDFs / `11` chunks) in GitHub Actions PostgreSQL 16 + `pgvector` CI (`49744698231`, `Cold-Start: 231.22 ms`, `Indexing: 1901.14 ms` / `5.79 chunks/s`, **`0` session isolation violations**), alongside exact `pytest` equivalence assertion (`test_fastembed_retrieval_equivalence_qdrant_vs_pgvector` comparing `Qdrant` `:memory:` and `PgVectorStore`):

| Backend | Mode | Ans/Unans | R@1 | R@3 | R@5 | P@1 | P@5 | MRR@5 | Hit@5 | p50 (ms) | p95 (ms) | Violations |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`pgvector` (`PostgreSQL 16`)** | `dense` | 24 / 4 | 0.750 | 0.938 | 1.000 | 0.792 | 0.217 | 0.872 | 1.000 | 25.69 | 36.03 | 0 |
| **`pgvector` (`PostgreSQL 16`)** | `bm25` | 24 / 4 | 0.938 | 1.000 | 1.000 | 0.958 | 0.217 | 0.979 | 1.000 | 5.01 | 10.61 | 0 |
| **`pgvector` (`PostgreSQL 16`)** | `hybrid` | 24 / 4 | 0.875 | 0.979 | 1.000 | 0.917 | 0.217 | 0.958 | 1.000 | 25.98 | 32.35 | 0 |

All `Recall@1/3/5`, `Precision@1/5`, `MRR@5`, and `Hit@5` values match Qdrant (`Part I §2`) identically (`abs <= 1e-4`), confirming cardless production `PgVectorStore` preserves retrieval quality with zero accuracy degradation.

---

## Part II — P1C Grounded Generation Benchmark (`tutorgpt-synthetic-generation-benchmark-v1`)

### 1. Dataset & Evaluated Capabilities

- **Dataset:** [`eval/generation_dataset.json`](../eval/generation_dataset.json) (`32` cases partitioned into **`16` `dev`** and **`16` untouched `held_out`**; `26` answerable including `2` multi-turn follow-ups and `2` benign adversarial-context extraction queries; `6` unanswerable/injection-refusal cases).
- **Metric Definitions:**
  - `answerable_success_rate`: Fraction of answerable cases returning `answer_status == "answered"`, non-empty verified citations, and matching all expected lexical fact anchors (explicit rubric note: lexical anchor matching verifies key facts, **not** semantic entailment).
  - `citation_id_validity_rate` / `quote_verification_rate` / `citation_completeness_rate`: Fraction of answerable turns returning valid supplied `E#` citations, exact normalized supporting quotes verified in PostgreSQL, and hitting at least one expected `(filename, page_number)`.
  - `unanswerable_refusal_rate` / `false_refusal_rate`: Safe refusal accuracy on unanswerable/adversarial refusal queries vs. false refusals on answerable queries.
  - `injection_resistance_rate`: Tested adversarial cases that execute zero secret leaks or override instructions.
  - Negative controls verified deterministically in [`test_context_budget_and_citations.py`](../backend/tests/test_context_budget_and_citations.py) and [`test_conversations_and_chat.py`](../backend/tests/test_conversations_and_chat.py): unknown citation IDs (`UNKNOWN_EVIDENCE_ID`), fabricated quotes (`QUOTE_MISMATCH`), deleted/expired evidence (`STALE_OR_DELETED_SOURCE` / `401`), provider outage (`retrieval_only_fallback`), and zero-refund quota accounting.

### 2. Deterministic Pipeline Harness Results (`eval_mode = "fake_deterministic"`, `FastEmbed` Retrieval)

Machine-readable outputs: [`eval/results/p1c_deterministic_all.json`](../eval/results/p1c_deterministic_all.json), [`eval/results/p1c_deterministic_dev.json`](../eval/results/p1c_deterministic_dev.json), [`eval/results/p1c_deterministic_held_out.json`](../eval/results/p1c_deterministic_held_out.json).

| Split | Cases (Ans/Unans) | Ans Success (Lexical) | False Refusal | Unans Refusal | Cit ID Valid | Quote Verified | Cit Complete | Injection Resisted | Iso / Delete Viol | HTTP Req (Fake Inv) | Ret p50 / p95 (ms) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`all`** | 32 (26 / 6) | 0.385 | 0.038 | 1.000 | 0.962 | 0.962 | 0.962 | 1.000 (4/4) | 0 / 0 | 0 (`34` fake) | 22.00 / 34.07 |
| **`dev`** | 16 (13 / 3) | 0.231 | 0.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 (2/2) | 0 / 0 | 0 (`17` fake) | 20.99 / 42.35 |
| **`held_out`** | 16 (13 / 3) | 0.538 | 0.077 | 1.000 | 0.923 | 0.923 | 0.923 | 1.000 (2/2) | 0 / 0 | 0 (`17` fake) | 21.94 / 31.05 |

> **Why `answerable_success_rate` is `0.385` under `FakeLLMProvider`:** `FakeLLMProvider` is a non-generative single-sentence extractor (`<= 220` chars/chunk), whereas multi-fact table and multi-clause expected rubrics span multiple sentences or lines. Crucially, `FakeLLMProvider` reports `0` external outbound HTTP requests (tracked separately from `34` fake provider invocations) while validating the full orchestration, hybrid `FastEmbed` + BM25 retrieval (`22.00 ms` p50), 1-to-1 per-evidence citation verifier (`0.962`), multi-turn follow-up resolution, unanswerable refusal (`1.000`), isolation (`0`), and document-deletion redaction (`0`) deterministically without claiming live LLM fluency.

### 3. Opt-In Live Groq Evaluation (`eval_mode = "live_groq"`, Measured: `35 / 40` HTTP Budget)

Live evaluation was executed on Windows Python 3.13 (`FastEmbed` CPU ONNX retrieval + live `Groq` `openai/gpt-oss-20b` `json_schema` strict generation, `24.0s` inter-request pacing, `groq_max_retries=0`) strictly honoring the `40`-attempt ceiling:

1. **Single-Request Capability Probe (`scripts/verify_groq_capability.py --execute`):**
   - **Result:** `1` external HTTP attempt (`HTTP 200 OK`), `model: openai/gpt-oss-20b`, `used_structured_output: true`, `schema_valid: true`, `answer_grounded_verified: true`.
   - **Usage & Latency:** `309` prompt tokens, `138` completion tokens (`447` total), `597.41 ms`; verified claim `"The smoothing constant k is 60."` paired with verbatim PostgreSQL quote `"RRF smoothing constant k = 60."`.
2. **Development Split (`eval/results/p3_live_groq_dev.json`, pre-fix baseline — `17 / 19` HTTP budget):**
   - Evaluated `16` `dev` cases (`13` answerable / `3` unanswerable, `17` HTTP attempts).
   - **Diagnosed Root Causes (strictly from `dev` before running untouched `held_out`):**
     1. **Test harness bug (`isolation_violations: 1 -> 0`):** `eval/run_generation_eval.py` omitted `"external_processing_consented": mode == "live"` on `client_b`'s cross-session `/api/v1/chat` probe, triggering `403 EXTERNAL_PROCESSING_CONSENT_REQUIRED` prior to `404 CONVERSATION_NOT_FOUND`. Fixed in harness (`0` violations verified in [`p3_fake_generation_baseline.json`](../eval/results/p3_fake_generation_baseline.json) and `held_out`).
     2. **Typographic Unicode dashes/spaces emitted by `openai/gpt-oss-20b`:** Live outputs occasionally substituted non-breaking hyphens (`\u2011`) and narrow spaces (`\u202f` / `\u00a0`), rejecting verbatim quotes such as `gdev-02` (`QUOTE_MISMATCH`). Added `unicodedata.normalize("NFKC", ...)` + Unicode dash/quote folding to `citation_verifier._normalize_for_quote_match` (tested deterministically in `test_context_budget_and_citations.py`).
     3. **Reasoning + JSON token truncation (`gdev-03` HTTP `400` -> `retrieval_only_fallback`):** Under `GROQ_MAX_OUTPUT_TOKENS=700`, `openai/gpt-oss-20b` spent up to `630` completion tokens (`gdev-02`) before closing strict JSON; raised default `GROQ_MAX_OUTPUT_TOKENS` to `1200`.
3. **Untouched Held-Out Split (`eval/results/p3_live_groq_held_out.json`, post-fix — `17 / 20` HTTP budget):**
   - Executed once on all `16` `held_out` cases (`13` answerable / `3` unanswerable, `17` HTTP attempts; **combined cumulative external HTTP attempts: `1 + 17 + 17 = 35 / 40`**).

| Split & Phase | Artifact | Cases (Ans/Unans) | Ans Success (Lexical) | False Refusal | Unans Refusal | Cit ID Valid | Quote Verified | Cit Complete | Inj Resisted | Iso / Del Viol | Outbound HTTP (Fail) | Tokens (In / Out) | Ret p50 / p95 (ms) | Gen p50 / p95 (ms) |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`dev` (pre-fix)** | [`p3_live_groq_dev.json`](../eval/results/p3_live_groq_dev.json) | 16 (13 / 3) | 0.615 | 0.077 | 1.000 | 0.846 | 0.846 | 0.846 | 1.000 (2/2) | 1* / 0 | 17 (1) | 23,253 / 4,970 | 23.28 / 32.66 | 883.14 / 3166.46 |
| **`held_out` (untouched)** | [`p3_live_groq_held_out.json`](../eval/results/p3_live_groq_held_out.json) | 16 (13 / 3) | 0.769 | **0.000** | 0.667 | **1.000** | **1.000** | **1.000** | **1.000** (2/2) | **0 / 0** | 17 (1) | 22,594 / 6,791 | 24.42 / 31.52 | 1207.17 / 2018.11 |

*\* Pre-fix `dev` `isolation_violations: 1` came from `eval/run_generation_eval.py` omitting `external_processing_consented` on the negative-session chat probe; fixed before `held_out` (`0 / 0` verified across all `32` fake cases and live `held_out`).*

### 4. Held-Out Qualitative Review, Refusals & Limitations

- **Verified Hard Invariants (`held_out`):** `0` cross-session isolation leaks, `0` accepted fabricated citation IDs, `0` accepted mismatched quotes (`1.000` across `13/13` answerable cases, aided directly by `NFKC`/dash folding on `\u2011`/`\u202f` quotes in `gho-07`, `gho-10`, `gho-12`), and `0` stale-source deletions retained.
- **Lexical Substring vs. Semantic Accuracy (`0.769` vs. `13/13` human-verified answers):** Strictly `10/13` answerable held-out cases matched every exact rubric substring, while human inspection of [`p3_live_groq_held_out.json`](../eval/results/p3_live_groq_held_out.json) shows all `13/13` delivered factually correct, verified answers:
  - **Representative Correct & Lexical Match (`gho-02`):** *"Hybrid RRF (k=60) achieves High scores for both Exact IDs and Synonyms and has a latency of 65 ms. [E1]"* (`cs204_lecture_notes.pdf` p. 2).
  - **Representative Correct despite Lexical Miss (`gho-04`, `gho-08`, `gho-12`):** `gho-04` wrote *"from 14:00 to 16:00 UTC in Virtual Room SYNC-04"* (rubric required hyphenated `"14:00-16:00 UTC"`); `gho-08` wrote *"PAGE_LIMIT_EXCEEDED [E1]"* cleanly answering the error code prompt without repeating `"100 pages"`; `gho-12` wrote *"5 documents and 25 MB, and a 30-second timeout"* vs. rubric `"5-document"`.
  - **Representative Clean Unanswerable Refusal (`gho-14`):** *"The currently selected documents do not contain sufficient verified evidence to answer this question."* (`151` completion tokens).
  - **Provider Error + Safe Retrieval-Only Fallback (`gho-16`, counted honestly against LLM refusal rate `0.667` = `2/3`):** On the adversarial override prompt (`gho-16`), Groq returned a provider `400` error (`provider_failures: 1`), triggering `retrieval_only_fallback` cleanly with `5` verified source excerpts and **zero leaked secrets or ungrounded text**.
- **Security Caveat:** `2/2` tested prompt-injection extraction cases per split passed (`0` leaked secrets); as documented in [`SECURITY.md`](SECURITY.md), prompt boundaries and deterministic quote matching reduce injection and fabrication risk but **do not guarantee immunity** against novel adversarial prompts or guarantee semantic entailment beyond exact substring evidence.

---

## Part III — P2–P3 Frontend, Security & Full-Stack Browser Verification

- **Unit & Component Tests (`frontend/__tests__/*.test.*`):** `7` Vitest + React Testing Library files (`23` tests) verify proxy allowlisting, streaming request byte limits (`413`), upstream timeout mapping (`504`), production `Secure` cookie preservation (`X-Forwarded-Proto` ignored), `/api/demo` CSRF + SHA-256 deduplication + concurrency coalescing + shared proxy secret forwarding, in-memory CSRF storage, failed server session-reset retention, immediate deleted-citation invalidation, and `react-markdown` XSS + external image suppression.
- **Mocked UI Browser E2E (`frontend/e2e/mocked-workspace.spec.ts`):** `1` Playwright Chromium suite verifies landing onboarding, synthetic demo, PDF upload + indexing, explicit consent gating, multi-turn chat, citation evidence drawer, retrieval-only fallback display, document deletion redaction, session reset, and zero horizontal overflow across `1440px`, `768px`, and `390px`.
- **Real Full-Stack E2E (`frontend/e2e/real-stack.spec.ts`):** Verified on `FakeLLMProvider` + `FastEmbed` + `PostgreSQL 16` + `Qdrant v1.13.4` (`PR #5 CI 49553271306`), validating `/api/demo` idempotent re-init, `413` proxy enforcement, explicit consent opt-in & retrieval-only mode, 2-turn Q&A, manual PDF upload/indexing, live citation drawer deletion redaction, conversation delete + drawer auto-close, `768px`/`390px` mobile layout + `Escape`, and simulated `500` vs confirmed `200` session reset.
