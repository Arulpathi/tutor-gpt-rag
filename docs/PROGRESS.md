# Project Progress — TutorGPT (`tutor-gpt-rag`)

**Current Phase:** P3 Deployment Closure & Production Hardening (`feature/p3-live-evaluation-deployment-closure`, Blocked at User `GROQ_API_KEY` & Cloud Account Gate)  
**Merged P0 PR #1 (`main`):** [`9f601d6`](https://github.com/Arulpathi/tutor-gpt-rag/commit/9f601d6f96b191edcdcc7dfc377ac76ee68973ec) ([CI Run `49356403916`](https://github.com/Arulpathi/tutor-gpt-rag/actions/runs/49356403916))  
**Merged P1A PR #2 (`main`):** [`3a12cda`](https://github.com/Arulpathi/tutor-gpt-rag/commit/3a12cdaf13bbaa698b9eba67097d07eb9eb56a9f) ([CI Run `49474497995`](https://github.com/Arulpathi/tutor-gpt-rag/actions/runs/49474497995))  
**Merged P1B PR #3 (`main`):** [`5825d16`](https://github.com/Arulpathi/tutor-gpt-rag/commit/5825d162c66de4238042cffc011dacf6bfeb0760) ([CI Run `49483991323`](https://github.com/Arulpathi/tutor-gpt-rag/actions/runs/49483991323))  
**Merged P1C PR #4 (`main`):** [`2e0a6d9`](https://github.com/Arulpathi/tutor-gpt-rag/commit/2e0a6d9581fc36bc2205b6b21f1cb736422ef0ae) ([CI Run `49491998341`](https://github.com/Arulpathi/tutor-gpt-rag/actions/runs/49491998341))  
**Merged P2 PR #5 (`main`):** [`b987a63`](https://github.com/Arulpathi/tutor-gpt-rag/commit/b987a63320467f367ab2a4be8ef62bdb7c789536) ([PR #5 CI Run `49553271306`](https://github.com/Arulpathi/tutor-gpt-rag/actions/runs/49553271306))  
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

## Completed Milestone: P2 — Professional Frontend & Same-Origin Workspace (Merged to `main`)

- [x] **Typed Next.js 16 Frontend (`frontend/`):** Next.js `16.5.1` App Router, strict TypeScript (`schema.d.ts` generated from `frontend/openapi.json`), Tailwind CSS v4, light/dark color-scheme theme toggle (`useSyncExternalStore` + `<meta name="color-scheme">`), TanStack Query, Lucide icons, and accessible native `<dialog>` confirmation modals.
- [x] **Hardened Same-Origin Proxy & Demo Initialization (`frontend/lib/proxy.ts`, `app/api/**`):** Allowlisted BFF routes (`/api/v1/[...path]`, `/api/health`, `/api/demo`) preserving production `Secure` + `HttpOnly` cookies (never trusting `X-Forwarded-Proto`; stripping `Secure` only when `ALLOW_INSECURE_LOCAL_COOKIES=true` on loopback hosts), streaming bounded request body readers (`4 KB` / `64 KB` / `10 MB + 256 KB` -> `413`), upstream deadlines (`504`), `Cache-Control: no-store`, SHA-256 synthetic demo document matching, CSRF checks on cookie-bearing sessions, process-local per-session concurrency coalescing, and bounded demo session creation rates.
- [x] **Document Intelligence Workspace UI & Client State Safety:** Landing screen + 1-click session-isolated synthetic demo, drag-and-drop & file picker PDF upload (`XMLHttpRequest` transfer % + authoritative backend status badges + `OCR_REQUIRED` messaging), document scope filters, conversation pagination, explicit Groq opt-in consent dialog + retrieval-only fallback search, safe Markdown rendering (`react-markdown` without `rehype-raw`, external image suppression), strict CSP headers, accurate failed session-reset alerts (never discarding failed deletes silently), generation-fenced in-flight request cancellation, immediate deleted-citation drawer invalidation, and responsive `390px`/`768px`/`1440px` layouts with keyboard `Escape` support.
- [x] **Packaging & Verification:** Multi-stage non-root `frontend/Dockerfile`, updated 4-service `docker-compose.yml` (`ALLOW_INSECURE_LOCAL_COOKIES: "true"` for local loopback Compose HTTP testing only), extended `.github/workflows/ci.yml` (`npm audit --omit=dev --audit-level=high`), `docs/DEPLOYMENT.md`, and live screenshots (`docs/screenshots/*.png`).
  - `npm audit` and `npm audit --omit=dev --audit-level=high`: `0` vulnerabilities across `571` resolved packages.
  - Frontend `npm run typecheck`, `npm run lint`, `npm test` (`7` files / `20` unit & component tests including proxy/demo route tests & session-reset/deletion guards), and `npm run build` passed.
  - Playwright mocked UI E2E (`e2e/mocked-workspace.spec.ts`) passed (`1` passed).
  - Expanded Playwright real-stack E2E (`e2e/real-stack.spec.ts`) covering follow-up Q&A, consent decline/accept, manual PDF upload, `413` proxy limit, idempotent re-init, deleted citation invalidation, `390px`/`768px`/`1440px` responsive checks, keyboard `Escape`, and failed/confirmed session reset — verified via GitHub Actions `fullstack-real-e2e` job on live PostgreSQL 16 + Qdrant v1.13.4 + FastAPI + Next.js.

---

## In Progress / Gate-Blocked: P3 — Live Groq Evaluation & Free-First Deployment Closure (`feature/p3-live-evaluation-deployment-closure`)

- [x] **Public Backend Protection, Production Invariants & Deployment Packaging:** Fail-closed `APP_ENV=production` checks (SQLite rejected, PostgreSQL required, remote authenticated Qdrant required, active DB + Qdrant `/collections` API-key readiness required, `PROXY_SHARED_SECRET` required, explicit `ALLOWED_ORIGINS` required), constant-time `X-TutorGPT-Proxy-Secret`, `PUBLIC_DEMO_ONLY_MODE=true` initial public default (`SessionResponse.public_demo_only` reflected in `DocumentLibrary`), tracked sanitized `.env.production.example` + `frontend/.env.production.example`, tracked `frontend/samples/*.pdf` (`prebuild` + `outputFileTracingIncludes`), `Dockerfile` UID `1000` + `775` caches + `PORT=7860`, [`deploy/huggingface/README.md`](../deploy/huggingface/README.md), [`frontend/vercel.json`](../frontend/vercel.json), aligned proxy timeouts (`25s`–`75s`) + `4 MB` streaming response limit, and verified SHA-256 corpus hash parity (`test_production_security.py`).
- [x] **Official Free-Tier Hosting Audit & Runbook (`docs/DEPLOYMENT.md`):** Documented verified limits across `Vercel Hobby` (`4.5 MB` body cap, `300s` Fluid Compute), `HF Docker Spaces` (`2 vCPU`, `16 GB RAM`, `48h` sleep, `MIT`-licensed BGE weights), `Render Free` (`512 MB RAM` ONNX OOM risk), `Neon Free` (`1 GB` / `100 CU-h` / `5-min` suspend), `Qdrant Cloud Free` (`1 GB` / `1-wk` suspend / `4-wk` deletion), and `Groq` (`openai/gpt-oss-20b`: `30 RPM`, `1,000 RPD`, `8,000 TPM`, `200,000 TPD`), with honest **Not Measured** disclosure for combined live concurrent container RSS.
- [ ] **Blocked at User Gate #1 (`GROQ_API_KEY`):** No `GROQ_API_KEY` is configured in environment or CI; live capability probe and `eval/run_generation_eval.py --mode live` remain **Not Measured** until supplied.
- [ ] **Blocked at User Gate #2 (Cloud Account Provisioning Approval):** Live Neon, Qdrant Cloud, HF Docker Space, and Vercel Hobby deployment await explicit user account provisioning and approval (`$0` billing preserved).
- [ ] Optional post-V1 OCR (`pytesseract`) and DOCX/Markdown ingestion.
