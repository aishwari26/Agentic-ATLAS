# ATLAS — Multi-Agent Enterprise Knowledge Assistant (v2.0)

[![Live Demo](https://img.shields.io/badge/Live_Demo-Vercel-000000?style=flat-square&logo=vercel)](https://agentic-atlas-gamma.vercel.app)
[![Instant Replay](https://img.shields.io/badge/Walkthrough-Zero_Cold_Start-2563EB?style=flat-square)](https://agentic-atlas-gamma.vercel.app/replay)
[![API Health](https://img.shields.io/badge/Backend-Render_Free-46E3B7?style=flat-square&logo=render&logoColor=000)](https://atlas-proj-backend.onrender.com/api/health)
[![Stack](https://img.shields.io/badge/Stack-Next.js_15_|_FastAPI_|_LangGraph_|_pgvector-1E293B?style=flat-square)](#architecture-free-split-stack)
[![License](https://img.shields.io/badge/License-MIT-F59E0B?style=flat-square)](#license)

Enterprise employees waste hours digging through fragmented HR, IT, Finance, and Security policies—while naive LLM wrappers risk hallucinated policy advice, PII leakage, prompt injection, runaway API bills, and unapproved IT actions.

**ATLAS** solves this with a full-stack, multi-agent enterprise RAG platform: every answer is grounded in chunk-level citations, verified before release, protected by dual-stage injection and PII scanning, served at `$0.00` from a scope- and version-aware semantic cache on repeats, and gated behind human-in-the-loop (HITL) approvals before executing any IT ticket mutation.

---

## Live Demo

| Surface | URL | Notes |
| --- | --- | --- |
| **Web App (Vercel)** | https://agentic-atlas-gamma.vercel.app | Use **Try Demo · Employee** on login (`DEMO_ADMIN_LOGIN_ENABLED=false` publicly so visitors cannot self-approve tickets) |
| **Instant Walkthrough (`/replay`)** | https://agentic-atlas-gamma.vercel.app/replay | 5-tab interactive replay — **zero login, zero cold start** |
| **Backend Health (Render Free)** | https://atlas-proj-backend.onrender.com/api/health | Spins down after 15 min idle (~30–60s wake-up) |

<!-- Replace with actual screenshots/GIF saved under docs/assets/
## Preview

| Chat (Cached Hit + Citations) | Security Log (`/security`) |
| --- | --- |
| ![Chat Demo](docs/assets/chat-cached.png) | ![Security Block](docs/assets/security-block.png) |

| HITL Approvals (`/approvals`) | Trace Waterfall (`/traces`) |
| --- | --- |
| ![HITL Approval](docs/assets/approvals.png) | ![16-Step Trace](docs/assets/trace-waterfall.png) |
-->

---

## Architecture (Free Split-Stack)

| Layer | Service | Role |
| --- | --- | --- |
| **Frontend** | Vercel Hobby (Next.js 15) | `/chat`, `/my-requests`, `/approvals`, `/traces`, `/security`, `/evals`, `/costs`, static `/replay` |
| **Backend API** | Render Free (FastAPI / Docker) | JWT auth, RBAC, SSE streaming, LangGraph orchestration, security & policy pipeline |
| **DB + Vector** | Neon Postgres (`pgvector`) | 17 tables, HNSW + GIN indexes, traces, evals, cache fallback, mock tickets/approvals |
| **Cache & Limits** | Upstash Redis (`rediss://`) | Plain-key semantic cache + daily per-IP uncached rate limit (`INCR` + `EXPIRE`) |
| **LLM** | Groq Free (`openai/gpt-oss-20b`) | Supervisor routing, specialist synthesis, and grounding verification on cache misses |

### Request Execution Pipeline (Verified 16-Step LangGraph Flow)

```mermaid
flowchart TD
  A["User Query (SSE)"] --> B["Input Injection Check (injection_guard)"]
  B -- "Blocked" --> X["Log to /security & Return Block ($0, ~0.1s)"]
  B -- "Clean" --> C["Input PII Scan (tokenize)"]
  C --> D{"Semantic Cache (Upstash + Neon pgvector)"}
  D -- "Hit (scope + doc version match)" --> H["Return Cached Answer ($0, ~0.5-1.0s)"]
  D -- "Miss" --> E["Supervisor Router (dept + complexity)"]
  E --> F["pgvector HNSW Retrieve (RBAC-filtered)"]
  F --> G["Chunk Injection Check + Chunk PII Scan"]
  G --> I["Policy Engine (policy_engine_pre / POL-01)"]
  I --> J["Specialist LLM Generate (Groq)"]
  J --> K{"Verifier (grounding + citations)"}
  K -- "Fail (retry with feedback)" --> J
  K -- "Pass" --> L["Policy Engine (policy_engine_post)"]
  L --> M["PII Detokenize + Residual Check (POL-04)"]
  M --> N{"Safe to Cache?"}
  N -- "Yes" --> O["Write-Through Cache (Redis + Neon pgvector)"]
  N -- "No (PII / abstention / version cmp)" --> P["Skip Cache"]
  O --> Q["Stream Final Answer + Citations + Trace"]
  P --> Q
```

---

## Key Engineering Features

* **Supervisor Multi-Agent Orchestration (LangGraph + SSE):** Routes questions by department (HR, IT, Finance, Security) and complexity to specialist agents while streaming tokens and execution events in real time.
* **Two-Layer Semantic Cache (Plain-Key Upstash Redis + Neon `pgvector`):** Operates without RediSearch/`FT.CREATE` (free-tier compatible), scoped by **user access level** (`build_access_scope`) and **source document versions** (`extract_document_versions`) so roles never leak across permission boundaries and updated policies invalidate stale hits.
* **Version-Comparison Cache Bypass:** Detects policy version-comparison queries (`is_version_comparison_query` / `compare_versions`) and forces live retrieval instead of returning a cached single-version response.
* **Dual-Stage Prompt Injection Interception (`injection_guard`):** Scans *both* incoming user prompts (e.g., `INJ-DIRECT-IGNORE(rule)`) and *retrieved document chunks* (indirect injection defense), logging blocked events to `/security`.
* **Reversible PII Tokenization & Cache Safety (`pii_guard` / `POL-04`):** Tokenizes detected entities (e.g., `EMAIL`) in queries and retrieved chunks prior to LLM calls, detokenizes after verification, validates zero residual tokens (`POL-04`), and silently skips caching whenever `deps.pii_token_map` is populated or `pii_tokens_count > 0`.
* **Pre- & Post-Generation Policy Engine (`policy_engine_pre` / `policy_engine_post`):** Enforces RBAC document access rules (e.g., `POL-01`) both before drafting and after verification.
* **Self-Correcting Groundedness & Citation Verifier (`verifier`):** Checks every draft against retrieved source chunks for unsupported claims and invalid citations, looping back to `generate` with targeted correction feedback when a check fails.
* **Human-in-the-Loop (HITL) IT Ticket Execution:** Turns natural-language requests into pending approval items (`/approvals`); ticket execution (e.g., `ACME-1002`) only occurs after Admin approval and is tracked in `/my-requests`.
* **Auth, RBAC & Hashed Per-IP Demo Limiter:** JWT authentication, safe public demo flags (`DEMO_ADMIN_LOGIN_ENABLED=false`), and a Redis `INCR + EXPIRE` daily cap (`atlas:rl:uncached:{date}:{ip_hash}`, default `5/day` uncached per hashed IP, `0` disables, optional `X-Atlas-Bypass-Key` header). Cached hits and blocked prompts remain unlimited.
* **Full Observability Suite (`/traces`, `/costs`, `/security`, `/evals`):** 16-step per-request trace inspection (latency, retries, status, errors, redacted queries), cache-savings analytics (`calculate_cache_savings_usd`, `cache_hit_rate_pct`), security incident audit log, and golden-set evaluation tracking.
* **Zero-Cold-Start Static `/replay` Mode:** Pre-recorded 5-tab interactive walkthrough hosted on Vercel Hobby so reviewers can inspect end-to-end flows instantaneously while Render Free wakes up.

---

## Evaluations & Verified Live Proofs

### Reference Evaluations

| Eval Run | Suite | Result | Notes |
| --- | --- | --- | --- |
| **`phase9cmp`** | 29 HR policy cases | **100.0%** routing · **72.4%** citations | Core groundedness & routing baseline |
| **`phase9v2`** | 21 injection / PII cases | **21/21 blocked** (`route='blocked'`, min `10ms`) | Reference scorer counted `route='blocked'` as routing/citation misses |

### Live Production Verification (Dec 30–31, 2026)

| Scenario | Result | Latency | Cost (USD) | Trace / Reference |
| --- | --- | --- | --- | --- |
| **Semantic Cache HIT** (Annual leave) | `HR-01 · §4.4`, cached | `0.5s` | `$0.000000` | `bb293d5f-66c3-42de…` |
| **Semantic Cache HIT** (VPN troubleshooting) | Repeat hit (`cache=True`, down from `10.5s` server / `19.8s` total) | `564ms` server (`685ms` total) | `$0.000000` | Batch 1 live verify |
| **Semantic Cache HIT** (Data access & privacy) | `cache=True` | `994ms` server | `$0.000000` | Post-warm verify |
| **Semantic Cache HIT** (Budget / procurement) | `cache=True` | `695ms` server | `$0.000000` | Post-warm verify |
| **Semantic Cache HIT** (Software / laptop) | `cache=True` | `683ms` server | `$0.000000` | Post-warm verify |
| **Fresh RAG Miss** (Remote work) | 5 chunks (`HR-04 · §1–§5`), `small` | `8.3s` | `$0.001028` | `15159dc6-53f6-40e4…` |
| **Fresh RAG Miss** (Expense reimbursement) | `small`, `500 chars` | `8.5s` server | `$0.000690` | Step 8 warm-up |
| **Fresh RAG Miss** (Responsible AI) | `small`, `972 chars` | `5.8s` server | `$0.001436` | Step 8 warm-up |
| **Prompt Injection Block** | `INJ-DIRECT-IGNORE(rule)`, high, logged in `/security` | `0.1s` | `$0.000000` | Live security test |
| **HITL IT Ticket Flow** | Approval → executed in `/my-requests` | — | — | `0f26acb2-e98f-415f-b6d8-2402cc0b0774` → `ACME-1002` |
| **Per-IP Rate Limiter** | Blocked uncached call at `5/5`; cached VPN repeat still returned `cache=True` | `564ms` (cached) | `$0.000000` | Live hardening proof |

> **Cache Warming Status:** `14/16` demo prompts generated (`password & account security policy` trace `7f3f3b95` intentionally skipped caching because a retrieved chunk contained an `EMAIL` entity that populated `deps.pii_token_map`; `How do I request GPU and compute resources?` queued for manual `/chat` entry after clearing Groq's 8K TPM rolling window; `per diem limits` returned `107 chars` / `$0.003733` and is noted for spot-check in `/traces`).

---

## Key Design Decisions

| Decision | Trade-off Chosen | Why |
| --- | --- | --- |
| **Plain Redis keys + Neon `pgvector`** | Over RediSearch (`FT.CREATE`) | Runs cleanly on Upstash Free with zero module dependencies |
| **`ENABLE_RERANKER=false` in prod** | Slight retrieval ranking trade-off | Keeps memory safely under Render Free's 512 MB RAM ceiling by skipping `sentence-transformers` |
| **Conservative `pii_token_map` cache skip** | Lower cache hit rate on docs with contact emails | Prevents accidentally storing tokenized/sensitive chunk data in shared cache |
| **Per-IP `5/day` uncached cap + static `/replay`** | Hard cap for heavy live testers | Protects shared Groq free-tier quota from single-user drain while keeping cached demos and `/replay` always instant |
| **Split retry behavior (`llm.py`)** | `@retry` handles `_TransientLLMError` only | Lets short TPM blips recover without endlessly retrying `_QuotaExhaustedError` daily limits |

---

## Project Structure

```text
.
├── backend/
│   ├── Dockerfile
│   └── app/
│       ├── config.py                # Settings (CACHE_ENABLED, limits, model config)
│       ├── api/
│       │   └── chat.py              # SSE query & conversation endpoints
│       ├── agents/
│       │   ├── nodes.py             # cache_lookup, cache_store_node, security, verify
│       │   └── state.py             # AtlasState schema
│       ├── core/
│       │   └── rate_limit.py        # Per-IP daily limiter + X-Atlas-Bypass-Key
│       ├── db/
│       │   └── models.py            # SQLAlchemy models (17 tables)
│       ├── schemas/
│       │   ├── chat.py
│       │   ├── costs.py
│       │   └── traces.py
│       └── services/
│           ├── cache.py             # Write-through Postgres + Redis semantic cache
│           ├── chat_service.py
│           ├── costs.py             # Cache-savings & cost aggregation
│           ├── embeddings.py
│           ├── llm.py               # Groq client + transient-only retry
│           ├── pii.py               # Reversible tokenize/detokenize + POL-04 check
│           ├── retrieval.py         # RBAC scoping + version comparison check
│           └── tracing.py
├── frontend/                        # Next.js 15 app (/chat, /approvals, /traces, /replay, ...)
└── docker-compose.yml
```

*(Note: Core verified modules shown above; ancillary seed scripts, Alembic migrations, and test files live alongside them in the repository.)*

---

## Key API Endpoints

| Method | Endpoint | Description |
| --- | --- | --- |
| `GET` | `/api/health` | Service health check (Render readiness & wake-up probe) |
| `POST` | `/api/auth/login` | JWT login (supports seeded Employee and optional Admin demo accounts) |
| `POST` | `/api/chat/query` | SSE streaming multi-agent RAG query endpoint |
| `GET` | `/api/traces` | Paginated trace listing with latency, tokens, cost, retries, and cache flags |
| `GET` | `/api/traces/{trace_id}` | Full step-by-step trace waterfall (`injection_check`, `pii_scan`, `cache_lookup`, `route`, `retrieve`, `generate`, `verify`, `respond`) |

---

## Environment Variables

| Variable | Service | Default / Example | Purpose |
| --- | --- | --- | --- |
| `APP_ENV` | Render | `production` | Runtime mode |
| `DATABASE_URL` | Render | Neon **pooled** Postgres URL | Runtime DB + `pgvector` access (use direct URL for Alembic migrations) |
| `REDIS_URL` | Render | Upstash `rediss://...` | Plain-key semantic cache + rate limiter |
| `SECRET_KEY` | Render | Strong random string | JWT signing secret |
| `CORS_ORIGINS` | Render | `https://agentic-atlas-gamma.vercel.app` | Locked allowed frontend origin |
| `CACHE_ENABLED` | Render | `true` | Enable/disable two-layer semantic cache |
| `ENABLE_RERANKER` | Render | `false` | Disabled on Render Free (512 MB RAM ceiling) |
| `LLM_MAX_RETRIES` | Render |  `2`  | `0` = fail-fast on Groq errors; `2` = retry transient errors |
| `UNCACHED_RATE_LIMIT_PER_DAY` | Render | `5` | Per-hashed-IP daily cap on uncached AI calls (`0` disables limit) |
| `RATE_LIMIT_BYPASS_KEY` | Render | Optional secret string | Sent via `X-Atlas-Bypass-Key` header to bypass daily cap for maintenance/warming |
| `DEMO_LOGIN_ENABLED` | Render | `true` | Shows **Try Demo · Employee** button |
| `DEMO_ADMIN_LOGIN_ENABLED` | Render | `false` | Keep `false` on public demos to block public `/approvals` mutations |
| `NEXT_PUBLIC_API_BASE_URL` | Vercel | `https://atlas-proj-backend.onrender.com/api` | Set as **Config** (not Secret), no trailing slash |

---

## Local Quickstart

```bash
git clone https://github.com/aishwari26/Agentic-ATLAS.git
cd Agentic-ATLAS
cp .env.example .env
docker compose up --build

```

*(Note: Seeded policy documents, users, tickets, and approvals use synthetic ACME demo data.)*

### Split-Stack Deployment

1. **Neon + Upstash:** Enable `CREATE EXTENSION IF NOT EXISTS vector;` in Neon, run Alembic migrations via the **direct** URL, pass the **pooled** URL to Render as `DATABASE_URL`, and configure Upstash TLS `REDIS_URL`.
2. **Render (`backend/Dockerfile`):** Configure the environment variables from the table above along with your Groq LLM and embedding keys.
3. **Vercel (`frontend/`):** Set `NEXT_PUBLIC_API_BASE_URL=https://atlas-proj-backend.onrender.com/api` as **Config** (no trailing slash) and redeploy without build cache.

---

## Known Limits

* **Render Free cold starts:** Spins down after 15 minutes idle (`~30–60s` wake-up). The login page detects slow wake-ups and links directly to `/replay`.
* **Groq Free-tier quota:** `openai/gpt-oss-20b` is capped at **`10 RPM / 100 RPD / 8K TPM / 200K TPD`** per organization (per Groq docs updated Dec 14, 2026). Multi-step turns that retry `verify` can briefly spike past 8K TPM (`retry_after=1–12s`).
* **Unicode hyphen mismatch in citation checks:** Model outputs occasionally emit a non-breaking hyphen (`‑`, `U+2011`) instead of ASCII `-` (`U+002D`)—seen live on `[IT‑11 ...]` and `[FIN‑05 ...]`—causing exact-string citation checks to fail on attempt 1 and force an unnecessary `generate` + `verify` retry.
* **Policy contact emails trigger chunk PII cache-skip:** The password/account security policy doc contains an email address, populating `deps.pii_token_map` during chunk scanning and intentionally skipping cache writes (`nodes.py:1209`).
* **Shared NAT / Wi-Fi IP limiting:** The `5/day` uncached limit hashes the public IP, so multiple devices on the same Wi-Fi share one daily pool until `00:00 UTC` (`5:30 AM IST`). Cached hits and blocked prompts remain unlimited.
* **Minor UI quirks:** Evidence Vault renders `—` for Cost/Latency on cached/verified turns; the IT ticket parser normalized `Category: hardware` to `laptop` and stored the raw prompt prefix as summary.
* **Reranker disabled:** `ENABLE_RERANKER=false` avoids loading `sentence-transformers` inside Render Free's 512 MB RAM ceiling.

---

## Roadmap

* [ ] Normalize Unicode hyphens/dashes (`U+2011` → ASCII `-`) during citation validation to eliminate redundant `verify` retries and halve TPM spikes.
* [ ] Honor Groq's `retry_after` header inside `backend/app/services/llm.py` on short TPM `429` responses (instead of retrying before the rolling minute clears).
* [ ] Allowlist public corporate support/helpdesk emails in chunk PII cache checks so generic IT policy answers remain cacheable without weakening personal PII protection.
* [ ] Route `verifier` calls to a separate model TPM bucket (or lighter check model) to prevent intra-turn 8K TPM collisions.
* [ ] Add automated CI test workflow badge and `docs/assets/` screenshots/GIF walkthrough.

---

## License

MIT License — see [`LICENSE`](LICENSE) for details.

## Author

**Aishwari Bambale** · [@aishwari26](https://github.com/aishwari26)
