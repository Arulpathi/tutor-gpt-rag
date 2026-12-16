---
title: TutorGPT API Backend
emoji: 📚
colorFrom: indigo
colorTo: slate
sdk: docker
app_port: 7860
python_version: "3.12"
pinned: false
---

# TutorGPT FastAPI Backend Space Metadata Template

> **Account Eligibility Note:** Under current Hugging Face Spaces policy, creating new compute-backed Docker Spaces or Private Spaces requires an active paid Hugging Face PRO (`$9/month`) or Team/Enterprise plan. For zero-cost cardless hosting, prefer [render.yaml](../../render.yaml) on Render Free (`512 MB RAM`, `0.1 CPU`, private GitHub Docker repo).

If deploying to an eligible Hugging Face Docker Space, copy the YAML frontmatter above into the top of `README.md` ONLY inside a dedicated Space repository (do NOT push private secrets here; configure `SESSION_SECRET`, `PROXY_SHARED_SECRET`, `DATABASE_URL`, and `GROQ_API_KEY` exclusively under Space **Settings > Variables and secrets**).

Required Space Variables:
- `APP_ENV=production`
- `PORT=7860`
- `VECTOR_STORE_PROVIDER=pgvector`
- `READINESS_CHECK_DB=true`
- `READINESS_CHECK_QDRANT=false`
- `SESSION_COOKIE_SECURE=true`
- `REQUIRE_PROXY_SHARED_SECRET=true`
- `PUBLIC_DEMO_ONLY_MODE=true`
- `MAX_UPLOAD_BYTES=4194304`
- `ALLOWED_ORIGINS=["https://your-tutorgpt-app.vercel.app"]`
