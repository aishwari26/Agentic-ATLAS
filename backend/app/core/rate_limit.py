from __future__ import annotations

import hashlib
import hmac
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import redis
from fastapi import Request

from app.config import Settings
from app.core.errors import AppError

logger = logging.getLogger(__name__)


@dataclass
class TurnQuotaTracker:
    settings: Settings
    client_ip: str
    bypass: bool = False
    counted: bool = False


_turn_quota_ctx: ContextVar[TurnQuotaTracker | None] = ContextVar(
    "atlas_turn_quota", default=None
)


def extract_client_ip(request: Request) -> str:
    cf_ip = request.headers.get("cf-connecting-ip", "").strip()
    if cf_ip:
        return cf_ip
    xff = request.headers.get("x-forwarded-for", "").strip()
    if xff and xff.split(",")[0].strip():
        return xff.split(",")[0].strip()
    real_ip = request.headers.get("x-real-ip", "").strip()
    if real_ip:
        return real_ip
    return request.client.host if (request.client and request.client.host) else "unknown"


def is_bypass_valid(request: Request, settings: Settings) -> bool:
    configured = (settings.RATE_LIMIT_BYPASS_KEY or "").strip()
    provided = request.headers.get("x-atlas-bypass-key", "").strip()
    if not configured or not provided:
        return False
    return hmac.compare_digest(configured, provided)


def _daily_key(ip: str, secret_key: str) -> str:
    utc_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    ip_hash = hmac.new(
        secret_key.encode("utf-8"), ip.encode("utf-8"), hashlib.sha256
    ).hexdigest()[:20]
    return f"atlas:rl:uncached:{utc_date}:{ip_hash}"


def _seconds_until_utc_midnight() -> int:
    now = datetime.now(timezone.utc)
    tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(60, int((tomorrow - now).total_seconds()))


def check_and_consume_uncached_query(
    settings: Settings, client_ip: str
) -> tuple[bool, int, int]:
    limit = int(settings.UNCACHED_RATE_LIMIT_PER_DAY)
    if limit <= 0:
        return True, 0, 0
    key = _daily_key(client_ip, settings.SECRET_KEY)
    client = None
    try:
        client = redis.from_url(
            settings.REDIS_URL,
            socket_connect_timeout=3,
            socket_timeout=3,
            decode_responses=True,
        )
        pipe = client.pipeline(transaction=True)
        pipe.incr(key)
        pipe.ttl(key)
        raw_count, raw_ttl = pipe.execute()
        count = int(raw_count)
        if raw_ttl is None or int(raw_ttl) < 0:
            client.expire(key, _seconds_until_utc_midnight())
        return count <= limit, min(count, limit), limit
    except Exception as exc:
        logger.warning("Rate-limit Redis check skipped (fail-open): %s", exc)
        return True, 0, limit
    finally:
        if client is not None:
            try:
                client.close()
            except Exception:
                pass


@contextmanager
def bind_turn_quota(
    settings: Settings, client_ip: str, *, bypass: bool = False
) -> Iterator[TurnQuotaTracker]:
    tracker = TurnQuotaTracker(
        settings=settings, client_ip=client_ip, bypass=(bypass or not client_ip)
    )
    token = _turn_quota_ctx.set(tracker)
    try:
        yield tracker
    finally:
        _turn_quota_ctx.reset(token)


def enforce_turn_uncached_quota() -> None:
    tracker = _turn_quota_ctx.get()
    if tracker is None or tracker.bypass or tracker.counted:
        return
    if int(tracker.settings.UNCACHED_RATE_LIMIT_PER_DAY) <= 0:
        return
    allowed, _used, limit = check_and_consume_uncached_query(
        tracker.settings, tracker.client_ip
    )
    if not allowed:
        raise AppError(
            429,
            "RATE_LIMITED",
            (
                f"Daily demo limit reached ({limit}/{limit} uncached AI queries today). "
                "Cached policy questions remain unlimited, or open /replay for the "
                "instant recorded walkthrough."
            ),
        )
    tracker.counted = True
