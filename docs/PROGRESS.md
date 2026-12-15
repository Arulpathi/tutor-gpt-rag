# Project Progress — TutorGPT (`tutor-gpt-rag`)

**Current Phase:** P2 Implemented (`feature/p2-professional-frontend`, Pending Review)  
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

## In Progress / Pending Review: P2 — Professional Frontend & Same-Origin Workspace (`feature/p2-professional-frontend`)

- [x] **Typed Next.js 15 Frontend (`frontend/`):** App Router, strict TypeScript (`schema.d.ts` generated from `frontend/openapi.json`), Tailwind CSS v4, light/dark color-scheme theme toggle (`<meta name="color-scheme">`), TanStack Query, Lucide icons, and accessible native `<dialog>` confirmation modals.
- [x] **Same-Origin Proxy & Synthetic Demo Onboarding:** Allowlisted BFF routes (`/api/v1/[...path]`, `/api/health`, `/api/demo`) preserving first-party `HttpOnly` session cookies and memory-only `X-CSRF-Token` without `localStorage` credential storage or SSRF.
- [x] **Document Intelligence Workspace UI:** Landing screen + 1-click session-isolated synthetic demo, drag-and-drop & file picker PDF upload (`XMLHttpRequest` transfer % + authoritative backend status badges + `OCR_REQUIRED` messaging), document scope filters, conversation pagination, explicit Groq opt-in consent dialog + retrieval-only search fallback, safe Markdown rendering (`react-markdown` without `rehype-raw`), compact diagnostics, clickable `[E#]` Citation Evidence Drawer, and responsive `390px`/`768px`/`1440px` layouts.
- [x] **Packaging, Verification & Screenshots:** Multi-stage non-root `frontend/Dockerfile`, updated 4-service `docker-compose.yml` (`frontend` + `backend` + `postgres` + `qdrant`, including `appuser` writable HF/FastEmbed cache dirs), extended `.github/workflows/ci.yml`, `docs/DEPLOYMENT.md` free-first hosting evaluation, and live screenshots (`docs/screenshots/*.png`).
  - Frontend `npm run typecheck`, `npm run lint`, `npm test` (`5` files / `9` tests), `npm run build` passed.
  - Playwright mocked UI E2E (`e2e/mocked-workspace.spec.ts`) passed (`1` passed).
  - Playwright real 4-service Docker Compose E2E (`e2e/real-stack.spec.ts` against `frontend` + `backend` + `FastEmbed` + `PostgreSQL 16` + `Qdrant v1.13.4`) passed (`1` passed in `22.1s`).

---

## Remaining Blockers / Next Milestone (P3)

- [ ] Execute opt-in live `GROQ_API_KEY` quality evaluation (`eval/run_generation_eval.py --mode live`) once a free-tier Groq credential is configured (`Not Measured` in P1C–P2).
- [ ] ChatGPT PR #5 review and approval before selecting/executing P3 cloud deployment (`docs/DEPLOYMENT.md`).
- [ ] Optional post-V1 OCR (`pytesseract`) and DOCX/Markdown ingestion.
