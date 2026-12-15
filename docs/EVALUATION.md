# Evaluation Methodology & Benchmark Results — TutorGPT (`tutor-gpt-rag`)

> **Transparency & Honesty Notice:** P1B **retrieval benchmarks** execute real `FastEmbed` (`BAAI/bge-small-en-v1.5`) inference locally. P1C **grounded generation benchmarks** report deterministic offline `FakeLLMProvider` harness results separately; **live Groq LLM evaluation was NOT executed** in this environment because no `GROQ_API_KEY` is configured and is explicitly marked **Not Measured** below. Retrieval-only fallback is never counted as successful LLM generation, and lexical expected-fact checks are never presented as full semantic correctness.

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

### 3. Opt-In Live Groq Evaluation (`eval_mode = "live_groq"`)

- **Status:** **Not Measured** — `GROQ_API_KEY` is not configured in this workspace or GitHub Actions CI. Live scores are never fabricated.
- **Reproducible Opt-In Verification Commands (once a free-tier `GROQ_API_KEY` is configured):**

```powershell
$env:GROQ_API_KEY = "gsk_..."
# 1. Verify single-request model availability + strict structured output + answer grounding (budget: 1):
python -m scripts.verify_groq_capability --execute
# 2. Run curated benchmark with 24s TPM pacing under strict budgets (dev <= 19, held_out <= 20; total <= 40):
python -m eval.run_generation_eval --mode live --embedding-provider fastembed --split dev --max-requests 19 --output-json eval/results/p3_live_groq_dev.json
python -m eval.run_generation_eval --mode live --embedding-provider fastembed --split held_out --max-requests 20 --output-json eval/results/p3_live_groq_held_out.json
```

---

## Part III — P2–P3 Frontend, Security & Full-Stack Browser Verification

- **Unit & Component Tests (`frontend/__tests__/*.test.*`):** `7` Vitest + React Testing Library files (`20` tests) verify proxy allowlisting, streaming request byte limits (`413`), upstream timeout mapping (`504`), production `Secure` cookie preservation (`X-Forwarded-Proto` ignored), `/api/demo` CSRF + SHA-256 deduplication + concurrency coalescing + shared proxy secret forwarding, in-memory CSRF storage, failed server session-reset retention, immediate deleted-citation invalidation, and `react-markdown` XSS + external image suppression.
- **Mocked UI Browser E2E (`frontend/e2e/mocked-workspace.spec.ts`):** `1` Playwright Chromium suite verifies landing onboarding, synthetic demo, PDF upload + indexing, explicit consent gating, multi-turn chat, citation evidence drawer, retrieval-only fallback display, document deletion redaction, session reset, and zero horizontal overflow across `1440px`, `768px`, and `390px`.
- **Real Full-Stack E2E (`frontend/e2e/real-stack.spec.ts`):** Verified on `FakeLLMProvider` + `FastEmbed` + `PostgreSQL 16` + `Qdrant v1.13.4` (`PR #5 CI 49553271306`), validating `/api/demo` idempotent re-init, `413` proxy enforcement, explicit consent opt-in & retrieval-only mode, 2-turn Q&A, manual PDF upload/indexing, live citation drawer deletion redaction, conversation delete + drawer auto-close, `768px`/`390px` mobile layout + `Escape`, and simulated `500` vs confirmed `200` session reset.
