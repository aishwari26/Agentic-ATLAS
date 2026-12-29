import logging
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy.orm import Session
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from app.config import Settings
from app.core.errors import AppError
from app.db.models import ModelCall, ModelCallTier
from app.services.chunking import count_tokens

logger = logging.getLogger(__name__)

DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
EMBEDDING_BATCH_SIZE = 64

# Placeholder per-1K-token USD rates for embedding cost accounting (not in Section 23 env).
_EMBEDDING_PRICE_PER_1K: dict[str, Decimal] = {
    "text-embedding-3-small": Decimal("0.00002"),
    "text-embedding-3-large": Decimal("0.00013"),
}


class _TransientEmbeddingError(Exception):
    """Raised on HTTP 429/5xx to trigger bounded tenacity retry."""


class _EmbeddingQuotaExhaustedError(AppError):
    """Raised on hard embedding quota exhaustion so retries stop immediately."""

    def __init__(self, message: str) -> None:
        super().__init__(429, "EMBEDDING_QUOTA_EXHAUSTED", message)


_QUERY_EMBED_CACHE_MAX = 512
_QUERY_EMBED_CACHE: OrderedDict[tuple[str, str, int, str], list[float]] = OrderedDict()
_QUERY_EMBED_CACHE_LOCK = threading.Lock()
_RETRY_IN_RE = re.compile(
    r"\bretry\s+in\s+(?:(\d+(?:\.\d+)?)h)?\s*(?:(\d+(?:\.\d+)?)m)?\s*(?:(\d+(?:\.\d+)?)s)?",
    re.IGNORECASE,
)


def _parse_retry_after_seconds(raw_header: str | None, body_text: str) -> float | None:
    if raw_header is not None:
        try:
            return float(str(raw_header).strip())
        except ValueError:
            pass
    m = _RETRY_IN_RE.search(body_text or "")
    if m and any(m.groups()):
        hrs = float(m.group(1) or 0.0)
        mins = float(m.group(2) or 0.0)
        secs = float(m.group(3) or 0.0)
        return round(hrs * 3600.0 + mins * 60.0 + secs, 1)
    return None


def _classify_embedding_429(
    model_name: str,
    response: httpx.Response,
    secret_key: str = "",
) -> tuple[str, str]:
    try:
        raw_text = response.text or ""
    except Exception:
        raw_text = ""
    detail = re.sub(r"\s+", " ", raw_text).strip()
    if secret_key:
        detail = detail.replace(secret_key, "<redacted>")
    detail = detail[:320]
    retry_header = response.headers.get("retry-after") or response.headers.get("Retry-After")
    retry_secs = _parse_retry_after_seconds(retry_header, raw_text)
    parts: list[str] = []
    if retry_secs is not None:
        parts.append(f"retry_after={retry_secs}")
    if detail:
        parts.append(f"detail={detail}")
    suffix = f" | {' | '.join(parts)}" if parts else ""
    low = detail.lower()
    daily_markers = ("per day", "per_day", "requests per day", "limit: 0", "rpd")
    quota_markers = ("resource_exhausted", "free_tier_requests", "quota exceeded", "quota exhausted")
    is_daily = any(marker in low for marker in daily_markers)
    is_short_retry = retry_secs is not None and retry_secs <= 30.0
    is_quota = is_daily or (retry_secs is not None and retry_secs > 30.0) or (
        any(marker in low for marker in quota_markers) and not is_short_retry
    )
    if is_quota:
        return ("quota", f"Embedding endpoint ({model_name}) quota exhausted (HTTP 429){suffix}")
    return ("transient", f"Embedding endpoint ({model_name}) returned HTTP 429{suffix}")


@dataclass(frozen=True)
class EmbeddingResult:
    vectors: list[list[float]]
    prompt_tokens: int
    latency_ms: int
    model_name: str
    cost_usd: Decimal


def estimate_embedding_cost(model_name: str, prompt_tokens: int) -> Decimal:
    rate = _EMBEDDING_PRICE_PER_1K.get(model_name, Decimal("0.00000"))
    raw = (Decimal(prompt_tokens) / Decimal(1000)) * rate
    return raw.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)


class EmbeddingClient:
    """OpenAI-compatible embeddings client with timeouts, retries, and dimension validation."""

    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._settings = settings
        self._api_key = settings.EMBEDDING_API_KEY.strip()
        raw_base_url = settings.EMBEDDING_BASE_URL.strip()
        self._base_url = (raw_base_url or DEFAULT_OPENAI_BASE_URL).rstrip("/")
        self._model_name = settings.EMBEDDING_MODEL_NAME.strip()
        self._dimension = settings.EMBEDDING_DIMENSION
        self._timeout = float(settings.LLM_TIMEOUT_SECONDS)
        self._max_retries = settings.LLM_MAX_RETRIES
        self._has_custom_base_url = bool(raw_base_url)
        self._transport = transport

    def _ensure_configured(self) -> None:
        if not self._api_key and not self._has_custom_base_url:
            raise AppError(
                503,
                "EMBEDDING_NOT_CONFIGURED",
                "Set EMBEDDING_API_KEY (or EMBEDDING_BASE_URL for a local OpenAI-compatible server) in .env.",
            )

    def _post_batch(self, client: httpx.Client, batch: list[str]) -> dict[str, Any]:
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"

        @retry(
            retry=retry_if_exception_type(
                (httpx.TimeoutException, httpx.NetworkError, _TransientEmbeddingError)
            ),
            stop=stop_after_attempt(self._max_retries + 1),
            wait=wait_exponential(multiplier=0.5, min=0.5, max=4.0),
            reraise=True,
        )
        def _send() -> dict[str, Any]:
            response = client.post(
                f"{self._base_url}/embeddings",
                headers=headers,
                json={
                    "model": self._model_name,
                    "input": batch,
                    "dimensions": self._dimension,
                },
            )
            if response.status_code == 429:
                kind, msg = _classify_embedding_429(self._model_name, response, self._api_key)
                logger.warning("%s", msg)
                if kind == "quota":
                    raise _EmbeddingQuotaExhaustedError(msg)
                raise _TransientEmbeddingError(msg)
            if response.status_code >= 500:
                raise _TransientEmbeddingError(
                    f"Embedding endpoint returned HTTP {response.status_code}"
                )
            if response.status_code >= 400:
                raise AppError(
                    502,
                    "EMBEDDING_PROVIDER_ERROR",
                    f"Embedding provider rejected request (HTTP {response.status_code}).",
                )
            data: dict[str, Any] = response.json()
            return data

        return _send()

    def embed_texts(self, texts: list[str]) -> EmbeddingResult:
        if not texts:
            return EmbeddingResult(
                vectors=[],
                prompt_tokens=0,
                latency_ms=0,
                model_name=self._model_name,
                cost_usd=Decimal("0.000000"),
            )

        self._ensure_configured()
        all_vectors: list[list[float]] = []
        total_tokens = 0
        start = time.perf_counter()

        with httpx.Client(timeout=self._timeout, transport=self._transport) as client:
            for offset in range(0, len(texts), EMBEDDING_BATCH_SIZE):
                batch = texts[offset : offset + EMBEDDING_BATCH_SIZE]
                payload = self._post_batch(client, batch)
                raw_items = payload.get("data", [])
                items = [
                    item
                    for _, item in sorted(
                        enumerate(raw_items),
                        key=lambda pair: int(pair[1].get("index", pair[0])),
                    )
                ]
                if len(items) != len(batch):
                    raise AppError(
                        502,
                        "EMBEDDING_PROVIDER_ERROR",
                        f"Expected {len(batch)} embeddings, received {len(items)}.",
                    )
                for item in items:
                    vec = [float(x) for x in item["embedding"]]
                    if len(vec) != self._dimension:
                        raise AppError(
                            502,
                            "EMBEDDING_DIMENSION_MISMATCH",
                            f"Expected embedding dimension {self._dimension}, got {len(vec)}.",
                        )
                    all_vectors.append(vec)

                usage = payload.get("usage") or {}
                batch_tokens = usage.get("prompt_tokens")
                if isinstance(batch_tokens, int) and batch_tokens > 0:
                    total_tokens += batch_tokens
                else:
                    total_tokens += sum(count_tokens(t) for t in batch)

        latency_ms = int((time.perf_counter() - start) * 1000)
        cost_usd = estimate_embedding_cost(self._model_name, total_tokens)
        logger.info(
            "Generated embeddings",
            extra={
                "model": self._model_name,
                "count": len(all_vectors),
                "prompt_tokens": total_tokens,
                "latency_ms": latency_ms,
                "cost_usd": str(cost_usd),
            },
        )
        return EmbeddingResult(
            vectors=all_vectors,
            prompt_tokens=total_tokens,
            latency_ms=latency_ms,
            model_name=self._model_name,
            cost_usd=cost_usd,
        )

    def embed_query(self, query: str) -> EmbeddingResult:
        self._ensure_configured()
        norm_q = " ".join((query or "").split()).lower()
        if self._transport is not None or not norm_q:
            return self.embed_texts([query])
        cache_key = (self._base_url, self._model_name, self._dimension, norm_q)
        with _QUERY_EMBED_CACHE_LOCK:
            cached = _QUERY_EMBED_CACHE.get(cache_key)
            if cached is not None:
                _QUERY_EMBED_CACHE.move_to_end(cache_key)
                return EmbeddingResult(
                    vectors=[list(cached)],
                    prompt_tokens=0,
                    latency_ms=0,
                    model_name=self._model_name,
                    cost_usd=Decimal("0.000000"),
                )
        res = self.embed_texts([query])
        if len(res.vectors) == 1:
            with _QUERY_EMBED_CACHE_LOCK:
                _QUERY_EMBED_CACHE[cache_key] = list(res.vectors[0])
                _QUERY_EMBED_CACHE.move_to_end(cache_key)
                while len(_QUERY_EMBED_CACHE) > _QUERY_EMBED_CACHE_MAX:
                    _QUERY_EMBED_CACHE.popitem(last=False)
        return res


def record_embedding_call(
    db: Session,
    result: EmbeddingResult,
    *,
    trace_id: UUID | None = None,
    trace_step_id: UUID | None = None,
) -> ModelCall:
    call = ModelCall(
        trace_id=trace_id,
        trace_step_id=trace_step_id,
        model_name=result.model_name,
        model_tier=ModelCallTier.EMBEDDING,
        prompt_tokens=result.prompt_tokens,
        completion_tokens=0,
        cost_usd=result.cost_usd,
        latency_ms=result.latency_ms,
    )
    db.add(call)
    return call
