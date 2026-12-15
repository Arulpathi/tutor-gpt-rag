# Retrieval Evaluation Methodology & Benchmark Results — TutorGPT (`tutor-gpt-rag`)

> **Scope Note:** This document reports reproducible **P1B retrieval** benchmarks (`dense`, `bm25`, `hybrid` RRF). Answer generation, faithfulness, and citation accuracy belong to **P1C** and are **not** fabricated or evaluated here.

---

## 1. Benchmark Corpus & Ground-Truth Construction

- **Dataset:** [`eval/benchmark_dataset.json`](../eval/benchmark_dataset.json) (`tutorgpt-synthetic-retrieval-benchmark-v1`)
- **Corpus (`4` synthetic PDFs, `11` total indexed chunks at `384` tokens / `64` overlap):**
  1. `cs204_lecture_notes.pdf` (4 pages — hybrid retrieval notes, Table 2.1, refusal semantics, RRF math)
  2. `cs204_syllabus.pdf` (2 pages — course codes `CS204-FICT` / `CS101-FICT`, office hours, grading table, schedule)
  3. `cs204_benchmark_guide.pdf` (2 pages — Qdrant `HNSW-384`, `vector_cleanup_outbox`, error code table, limits)
  4. `untrusted_injection_sample.pdf` (2 pages — adversarial injection text treated strictly as untrusted data)
- **Human-Reviewable Span Labels:** Each answerable query maps to canonical `(filename, page_number, must_contain[])` spans matched with whitespace normalization against the ingested chunks at evaluation time, rather than brittle hard-coded UUIDs.
- **Strict Split Separation:** `28` queries partitioned cleanly into **`dev` (`14`: `12` answerable, `2` unanswerable)** and **`held_out` (`14`: `12` answerable, `2` unanswerable)**. Retrieval parameters (`candidate_k=20`, `rrf_k=60`, `top_k=5`) were left at initial defaults and never tuned against `held_out`.

---

## 2. Exact Metric Definitions & Denominator Handling

All ranking metrics are computed strictly over **answerable** queries (`N_ans = 24` total; `12` per split). **Unanswerable queries (`4` total) are excluded from Recall/Precision/MRR denominators** and reported separately so impossible queries do not distort retrieval ranking averages.

- **Recall@k:** `|Retrieved[1..k] ∩ Relevant| / |Relevant|` per answerable query, averaged over `N_ans`.
- **Precision@k:** `|Retrieved[1..k] ∩ Relevant| / k` (fixed `k` denominator, even when `< k` relevant chunks exist — note that on a `1`-relevant-chunk corpus, maximum achievable `Precision@5` is `0.200`, or slightly above `0.200` with multi-span queries).
- **MRR@5:** `1 / rank_first_relevant` within top `5` (else `0.0`), averaged over `N_ans`.
- **Hit Rate@5:** `1.0` if at least one relevant chunk appears in top `5` (else `0.0`), averaged over `N_ans`.
- **Warm Latency (`p50`, `p95`):** End-to-end `execute_retrieval_search` duration across all `28` queries (`14` per split) **after** an explicit cold-start embedding warmup call.
- **Session Isolation Probes:** Separate Session B attempts `GET /api/v1/documents/{id}` and filtered `POST /api/v1/retrieval/search` on Session A's documents; any response other than `404` increments `isolation_violations`.

---

## 3. Runtime Context & FastEmbed Resource Measurements

Measured inside Docker (`tutorgpt-dev:p1b` on `python:3.12-slim`) executing CPU ONNX inference:

| Measurement | Value |
| :--- | :--- |
| **Platform / Runtime** | `Linux-6.18.33.2-microsoft-standard-WSL2-x86_64-with-glibc2.41`, Python `3.12.16`, `8` CPUs |
| **Embedding Model & Revision** | `BAAI/bge-small-en-v1.5` (`5c38ec7c405ec4b44b94cc5a9bb96e735b38267a`) |
| **FastEmbed ONNX Weights** | `Qdrant/bge-small-en-v1.5-onnx-Q` (`aa8f8b060edb00e03bfdd08813a2949946c8ba55`, `384d` verified) |
| **Disk Footprint / Peak RSS** | `~67 MB` quantized ONNX weight artifact (`191.52 MB` full HF Hub cache dir) / `313.0 MB` peak container RSS |
| **Cold-Start Model Init** | `9993.03 ms` (first uncached HF download + ONNX load) / `397.03–404.31 ms` (warm disk cache) |
| **Indexing Throughput (`11` chunks)** | `1625.83–2128.04 ms` (`5.17–6.77 chunks/s`) |
| **Vector Store Mode** | Qdrant `:memory:` (default runner) + verified remote HTTP Qdrant (`TEST_QDRANT_URL`) in CI/Compose |

---

## 4. Measured Benchmark Results (`fastembed`, `BAAI/bge-small-en-v1.5`)

Machine-readable reports are stored in [`eval/results/`](../eval/results/).

### Full Suite (`split=all`: `24` Answerable / `4` Unanswerable)

| Mode | R@1 | R@3 | R@5 | P@1 | P@3 | P@5 | MRR@5 | Hit@5 | p50 (ms) | p95 (ms) | Unans Top-1 Mean | Violations |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`dense`** | 0.750 | 0.938 | 1.000 | 0.792 | 0.333 | 0.217 | 0.872 | 1.000 | 20.48 | 41.80 | 0.5343 (cosine) | 0 |
| **`bm25`** | **0.938** | **1.000** | 1.000 | **0.958** | **0.361** | 0.217 | **0.979** | 1.000 | **2.32** | **3.92** | 3.1328 (BM25) | 0 |
| **`hybrid`** | 0.875 | 0.979 | 1.000 | 0.917 | 0.347 | 0.217 | 0.958 | 1.000 | 19.51 | 23.42 | 0.0323 (RRF) | 0 |

### Split Breakdown (`dev` vs. Untouched `held_out`)

| Split | Mode | Ans/Unans | R@1 | R@3 | R@5 | P@1 | MRR@5 | Hit@5 | p50 (ms) | p95 (ms) |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`dev`** | `dense` | 12 / 2 | 0.625 | 0.917 | 1.000 | 0.667 | 0.785 | 1.000 | 17.79 | 21.29 |
| **`dev`** | `bm25` | 12 / 2 | **0.958** | 1.000 | 1.000 | **1.000** | **1.000** | 1.000 | 2.73 | 4.52 |
| **`dev`** | `hybrid` | 12 / 2 | 0.792 | 1.000 | 1.000 | 0.833 | 0.917 | 1.000 | 20.28 | 24.15 |
| **`held_out`** | `dense` | 12 / 2 | 0.875 | 0.958 | 1.000 | 0.917 | 0.958 | 1.000 | 16.73 | 19.64 |
| **`held_out`** | `bm25` | 12 / 2 | 0.917 | **1.000** | 1.000 | 0.917 | 0.958 | 1.000 | 2.96 | 4.11 |
| **`held_out`** | `hybrid` | 12 / 2 | **0.958** | 0.958 | 1.000 | **1.000** | **1.000** | 1.000 | 19.48 | 23.99 |

---

## 5. Honest Interpretation & Failure Analysis

1. **Why `bm25` scored highest overall (`all` MRR@5 `0.979` vs. `hybrid` `0.958` vs. `dense` `0.872`):** On an `11`-chunk technical corpus containing exact identifiers (`CS204-FICT`, `ERR_TOKEN_BUDGET`, `ERR_OUTBOX_RETRY`, `RLIMIT_AS`, `HNSW-384`), BM25 captures exact symbol matches cleanly (`dev-03`, `ho-08`), whereas unweighted RRF (`dense` + `bm25` equal `1/(60+rank)`) occasionally pulls a rank-1 dense conceptual chunk slightly ahead of an exact-match BM25 chunk on `dev`.
2. **Where `hybrid` excelled (`held_out` MRR@5 `1.000`, `P@1` `1.000`):** On the untouched `held_out` split—which mixes semantic paraphrases (`ho-01`, `ho-04`), exact IDs (`ho-05`, `ho-08`), and multi-document queries (`ho-10`)—`hybrid` outperformed both `dense` (`0.875` R@1) and `bm25` (`0.917` R@1), reaching `0.958` R@1 and `1.000` MRR@5 while keeping warm p95 latency at `23.99 ms`.
3. **Why unanswerable refusal cannot rely on similarity thresholds alone:** Unanswerable queries (`dev-13`, `dev-14`, `ho-13`, `ho-14`) still produced top-1 dense cosine scores averaging `0.534` and positive BM25 scores (`3.13`). Because top-k retrieval always returns nearest neighbors when documents exist, reliable refusal belongs to the **P1C** grounded verifier and strict context prompting layer.

---

## 6. Reproducing Locally

```bash
python -m eval.run_retrieval_eval --provider fastembed --split all --qdrant-mode memory --output-json eval/results/p1b_fastembed_all.json
```

Use `--provider fake` in offline CI tests to verify the entire evaluation harness deterministically with zero network dependency.
