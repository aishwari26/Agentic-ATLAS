import logging
import time
from collections.abc import Awaitable, Callable
from uuid import uuid4

import redis
from fastapi import Depends, FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session
from tenacity import retry, stop_after_attempt, wait_fixed

from app.api.auth import router as auth_router
from app.api.chat import router as chat_router
from app.api.deps import get_db
from app.api.documents import router as documents_router
from app.api.traces import router as traces_router
from app.api.security import router as security_router
from app.api.evaluations import router as evaluations_router
from app.api.costs import router as costs_router
from app.api.approvals import router as approvals_router
from app.api.tickets import router as tickets_router
from app.config import Settings, get_settings
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging, request_id_ctx

logger = logging.getLogger(__name__)


@retry(stop=stop_after_attempt(3), wait=wait_fixed(0.2), reraise=True)
def _check_redis(redis_url: str) -> bool:
    client = redis.from_url(
        redis_url,
        socket_connect_timeout=3,
        socket_timeout=3,
    )
    try:
        return bool(client.ping())
    finally:
        client.close()


@retry(stop=stop_after_attempt(3), wait=wait_fixed(0.2), reraise=True)
def _check_db_and_vector(db: Session) -> tuple[bool, bool]:
    db_ok = db.execute(text("SELECT 1")).scalar() == 1
    vector_ok = bool(
        db.execute(
            text("SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector')")
        ).scalar()
    )
    return db_ok, vector_ok


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.APP_ENV)

    app = FastAPI(
        title="Atlas - Multi-Agent Enterprise Knowledge Assistant",
        version="2.0.0",
        docs_url="/docs" if settings.APP_ENV != "production" else None,
        redoc_url="/redoc" if settings.APP_ENV != "production" else None,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Conversation-Id"],
    )

    @app.middleware("http")
    async def request_context_middleware(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        req_id = request.headers.get("X-Request-ID") or str(uuid4())
        token = request_id_ctx.set(req_id)
        start = time.perf_counter()
        try:
            response = await call_next(request)
        finally:
            latency_ms = round((time.perf_counter() - start) * 1000, 2)
            logger.info(
                "HTTP request handled",
                extra={
                    "method": request.method,
                    "path": request.url.path,
                    "latency_ms": latency_ms,
                },
            )
            request_id_ctx.reset(token)
        response.headers["X-Request-ID"] = req_id
        return response

    register_exception_handlers(app)
    app.include_router(auth_router, prefix="/api")
    app.include_router(documents_router, prefix="/api")
    app.include_router(chat_router, prefix="/api")
    app.include_router(traces_router, prefix="/api")
    app.include_router(security_router, prefix="/api")
    app.include_router(evaluations_router, prefix="/api")
    app.include_router(costs_router, prefix="/api")
    app.include_router(approvals_router, prefix="/api")
    app.include_router(tickets_router, prefix="/api")

    @app.get("/api/health", tags=["health"])
    def health(
        db: Session = Depends(get_db),
        cfg: Settings = Depends(get_settings),
    ) -> JSONResponse:
        db_ok = False
        vector_ok = False
        redis_ok = False

        try:
            db_ok, vector_ok = _check_db_and_vector(db)
        except Exception as exc:
            logger.error("Health check DB/vector failed", exc_info=exc)

        try:
            redis_ok = _check_redis(cfg.REDIS_URL)
        except Exception as exc:
            logger.error("Health check Redis failed", exc_info=exc)

        all_ok = db_ok and redis_ok and vector_ok
        body = {
            "status": "ok" if all_ok else "degraded",
            "db": db_ok,
            "redis": redis_ok,
            "vector": vector_ok,
        }
        return JSONResponse(status_code=200 if all_ok else 503, content=body)

    return app


app = create_app()
