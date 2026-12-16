# Deployment Architecture & Free-First Hosting Guide — TutorGPT (`tutor-gpt-rag`)

> **Deployment Status:** **Live Evaluation & Neon PostgreSQL Schema Verified — Cloud App Hosting Awaits Final Provisioning (`$0` Billing Preserved)**  
> Live Groq evaluation (`35 / 40` HTTP calls) and Neon Free PostgreSQL (`tutorgpt-prod`, Alembic `0003_p1c_conversations (head)`) are verified. Production environment templates (`.env.production.example`, `frontend/.env.production.example`), portable container packaging (`Dockerfile`, `frontend/Dockerfile`), and BFF-to-backend shared secret enforcement (`PROXY_SHARED_SECRET`) are ready; remaining rollout steps cover Qdrant Cloud Free, private Hugging Face Docker Space, and Vercel Hobby — **no paid services or billing accounts are enabled**.

---

## 1. Resource Footprint & Measurement Honesty

| Component | Measured / Documented Footprint | Operational & Resource Sensitivity |
| :--- | :--- | :--- |
| **Next.js `16.5.1` (`frontend/`)** | Node 22 standalone server (`~80–150 MB` RAM) | Stateless BFF proxy; holds `BACKEND_INTERNAL_URL` and server-only `BACKEND_PROXY_SECRET`, bundles `data/samples/` for `/api/demo`, preserves `Secure` + `HttpOnly` cookies in production. |
| **FastAPI (`backend/`)** | Python 3.12 + `FastEmbed` ONNX (`BAAI/bge-small-en-v1.5`, MIT License: `~67 MB` quantized ONNX weights / `191.52 MB` HF Hub cache; **`313.0 MB` peak container RSS measured during retrieval benchmark**) | Combined concurrent load RSS (cold ONNX load + `pypdf` subprocess + indexing + live Groq HTTP) is **Not Measured locally** (Docker Desktop engine unavailable in sandbox) — conservatively plan **`>= 1 GB` RAM** with `--workers 1` and `MAX_CONCURRENT_INGESTIONS=1`. |
| **Neon Free (`PostgreSQL 16 + pgvector`)** | Production authoritative metadata + `VECTOR(384)` embeddings | **Active (`0003`; awaiting approved `0004` upgrade)** (`1 GB` storage, `100 CU-h`, `5-min` sleep, `pg_tls` enabled, `$0`, no card) |
| **Qdrant (`v1.13+`)** | Local Docker Compose / CI `VectorStore` (`VECTOR_STORE_PROVIDER=qdrant`) | Preserved identically via shared `VectorStore` protocol (`VECTOR_STORE_PROVIDER=pgvector` avoids Qdrant Cloud's card verification & `4`-week inactivity deletion in prod) |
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
- **Cardless Cloud Architecture (`Vercel -> Private HF Docker Space -> Neon PostgreSQL + pgvector -> Groq`):** On December 16, 2026, Qdrant Cloud's Free Cluster console required adding a payment card (`"Missing Payment Information: Add a payment method to create a free cluster"`). To preserve a strictly cardless zero-billing production rollout while avoiding Qdrant Cloud's `4`-week inactivity deletion window, production uses **`VECTOR_STORE_PROVIDER=pgvector`** on the already-provisioned **Neon Free PostgreSQL** project (`tutorgpt-prod`, `pgvector 0.8.7` available), while local Docker Compose and CI retain full **Qdrant (`v1.13.4`)** compatibility via the shared `VectorStore` protocol (`VECTOR_STORE_PROVIDER=qdrant`). *(Platform billing/free-tier policies remain subject to each vendor's terms and cold-start wake latency.)*
- **Authenticated `/ready` & BFF-to-Backend Secret (`health.py`, `main.py`):** When `VECTOR_STORE_PROVIDER=pgvector`, `/ready` verifies both DB connectivity and active PostgreSQL `vector` extension + `chunk_embeddings` schema (`"pgvector": "ok"`). When `VECTOR_STORE_PROVIDER=qdrant`, `/ready` probes Qdrant `/collections` (with `api-key`). Production refuses to boot with SQLite fallback or disabled DB/active-vector-store readiness checks. `/api/v1/*` rejects direct unproxied callers lacking matching `X-TutorGPT-Proxy-Secret` (`403 FORBIDDEN_DIRECT_ACCESS`).
- **Proxy Timeouts, Vercel `maxDuration`, Redirect Guards & Private HF Auth (`frontend/lib/proxy.ts`, `frontend/app/api/**`):** Route lifetimes match upstream deadlines (`maxDuration = 90` on `/api/v1/[...path]` for `75s` indexing, `maxDuration = 180` on `/api/demo` for cold-start HF Space wake + 4 uploads/indexing, `maxDuration = 45` on `/api/health` for `35s` cold-wake readiness — all within Vercel Hobby Fluid Compute `300s`). All backend `fetch()` calls enforce `redirect: "manual"` so `HF_SPACE_TOKEN` (`Authorization: Bearer <token>`) and `BACKEND_PROXY_SECRET` are never forwarded across unintended HTTP redirects, and FastAPI session lookup prioritizes `HttpOnly` session cookies over proxy-forwarded `Authorization` headers while keeping CSRF validation active.
- **Public Demo-Only Initial Default (`PUBLIC_DEMO_ONLY_MODE=true`):** `.env.production.example` enables `PUBLIC_DEMO_ONLY_MODE=true` by default so initial public deployments restrict uploads to the `4` curated SHA-256 synthetic PDFs (`frontend/samples/*.pdf`, bundled into `/api/demo` via `outputFileTracingIncludes` + `prebuild`). `SessionResponse.public_demo_only` informs `DocumentLibrary` to display a clear notice and disable arbitrary user file uploads cleanly.

---

## 4. Step-by-Step Zero-Cost Production Deployment Runbook

1. **Neon PostgreSQL + `pgvector` (Free) — `tutorgpt-prod`:**
   - Project `fragrant-sunset-32060419` (`production` branch) is provisioned (cardless, `$0/month`) with PostgreSQL `pgvector 0.8.7` confirmed available (`pg_available_extensions`) and schema currently at `0003_p1c_conversations`. After PR `#8` passes CI and review, apply `alembic upgrade head` (`0004_p3_pgvector_embeddings`) from a verified local shell before booting the Space container (`VECTOR_STORE_PROVIDER=pgvector`).
2. **Groq Free API Key:**
   - Generate a project-scoped `GROQ_API_KEY` at `https://console.groq.com` (`35/40` capability probe + dev/held-out eval already completed and verified cleanly).
3. **Deploy FastAPI Container (Private Hugging Face Docker Space, `cpu-basic`):**
   - Use [`deploy/huggingface/README.md`](../deploy/huggingface/README.md) (`sdk: docker`, `app_port: 7860`, `python_version: "3.12"`) inside a private HF Space repo (never publish source without explicit approval). Keep hardware on `cpu-basic` (`2 vCPU / 16 GB RAM / $0/hr`).
   - Copy values from [`.env.production.example`](../.env.production.example) into Space Secrets (`APP_ENV=production`, `PORT=7860`, `VECTOR_STORE_PROVIDER=pgvector`, strong `SESSION_SECRET`, `PROXY_SHARED_SECRET`, `PUBLIC_DEMO_ONLY_MODE=true`, `DATABASE_URL`, `READINESS_CHECK_DB=true`, `READINESS_CHECK_QDRANT=false`, `GROQ_API_KEY`, `MAX_UPLOAD_BYTES=4194304`, `ALLOWED_ORIGINS=["https://<vercel-app>.vercel.app"]`). Zero Qdrant env vars or billing cards required.
   - Verify `https://<space-host>/health` and `https://<space-host>/ready` (sending `Authorization: Bearer <HF_SPACE_TOKEN>`) return `200 OK` (`database: "ok"`, `pgvector: "ok"`), and direct `POST /api/v1/sessions` without `X-TutorGPT-Proxy-Secret` returns `403 FORBIDDEN_DIRECT_ACCESS`.
4. **Deploy Next.js Frontend (Vercel Hobby):**
   - Set Root Directory to `frontend/` (uses [`frontend/vercel.json`](../frontend/vercel.json), `prebuild` syncing `frontend/samples/*.pdf`, `outputFileTracingIncludes` bundling all `4` PDFs into `/api/demo`, and aligned `maxDuration` `45s`–`180s`).
   - Configure Server Environment Variables from [`frontend/.env.production.example`](../frontend/.env.production.example): `BACKEND_INTERNAL_URL`, `BACKEND_PROXY_SECRET`, `HF_SPACE_TOKEN` (Read-scoped token required when HF Space is Private; omitted cleanly if unset), `PROXY_MAX_UPLOAD_BYTES=4456448`, `PROXY_MAX_RESPONSE_BYTES=4194304`, `ALLOW_INSECURE_LOCAL_COOKIES=false`. Keep zero credentials in `NEXT_PUBLIC_*`.
   - Note: Vercel Hobby Git-connected builds or CLI builds work cleanly because `frontend/samples/*.pdf` are tracked directly inside `frontend/`. Run smoke test: load landing -> Launch Synthetic Demo -> test Retrieval-Only Excerpts -> accept Consent Modal -> ask question + inspect `[E#]` Evidence Drawer -> confirm `HttpOnly`, `SameSite=Lax`, `Secure` cookies -> confirm Reset Session.
