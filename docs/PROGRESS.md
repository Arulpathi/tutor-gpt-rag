# Project Progress — TutorGPT (`tutor-gpt-rag`)

**Current Phase:** P1C Implemented (`feature/p1c-grounded-generation-citations`, Pending Review)  
**Merged P0 PR #1 (`main`):** [`9f601d6`](https://github.com/Arulpathi/tutor-gpt-rag/commit/9f601d6f96b191edcdcc7dfc377ac76ee68973ec) ([CI Run `49356403916`](https://github.com/Arulpathi/tutor-gpt-rag/actions/runs/49356403916))  
**Merged P1A PR #2 (`main`):** [`3a12cda`](https://github.com/Arulpathi/tutor-gpt-rag/commit/3a12cdaf13bbaa698b9eba67097d07eb9eb56a9f) ([CI Run `49474497995`](https://github.com/Arulpathi/tutor-gpt-rag/actions/runs/49474497995))  
**Merged P1B PR #3 (`main`):** [`5825d16`](https://github.com/Arulpathi/tutor-gpt-rag/commit/5825d162c66de4238042cffc011dacf6bfeb0760) ([CI Run `49483991323`](https://github.com/Arulpathi/tutor-gpt-rag/actions/runs/49483991323))  
**Original Repo Status:** `Arulpathi/TutorGPT` verified `PRIVATE` (`forkCount: 0`, `stargazerCount: 0`)

---

## Completed Milestones

### P0, P1A & P1B (Merged to `main`)

- [x] Private clean-room repo setup, session auth & CSRF, isolated `pypdf` ingestion, page-aware BGE tokenization (`0001`), pinned FastEmbed CPU ONNX embeddings, generation-fenced Qdrant indexing + `vector_cleanup_outbox` (`0002`), BM25 + RRF hybrid search, and measured retrieval benchmarks (`docs/EVALUATION.md`).

### P1C — Grounded LLM Generation, Conversations & Citation Verification (Pending Review)

- [x] **Modular `LLMProvider` (`backend/app/providers/llm.py`):** Lazy `GroqLLMProvider` (`httpx` with zero hidden retries, verified `openai/gpt-oss-20b` native `json_schema` strict support + `json_object` capability registry, explicit `429`/`404`/`5xx`/timeout error types) and deterministic `FakeLLMProvider` for offline CI.
- [x] **Conversations & Scrubbing (`0003_p1c_conversations`, `conversations.py`):** Session-owned `conversations` & `conversation_messages` ORM/migration (`ON DELETE CASCADE`), `POST/GET/DELETE /api/v1/conversations*`, `POST /api/v1/chat`, bounded conversation/message limits, and synchronous historical citation redaction when source documents are deleted.
- [x] **Context Budgeting & Prompt Boundaries (`context_budget.py`, `prompting.py`):** Model-aware conservative token estimation (independent of BGE WordPiece), whole-chunk deduplication and admission (`3,000` evidence tokens, `6` recent turns, `700` max completion tokens), XML delimiter escaping (`<evidence>`, `<conversation_history>`), and external-processing consent gate (`EXTERNAL_PROCESSING_CONSENT_REQUIRED`).
- [x] **Deterministic Citation Verification & Quotas (`citation_verifier.py`, `chat_service.py`):** Unknown `E#` rejection, normalized quote matching, PostgreSQL session expiry + document readiness revalidation, safe `insufficient_evidence` / explicit `retrieval_only_fallback` / `provider_error` states, and zero-refund server outbound + per-session turn rate accounting.
- [x] **Grounded Generation Evaluation (`eval/generation_dataset.json`, `eval/run_generation_eval.py`):** 32 curated cases (`16` `dev` / `16` `held_out`); deterministic `FakeLLMProvider` + real `FastEmbed` run measured `0.962` citation ID/quote verification, `1.000` unanswerable refusal, `1.000` tested injection resistance, `0` isolation/stale-delete violations; live Groq evaluation honestly marked **Not Measured** (no `GROQ_API_KEY` present).
- [x] **Verified Local Checks (Python 3.12 Container + Compose Stack):**
  - `ruff check .` & `ruff format --check .` passed (`82 files already formatted`).
  - Unit & in-memory `pytest -v` passed (`102 passed, 5 skipped` without `TEST_POSTGRES_URL`).
  - Real PostgreSQL 16 (Alembic `0001`–`0003`) + Real Qdrant v1.13.4 integration `pytest -v backend/tests/test_postgres_integration.py` passed (`5 passed in 14.33s`).
  - `pip-audit -r requirements-dev.txt` passed (`No known vulnerabilities found`).
  - Full Docker Compose smoke test (`postgres:16-alpine` + `qdrant:v1.13.4` + `backend`) passed (`GET /health` `200`, `GET /ready` `200` with `version: "0.4.0"`).

---

## Next Milestone: P2 — Next.js TypeScript Frontend & Post-V1 Extensions

- [ ] Same-origin Next.js App Router + TypeScript + Tailwind UI (document library, upload progress, multi-turn grounded Q&A, citation evidence drawer, and explicit external-processing consent banner).
- [ ] Optional post-V1 OCR (`pytesseract`) / DOCX / Markdown ingestion and live cloud deployment verification.
