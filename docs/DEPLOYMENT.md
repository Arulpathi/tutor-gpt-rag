# Deployment Architecture & Free-First Hosting Guide — TutorGPT (`tutor-gpt-rag`)

> **Deployment Status:** **Live Evaluation & Neon PostgreSQL Schema Verified — Cloud App Hosting Awaits Final Provisioning (`$0` Billing Preserved)**  
> Live Groq evaluation (`35 / 40` HTTP calls) and Neon Free PostgreSQL (`tutorgpt-prod`, Alembic `0003_p1c_conversations (head)`) are verified. Production environment templates (`.env.production.example`, `frontend/.env.production.example`), portable container packaging (`Dockerfile`, `frontend/Dockerfile`), and BFF-to-backend shared secret enforcement (`PROXY_SHARED_SECRET`) are ready; remaining rollout steps cover Qdrant Cloud Free, private Hugging Face Docker Space, and Vercel Hobby — **no paid services or billing accounts are enabled**.

---

## 1. Resource Footprint & Measurement Honesty

| Component | Measured / Documented Footprint | Operational & Resource Sensitivity |
| :--- | :--- | :--- |
| **Next.js `16.5.1` (`frontend/`)** | Node 22 standalone server (`~80–150 MB` RAM) | Stateless BFF proxy; holds `BACKEND_INTERNAL_URL` and server-only `BACKEND_PROXY_SECRET`, bundles `data/samples/` for `/api/demo`, preserves `Secure` + `HttpOnly` cookies in production. |
| **FastAPI (`backend/`)** | Python 3.12 + `FastEmbed` ONNX (`BAAI/bge-small-en-v1.5`, MIT License: `~67 MB` quantized ONNX weights / `191.52 MB` HF Hub cache; **`313.0 MB` peak container RSS measured during retrieval benchmark**) | Combined concurrent load RSS (cold ONNX load + `pypdf` subprocess + indexing + live Groq HTTP) is **Not Measured locally** (Docker Desktop engine unavailable in sandbox) — conservatively plan **`>= 1 GB` RAM** with `--workers 1` and `MAX_CONCURRENT_INGESTIONS=1`. |
| **PostgreSQL 16 (Neon)** | Authoritative relational store (`sessions`, `documents`, `document_chunks`, `conversations`, `vector_cleanup_outbox`) | Requires TLS (`?sslmode=require`); normalizes `postgres://` and `postgresql://` URLs to `postgresql+psycopg://`; SQLite is disallowed when `APP_ENV=production`. |
| **Qdrant (`v1.13+`)** | `384d` cosine vectors + minimal ownership metadata (`0` raw document text) | Auto-suspends after `1 week` and deletes after `4 weeks` on free cloud tier; use persistent API-key authenticated cluster. |
| **Groq API (`openai/gpt-oss-20b`)** | External HTTPS OpenAI-compatible JSON Schema endpoint | **Verified free-tier limits:** `30 RPM`, `1,000 RPD`, **`8,000 TPM`**, `200,000 TPD` (organization-wide per model). Protected by explicit consent + `LLM_SERVER_OUTBOUND_LIMIT` + `retrieval_only_fallback`. |

---

## 2. Verified Free-Tier Platform Comparison (Checked Current Docs)

1. **Vercel Hobby Plan (`frontend/` — Recommended Frontend Host)**
   - **Limits:** `$0/month` (strictly non-commercial personal/portfolio use); **hard `4.5 MB` incoming request/response body cap** (`FUNCTION_PAYLOAD_TOO_LARGE` above `4.5 MB`); Fluid Compute duration up to `300s` (`maxDuration` configurable).
   - **Critical Integration Impact:** Because Next.js `/api/v1/documents` proxies multipart PDFs through Vercel Functions, **the local `10 MB` upload cap MUST be reduced to `4 MB` (`MAX_UPLOAD_BYTES=4194304`, `PROXY_MAX_UPLOAD_BYTES=4456448`) when hosting `frontend/` on Vercel Hobby**, OR deploy `/api/demo` public mode via `PUBLIC_DEMO_ONLY_MODE=true`. `DocumentLibrary` reads `session.max_upload_bytes` dynamically so the UI matches backend policy.

2. **Hugging Face Docker Spaces (`cpu-basic`, `$0/hr` — Recommended Backend Candidate)**
   - **Limits:** `2 vCPU`, **`16 GB RAM`**, `50 GB` non-persistent disk, supports custom Docker (`PORT=7860` supported via configurable `PORT` in `Dockerfile`), **auto-sleeps after `48 hours` of inactivity**, public or private visibility toggles (subject to account eligibility checks for compute-backed Docker Spaces).
   - **Why Preferred over Render Free:** `16 GB RAM` cleanly accommodates FastEmbed ONNX (`313 MB+`), `pypdf` isolated child processes, and in-memory BM25 caches without `512 MB` OOM kills.
   - **Model Weight Licensing Check:** `BAAI/bge-small-en-v1.5` and `Qdrant/bge-small-en-v1.5-onnx-Q` are **MIT-licensed**, allowing permissive container caching.

3. **Render Free Web Service (Fallback Container Host — Constrained)**
   - **Limits:** `512 MB RAM`, `0.1 vCPU`, `750` free instance hours/month, ephemeral disk, **spins down after `15 minutes` of inactivity** (`~60s` cold start).
   - **Risk Assessment:** Because baseline `FastEmbed` retrieval alone measured `313.0 MB` peak container RSS, **`512 MB RAM` provides minimal headroom for `pypdf` child parsing + Uvicorn** and risks OOM termination under simultaneous uploads unless `PUBLIC_DEMO_ONLY_MODE=true`, `--workers 1`, and `EMBEDDING_BATCH_SIZE=8` are strictly enforced and measured under load.

4. **Neon Free PostgreSQL**
   - **Limits:** `$0/month`, `1 GB` storage per project, `100 CU-hours/month` (autoscales up to `2 CU`), `5 GB` public egress/month, autoscales to zero after `5 minutes` inactivity (`DB_CONNECT_TIMEOUT_SECONDS=5` handles wake latency cleanly).

5. **Qdrant Cloud Free Cluster**
   - **Limits:** `$0/month`, `1 GB RAM`, `0.5 vCPU`, `4 GB` disk, single node; **automatically suspended after `1 week` of inactivity and permanently deleted after `4 weeks`** if inactive. Never treat Qdrant Cloud Free as an unbacked durable database; PostgreSQL remains source of truth and re-indexing is required if an inactive cluster is purged.

6. **Groq Free-Tier API (`openai/gpt-oss-20b`)**
   - **Limits:** `30 RPM`, `1,000 RPD`, **`8,000 TPM`**, `200,000 TPD` (org-wide per model).
   - **Budgeting Implication:** Default prompt ceiling (`3,000` evidence tokens + `6` history turns + system/schema + `1,200` output tokens headroom for `openai/gpt-oss-20b` reasoning + JSON) uses ~`2,500–4,200` tokens per chat turn, giving an effective ceiling of `~2` full turns/minute on `openai/gpt-oss-20b` under free-tier `8,000 TPM`. Lower `CHAT_EVIDENCE_MAX_TOKENS` (e.g., `2000`) if multi-user concurrent demos trigger `429`.

---

## 3. Public Backend Protection & Production Invariants

- **Strict `APP_ENV=production` Guardrails (`backend/app/core/config.py`):** Production refuses to boot unless `SESSION_SECRET` (`>= 32` chars), `PROXY_SHARED_SECRET` (`>= 24` chars), `SESSION_COOKIE_SECURE=true`, explicit `ALLOWED_ORIGINS` (no `*` or empty list), PostgreSQL `DATABASE_URL` (SQLite disallowed), remote authenticated `QDRANT_MODE=remote` + `QDRANT_API_KEY`, and active `READINESS_CHECK_DB=true` + `READINESS_CHECK_QDRANT=true` are all set.
- **Authenticated `/ready` & BFF-to-Backend Secret (`health.py`, `main.py`):** When `QDRANT_API_KEY` is configured, `/ready` probes `GET /collections` with the `api-key` header (verifying both connectivity and key authentication) and returns `503` in `production` if any check is `"skipped"` or `"unavailable"`. `/api/v1/*` rejects direct unproxied callers lacking matching `X-TutorGPT-Proxy-Secret` (`403 FORBIDDEN_DIRECT_ACCESS`).
- **Proxy Timeouts, Vercel `maxDuration` & Private HF Auth (`frontend/lib/proxy.ts`, `frontend/app/api/**`):** Route lifetimes match upstream deadlines (`maxDuration = 90` on `/api/v1/[...path]` for `75s` indexing, `maxDuration = 180` on `/api/demo` for cold-start + 4 uploads/indexing, `maxDuration = 45` on `/api/health` for `35s` cold-wake readiness — all within Vercel Hobby Fluid Compute `300s`), streaming request (`4 KB`/`64 KB`/`4.25 MB`) + response (`4 MB`) caps, and optional server-only `HF_SPACE_TOKEN` (`Authorization: Bearer <token>`) alongside `BACKEND_PROXY_SECRET` (`x-tutorgpt-proxy-secret`) when calling a Private Hugging Face Docker Space.
- **Public Demo-Only Initial Default (`PUBLIC_DEMO_ONLY_MODE=true`):** `.env.production.example` enables `PUBLIC_DEMO_ONLY_MODE=true` by default so initial public deployments restrict uploads to the `4` curated SHA-256 synthetic PDFs (`frontend/samples/*.pdf`, bundled into `/api/demo` via `outputFileTracingIncludes` + `prebuild`). `SessionResponse.public_demo_only` informs `DocumentLibrary` to display a clear notice and disable arbitrary user file uploads cleanly.

---

## 4. Step-by-Step Zero-Cost Production Deployment Runbook

1. **Neon PostgreSQL (Free) — Completed for `tutorgpt-prod`:**
   - Project `fragrant-sunset-32060419` (`production` branch) provisioned via Neon CLI; `alembic upgrade head` applied cleanly and `alembic current` verified at **`0003_p1c_conversations (head)`** (`pg_tls` enabled). (Never run schema migrations from public browser traffic.)
2. **Provision Qdrant Cloud Free Cluster:**
   - Create `1 GB` cluster -> note HTTPS `:6333` cluster URL and generate a cluster API key.
   - Note: First indexing or collection check initializes `tutorgpt_chunks` (`384d`, Cosine) safely without overwriting mismatched schemas.
3. **Configure Groq Free API Key:**
   - Generate a project-scoped `GROQ_API_KEY` at `https://console.groq.com`.
   - Run single-request verification before deployment:
     ```powershell
     $env:GROQ_API_KEY = "gsk_..."
     python -m scripts.verify_groq_capability --execute
     ```
4. **Deploy FastAPI Container (Hugging Face Docker Space or Approved `>=1 GB` Host):**
   - Use [`deploy/huggingface/README.md`](../deploy/huggingface/README.md) (`sdk: docker`, `app_port: 7860`, `python_version: "3.12"`) as your Space `README.md` YAML metadata inside a private HF Space repo (never publish source without explicit approval). `Dockerfile` uses non-root UID `1000`, `775`-writable `/app/.cache/{hf,fastembed}`, configurable `PORT`, and `--workers 1`.
   - Copy values from [`.env.production.example`](../.env.production.example) into Space Secrets (`APP_ENV=production`, `PORT=7860`, strong `SESSION_SECRET`, `PROXY_SHARED_SECRET`, `PUBLIC_DEMO_ONLY_MODE=true`, `DATABASE_URL`, `QDRANT_URL`, `QDRANT_API_KEY`, `GROQ_API_KEY`, `MAX_UPLOAD_BYTES=4194304`, `ALLOWED_ORIGINS=["https://<vercel-app>.vercel.app"]`).
   - Keep Space hardware on `cpu-basic` (`2 vCPU / 16 GB RAM / $0/hr`).
   - Verify `https://<backend-host>/health` and `https://<backend-host>/ready` return `200 OK` (`database: "ok"`, `qdrant: "ok"`), and direct `POST /api/v1/sessions` without `X-TutorGPT-Proxy-Secret` returns `403 FORBIDDEN_DIRECT_ACCESS`.
5. **Deploy Next.js Frontend (Vercel Hobby):**
   - Set Root Directory to `frontend/` (uses [`frontend/vercel.json`](../frontend/vercel.json), `prebuild` syncing `frontend/samples/*.pdf`, and `outputFileTracingIncludes` bundling all `4` PDFs into `/api/demo`).
   - Configure Server Environment Variables from [`frontend/.env.production.example`](../frontend/.env.production.example): `BACKEND_INTERNAL_URL`, `BACKEND_PROXY_SECRET`, `HF_SPACE_TOKEN` (Read-scoped token required when HF Space is Private; omitted cleanly if unset), `PROXY_MAX_UPLOAD_BYTES=4456448`, `PROXY_MAX_RESPONSE_BYTES=4194304`, `ALLOW_INSECURE_LOCAL_COOKIES=false`. Keep zero credentials in `NEXT_PUBLIC_*`.
   - Note: Vercel Hobby Git-connected builds or CLI builds work cleanly because `frontend/samples/*.pdf` are tracked directly inside `frontend/`. Run smoke test: load landing -> Launch Synthetic Demo -> test Retrieval-Only Excerpts -> accept Consent Modal -> ask question + inspect `[E#]` Evidence Drawer -> confirm `HttpOnly`, `SameSite=Lax`, `Secure` cookies -> confirm Reset Session.
