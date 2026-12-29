# Atlas — Multi-Agent Enterprise Knowledge Assistant (v2.0)

Phase 1 Foundation complete: repository skeleton, Docker Compose stack (Postgres 16 + pgvector, Redis 7, FastAPI, Next.js 15 shell), typed pydantic-settings config, SQLAlchemy 2.0 models and Alembic migration for all 17 tables (including HNSW + GIN indexes), JWT auth with RBAC, demo user seeding, /api/health, structured JSON logging, uniform error handling, and auth unit/integration tests.

## Quickstart

    cp .env.example .env
    docker compose up --build
