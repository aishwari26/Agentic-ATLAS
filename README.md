# ATLAS — Multi-Agent Enterprise Knowledge Assistant (v2.0)

Full-stack multi-agent enterprise RAG platform built with **Next.js 15**, **FastAPI**, **LangGraph**, **PostgreSQL (`pgvector`)**, and **Redis** semantic caching—featuring chunk-level citations, rule-based prompt injection interception, PII tokenization, policy checks, human-in-the-loop (HITL) IT ticket approvals, tracing, cost tracking, and golden-set evaluations.

## Live Demo

- **Web App (Vercel):** https://agentic-atlas-gamma.vercel.app
- **Instant Walkthrough (zero login / zero cold start):** https://agentic-atlas-gamma.vercel.app/replay
- **Backend Health (Render Free):** https://atlas-proj-backend.onrender.com/api/health

## Architecture (Free Split-Stack)

| Layer | Service | Role |
| --- | --- | --- |
| Frontend | Vercel Hobby (Next.js 15) | `/chat`, `/my-requests`, `/approvals`, `/traces`, `/security`, `/evals`, `/costs`, static `/replay` |
| Backend API | Render Free (FastAPI / Docker) | JWT auth, RBAC, SSE streaming, LangGraph orchestration, security pipeline |
| DB + Vector | Neon Postgres (`pgvector`) | 17 tables, HNSW + GIN indexes, traces, evals, mock tickets/approvals |
| Cache & Limits | Upstash Redis (`rediss://`) | Plain-key semantic cache + daily per-IP uncached rate limit (`INCR` + `EXPIRE`) |
| LLM | Groq Free (`openai/gpt-oss-20b`) | Specialist synthesis + routing on cache misses |

## Local Quickstart

```bash
cp .env.example .env
docker compose up --build
```

## Split-Stack Deployment

1. **Neon + Upstash:** Enable `vector` extension in Neon, run Alembic migrations via the direct URL, give Render the **pooled** URL as `DATABASE_URL`, and set Upstash TLS `REDIS_URL` (no RediSearch/`FT.CREATE` needed).
2. **Render (`backend/Dockerfile`):** Set `APP_ENV=production`, strong `SECRET_KEY`, `CORS_ORIGINS=https://agentic-atlas-gamma.vercel.app`, `ENABLE_RERANKER=false`, `CACHE_ENABLED=true`, `LLM_MAX_RETRIES=0`, `UNCACHED_RATE_LIMIT_PER_DAY=5`, `DEMO_LOGIN_ENABLED=true`, `DEMO_ADMIN_LOGIN_ENABLED=false` (set `true` only to expose public Admin access to `/approvals`), optional `RATE_LIMIT_BYPASS_KEY` (`X-Atlas-Bypass-Key`), and model/embedding keys.
3. **Vercel (`frontend/`):** Add `NEXT_PUBLIC_API_BASE_URL=https://atlas-proj-backend.onrender.com/api` as **Config** (not Secret, no trailing slash) and redeploy without build cache.

## Verified Demo Highlights (Dec 30, 2026)

- **Semantic Cache HIT:** Annual leave query -> `HR-01 · §4.4`, `cached`, `$0.000000`, `0.5s` (`trace: bb293d5f-66c3-42de…`).
- **Fresh RAG Miss:** Remote work query -> 5 grounded chunks (`HR-04 · §1–§5`), `small`, `$0.001028`, `8.3s` (`trace: 15159dc6-53f6-40e4…`).
- **Injection Block:** Override prompt -> `Blocked · Security Policy`, `INJ-DIRECT-IGNORE(rule)`, `high`, `$0.000000`, `0.1s`, logged in `/security`.
- **HITL Ticket:** Approval `0f26acb2-e98f-415f-b6d8-2402cc0b0774` -> approved in `/approvals` -> **`ACME-1002`** (`executed` in `/my-requests`).

## Known Limits

- **Render Free cold starts:** Spins down after 15 min idle (~30–60s wake-up). The login page detects slow wake-ups and links to `/replay`.
- **Groq free-tier quota:** `openai/gpt-oss-20b` is limited to **10 RPM / 8K TPM / 100 RPD** (~1 slot / 14m 24s). Cache warming is at **6/16** prompts; remaining 10 resume once daily slots refill.
- **Public rate limit:** Uncached AI calls cap at **5/day per hashed IP** (UTC midnight reset); cached hits and blocked prompts stay unlimited.
- **Reranker disabled:** `ENABLE_RERANKER=false` avoids loading `sentence-transformers` into Render Free's 512 MB RAM ceiling.
- **Phase 9 reference eval (`phase9v2`):** All 21 injection/PII cases were blocked (`route='blocked'`, min `10ms`), which the reference scorer counted as routing/citation misses; `phase9cmp` (29 HR cases) shows `100.0%` routing and `72.4%` citations.
- **Minor UI quirks:** Evidence Vault displays `—` for Cost/Latency on `cached` / `verified` turns; the IT ticket parser normalized `Category: hardware` to `laptop` and stored the raw prompt prefix as summary.
