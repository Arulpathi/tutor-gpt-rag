# Project Progress — TutorGPT (`tutor-gpt-rag`)

**Current Phase:** P2 Starting (`feature/p2-professional-frontend` from merged `main`)  
**Merged P0 PR #1 (`main`):** [`9f601d6`](https://github.com/Arulpathi/tutor-gpt-rag/commit/9f601d6f96b191edcdcc7dfc377ac76ee68973ec) ([CI Run `49356403916`](https://github.com/Arulpathi/tutor-gpt-rag/actions/runs/49356403916))  
**Merged P1A PR #2 (`main`):** [`3a12cda`](https://github.com/Arulpathi/tutor-gpt-rag/commit/3a12cdaf13bbaa698b9eba67097d07eb9eb56a9f) ([CI Run `49474497995`](https://github.com/Arulpathi/tutor-gpt-rag/actions/runs/49474497995))  
**Merged P1B PR #3 (`main`):** [`5825d16`](https://github.com/Arulpathi/tutor-gpt-rag/commit/5825d162c66de4238042cffc011dacf6bfeb0760) ([CI Run `49483991323`](https://github.com/Arulpathi/tutor-gpt-rag/actions/runs/49483991323))  
**Merged P1C PR #4 (`main`):** [`2e0a6d9`](https://github.com/Arulpathi/tutor-gpt-rag/commit/2e0a6d9581fc36bc2205b6b21f1cb736422ef0ae) ([CI Run `49491998341`](https://github.com/Arulpathi/tutor-gpt-rag/actions/runs/49491998341))  
**Original Repo Status:** `Arulpathi/TutorGPT` verified `PRIVATE` (`forkCount: 0`, `stargazerCount: 0`)

---

## Completed Milestones

### P0, P1A & P1B (Merged to `main`)

- [x] Private clean-room repo setup, session auth & CSRF, isolated `pypdf` ingestion, page-aware BGE tokenization (`0001`), pinned FastEmbed CPU ONNX embeddings, generation-fenced Qdrant indexing + `vector_cleanup_outbox` (`0002`), BM25 + RRF hybrid search, and measured retrieval benchmarks (`docs/EVALUATION.md`).

### P1C — Grounded LLM Generation, Conversations & Citation Verification (Merged to `main`)

- [x] **Modular `LLMProvider` (`backend/app/providers/llm.py`):** Lazy `GroqLLMProvider` (`httpx` with zero hidden retries, verified `openai/gpt-oss-20b` native `json_schema` strict support + `json_object` capability registry, explicit `429`/`404`/`5xx`/timeout error types) and deterministic `FakeLLMProvider` (`is_external = False`) for offline CI.
- [x] **Conversations, Concurrency & Privacy Redaction (`0003_p1c_conversations`, `conversations.py`, `chat_service.py`):** Session-owned `conversations` & `conversation_messages` ORM/migration (`ON DELETE CASCADE`), `POST/GET/DELETE /api/v1/conversations*`, `POST /api/v1/chat`, atomic `SessionRecord FOR UPDATE -> ConversationRecord FOR UPDATE` row-lock ordering on both conversation creation paths and message quota enforcement, in-process `ConversationTurnGuard`, and conservative full assistant-turn redaction (`SOURCE_DELETED_REDACTED`) on document deletion excluding redacted assistant turns from future LLM history context.
- [x] **Context Budgeting & Prompt Boundaries (`context_budget.py`, `prompting.py`):** Model-aware conservative token estimation (independent of BGE WordPiece), whole-chunk deduplication and admission (`3,000` evidence tokens, `6` recent turns, `700` max completion tokens), post-escaping + JSON-schema serialization validation via `validate_serialized_prompt_budget` (covering initial and repair prompts), XML delimiter escaping (`<evidence>`, `<conversation_history>`), and external-processing consent gate (`EXTERNAL_PROCESSING_CONSENT_REQUIRED`).
- [x] **Per-Evidence Citation Verification, Race Revalidation & Separated Accounting (`citation_verifier.py`, `chat_service.py`):** Schema-enforced 1-to-1 `{evidence_id, quote}` pairing verified individually against each `E#`'s canonical PostgreSQL chunk text, pre-attempt & pre-fallback authorization revalidation plus final transactional commit revalidation, separated `outbound_attempts`/`external_http_attempts` (`0` for `fake`) vs. `provider_invocations`/`fake_invocations`/`retry_attempts`/`repair_attempts`, and zero-refund quota reservation immediately before external HTTP dispatch.
- [x] **Grounded Generation Evaluation (`eval/generation_dataset.json`, `eval/run_generation_eval.py`):** 32 curated cases (`16` `dev` / `16` `held_out`) guarded by cumulative outbound budget tracking (`_BudgetedEvalLLMProvider`); deterministic `FakeLLMProvider` + real `FastEmbed` run measured `0.962` citation ID/quote verification, `1.000` unanswerable refusal, `1.000` tested injection resistance, `0` isolation/stale-delete violations, and `0` external HTTP requests (`34` fake invocations); live Groq evaluation honestly marked **Not Measured** (no `GROQ_API_KEY` present).
- [x] **Verified Local Checks (Python 3.12 Container + Compose Stack):**
  - `ruff check .` & `ruff format --check .` passed (`85 files`).
  - Unit & in-memory `pytest -v` passed (`108 passed, 6 skipped` without `TEST_POSTGRES_URL`).
  - Real PostgreSQL 16 (Alembic `0001`–`0003`) + Real Qdrant v1.13.4 integration `pytest -v backend/tests/test_postgres_integration.py` passed (`6 passed`, including multi-worker concurrency & quota lock tests).
  - `pip-audit -r requirements-dev.txt` passed (`No known vulnerabilities found`).
  - Full Docker Compose smoke test (`postgres:16-alpine` + `qdrant:v1.13.4` + `backend`) passed (`GET /health` `200`, `GET /ready` `200` with `version: "0.4.0"`).

---

## Next Milestone: P2 — Next.js TypeScript Frontend & Post-V1 Extensions

- [ ] Same-origin Next.js App Router + TypeScript + Tailwind UI (document library, upload progress, multi-turn grounded Q&A, citation evidence drawer, and explicit external-processing consent banner).
- [ ] Optional post-V1 OCR (`pytesseract`) / DOCX / Markdown ingestion and live cloud deployment verification.
