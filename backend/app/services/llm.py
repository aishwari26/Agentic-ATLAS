import json
import logging
import time
from collections.abc import Iterator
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


import logging
import re

_llm_logger = logging.getLogger(__name__)
_SECRET_SCRUB_RE = re.compile(
    r"(?:sk-[A-Za-z0-9_-]{8,}|AIza[A-Za-z0-9_-]{10,}|gsk_[A-Za-z0-9_-]{8,}|Bearer\s+\S+)"
)
_QUOTA_EXHAUSTED_MARKERS = (
    "insufficient_quota",
    "exceeded your current quota",
    "quota exceeded",
    "quota exhausted",
    "daily limit",
    "tokens per day",
    "requests per day",
    "(tpd)",
    "(rpd)",
)
_PER_MINUTE_MARKERS = ("per minute", "(tpm)", "(rpm)")


def _sanitize_error_detail(text: str, limit: int = 240) -> str:
    collapsed = " ".join((text or "").split())
    return _SECRET_SCRUB_RE.sub("[REDACTED]", collapsed)[:limit]


def _classify_429_error(
    model_name: str,
    response: Any,
    *,
    max_retry_after_seconds: float = 15.0,
) -> tuple[str, str]:
    raw_body = str(getattr(response, "text", "") or "")
    body_lower = raw_body[:800].lower()
    detail = _sanitize_error_detail(raw_body)
    headers = getattr(response, "headers", None) or {}
    retry_after_raw = headers.get("retry-after") or headers.get("Retry-After")
    retry_after_secs: float | None = None
    if retry_after_raw is not None:
        try:
            retry_after_secs = float(str(retry_after_raw).strip())
        except ValueError:
            retry_after_secs = None

    parts: list[str] = []
    if retry_after_raw is not None:
        parts.append(f"retry_after={str(retry_after_raw).strip()[:32]}")
    if detail:
        parts.append(f"detail={detail}")
    suffix = f" | {' | '.join(parts)}" if parts else ""

    is_per_minute = any(m in body_lower for m in _PER_MINUTE_MARKERS)
    is_quota = (
        ("exceeded your current quota" in body_lower and "plan and billing" in body_lower)
        or (not is_per_minute and any(m in body_lower for m in _QUOTA_EXHAUSTED_MARKERS))
    )
    if is_quota or (retry_after_secs is not None and retry_after_secs > max_retry_after_seconds):
        return ("quota", f"LLM endpoint ({model_name}) quota exhausted (HTTP 429){suffix}")
    return ("transient", f"LLM endpoint ({model_name}) returned HTTP 429{suffix}")


class _TransientLLMError(Exception):
    """Raised on HTTP 429/5xx to trigger bounded tenacity retry."""


class _QuotaExhaustedError(Exception):
    """Raised on hard quota-exhaustion 429 so fallback triggers immediately."""


@dataclass(frozen=True)
class LLMResult:
    content: str
    prompt_tokens: int
    completion_tokens: int
    latency_ms: int
    model_name: str
    model_tier: ModelCallTier
    cost_usd: Decimal
    used_fallback_token_count: bool = False


@dataclass(frozen=True)
class LLMStreamChunk:
    delta: str = ""
    done: bool = False
    result: LLMResult | None = None


def estimate_llm_cost(
    model_tier: ModelCallTier,
    prompt_tokens: int,
    completion_tokens: int,
    settings: Settings,
) -> Decimal:
    if model_tier == ModelCallTier.SMALL:
        in_rate = Decimal(str(settings.PRICE_SMALL_PER_1K_INPUT))
        out_rate = Decimal(str(settings.PRICE_SMALL_PER_1K_OUTPUT))
    elif model_tier == ModelCallTier.LARGE:
        in_rate = Decimal(str(settings.PRICE_LARGE_PER_1K_INPUT))
        out_rate = Decimal(str(settings.PRICE_LARGE_PER_1K_OUTPUT))
    else:
        return Decimal("0.000000")

    raw = (
        (Decimal(prompt_tokens) / Decimal(1000)) * in_rate
        + (Decimal(completion_tokens) / Decimal(1000)) * out_rate
    )
    return raw.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)


def count_message_tokens(messages: list[dict[str, str]]) -> int:
    # Account for ~4 overhead tokens per message plus role/content text.
    total = 0
    for msg in messages:
        total += 4
        total += count_tokens(msg.get("role", ""))
        total += count_tokens(msg.get("content", ""))
    return total + 2


def _extract_message_content(message: dict[str, Any]) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text", "")))
            elif isinstance(item, str):
                parts.append(item)
        return "".join(parts)
    return ""


class LLMClient:
    """OpenAI-compatible chat completions client with retries, token counting, and cost math."""

    def __init__(
        self,
        settings: Settings,
        tier: ModelCallTier,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if tier not in (ModelCallTier.SMALL, ModelCallTier.LARGE):
            raise ValueError(f"LLMClient supports SMALL or LARGE tier, got {tier}.")

        self._settings = settings
        self._tier = tier
        self._transport = transport
        self._timeout = float(settings.LLM_TIMEOUT_SECONDS)
        self._max_retries = max(0, int(settings.LLM_MAX_RETRIES))

        if tier == ModelCallTier.SMALL:
            self._api_key = settings.SMALL_MODEL_API_KEY.strip()
            raw_base_url = settings.SMALL_MODEL_BASE_URL.strip()
            self._model_name = settings.SMALL_MODEL_NAME.strip()
            self._env_prefix = "SMALL_MODEL"
        else:
            self._api_key = settings.LARGE_MODEL_API_KEY.strip()
            raw_base_url = settings.LARGE_MODEL_BASE_URL.strip()
            self._model_name = settings.LARGE_MODEL_NAME.strip()
            self._env_prefix = "LARGE_MODEL"

        self._has_custom_base_url = bool(raw_base_url)
        self._base_url = (raw_base_url or DEFAULT_OPENAI_BASE_URL).rstrip("/")

    @property
    def model_name(self) -> str:
        return self._model_name

    @property
    def model_tier(self) -> ModelCallTier:
        return self._tier

    def _ensure_configured(self) -> None:
        if not self._model_name:
            raise AppError(
                503,
                "LLM_NOT_CONFIGURED",
                f"Set {self._env_prefix}_NAME in .env.",
            )
        if not self._api_key and not self._has_custom_base_url:
            raise AppError(
                503,
                "LLM_NOT_CONFIGURED",
                f"Set {self._env_prefix}_API_KEY (or {self._env_prefix}_BASE_URL for a local server) in .env.",
            )

    def _headers(self) -> dict[str, str]:
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    def _build_payload(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float,
        max_tokens: int | None,
        stream: bool,
        include_usage: bool,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self._model_name,
            "messages": messages,
            "temperature": temperature,
            "stream": stream,
        }
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        if stream and include_usage:
            payload["stream_options"] = {"include_usage": True}
        return payload

    def _post_completion(
        self,
        client: httpx.Client,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        from app.core.rate_limit import enforce_turn_uncached_quota

        enforce_turn_uncached_quota()

        @retry(
            retry=retry_if_exception_type(
                (httpx.TimeoutException, httpx.NetworkError, _TransientLLMError)
            ),
            stop=stop_after_attempt(self._max_retries + 1),
            wait=wait_exponential(multiplier=1.0, min=1.0, max=8.0),
            reraise=True,
        )
        def _send() -> dict[str, Any]:
            response = client.post(
                f"{self._base_url}/chat/completions",
                headers=self._headers(),
                json=payload,
            )
            if response.status_code == 429:
                kind, msg = _classify_429_error(self._model_name, response)
                _llm_logger.warning(msg)
                if kind == "quota":
                    raise _QuotaExhaustedError(msg)
                raise _TransientLLMError(msg)
            if response.status_code >= 500:
                raise _TransientLLMError(
                    f"LLM endpoint ({self._model_name}) returned HTTP {response.status_code}"
                )
            if response.status_code >= 400:
                detail = response.text[:300].strip()
                raise AppError(
                    502,
                    "LLM_PROVIDER_ERROR",
                    f"LLM provider ({self._model_name}) rejected request (HTTP {response.status_code}): {detail}",
                )
            data: dict[str, Any] = response.json()
            return data

        return _send()

    def complete(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.2,
        max_tokens: int | None = 1200,
    ) -> LLMResult:
        self._ensure_configured()
        payload = self._build_payload(
            messages,
            temperature=temperature,
            max_tokens=max_tokens,
            stream=False,
            include_usage=False,
        )
        start = time.perf_counter()

        try:
            with httpx.Client(timeout=self._timeout, transport=self._transport) as client:
                data = self._post_completion(client, payload)
        except (_QuotaExhaustedError, _TransientLLMError, httpx.TimeoutException, httpx.NetworkError) as exc:
            raise AppError(
                503,
                "LLM_PROVIDER_UNAVAILABLE",
                f"Model '{self._model_name}' is temporarily unavailable after retries: {exc}",
            ) from exc

        choices = data.get("choices") or []
        if not choices:
            raise AppError(
                502,
                "LLM_PROVIDER_ERROR",
                f"LLM provider ({self._model_name}) returned no choices.",
            )

        content = _extract_message_content(choices[0].get("message") or {})
        usage = data.get("usage") or {}
        used_fallback = False

        prompt_tokens = usage.get("prompt_tokens")
        completion_tokens = usage.get("completion_tokens")
        if not isinstance(prompt_tokens, int) or prompt_tokens < 0:
            prompt_tokens = count_message_tokens(messages)
            used_fallback = True
        if not isinstance(completion_tokens, int) or completion_tokens < 0:
            completion_tokens = count_tokens(content)
            used_fallback = True

        latency_ms = int((time.perf_counter() - start) * 1000)
        cost_usd = estimate_llm_cost(
            self._tier, prompt_tokens, completion_tokens, self._settings
        )
        logger.info(
            "LLM completion succeeded",
            extra={
                "model": self._model_name,
                "tier": self._tier.value,
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "latency_ms": latency_ms,
                "cost_usd": str(cost_usd),
                "fallback_tokens": used_fallback,
            },
        )
        return LLMResult(
            content=content,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            latency_ms=latency_ms,
            model_name=self._model_name,
            model_tier=self._tier,
            cost_usd=cost_usd,
            used_fallback_token_count=used_fallback,
        )

    def stream(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.2,
        max_tokens: int | None = 1200,
    ) -> Iterator[LLMStreamChunk]:
        """Stream OpenAI-compatible SSE chat deltas; retries only before first yielded token."""
        self._ensure_configured()
        from app.core.rate_limit import enforce_turn_uncached_quota

        enforce_turn_uncached_quota()
        start = time.perf_counter()
        include_usage = True
        attempts = 0
        max_attempts = self._max_retries + 1

        with httpx.Client(timeout=self._timeout, transport=self._transport) as client:
            while True:
                attempts += 1
                payload = self._build_payload(
                    messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    stream=True,
                    include_usage=include_usage,
                )
                try:
                    with client.stream(
                        "POST",
                        f"{self._base_url}/chat/completions",
                        headers=self._headers(),
                        json=payload,
                    ) as response:
                        if response.status_code == 400 and include_usage:
                            # Some OpenAI-compatible servers reject stream_options.
                            include_usage = False
                            attempts -= 1
                            continue
                        if response.status_code == 429 or response.status_code >= 500:
                            raise _TransientLLMError(
                                f"Streaming LLM ({self._model_name}) returned HTTP {response.status_code}"
                            )
                        if response.status_code >= 400:
                            body = response.read().decode("utf-8", errors="replace")[:300]
                            raise AppError(
                                502,
                                "LLM_PROVIDER_ERROR",
                                f"LLM provider ({self._model_name}) rejected stream (HTTP {response.status_code}): {body}",
                            )

                        parts: list[str] = []
                        prompt_tokens: int | None = None
                        completion_tokens: int | None = None

                        for raw_line in response.iter_lines():
                            line = raw_line.strip()
                            if not line or not line.startswith("data:"):
                                continue
                            data_str = line[5:].strip()
                            if data_str == "[DONE]":
                                break
                            try:
                                event = json.loads(data_str)
                            except json.JSONDecodeError:
                                continue

                            usage = event.get("usage")
                            if isinstance(usage, dict):
                                pt = usage.get("prompt_tokens")
                                ct = usage.get("completion_tokens")
                                if isinstance(pt, int) and pt >= 0:
                                    prompt_tokens = pt
                                if isinstance(ct, int) and ct >= 0:
                                    completion_tokens = ct

                            choices = event.get("choices") or []
                            if not choices:
                                continue
                            delta = choices[0].get("delta") or {}
                            text = delta.get("content")
                            if isinstance(text, str) and text:
                                parts.append(text)
                                yield LLMStreamChunk(delta=text)

                        full_text = "".join(parts)
                        used_fallback = False
                        if prompt_tokens is None:
                            prompt_tokens = count_message_tokens(messages)
                            used_fallback = True
                        if completion_tokens is None:
                            completion_tokens = count_tokens(full_text)
                            used_fallback = True

                        latency_ms = int((time.perf_counter() - start) * 1000)
                        cost_usd = estimate_llm_cost(
                            self._tier, prompt_tokens, completion_tokens, self._settings
                        )
                        yield LLMStreamChunk(
                            done=True,
                            result=LLMResult(
                                content=full_text,
                                prompt_tokens=prompt_tokens,
                                completion_tokens=completion_tokens,
                                latency_ms=latency_ms,
                                model_name=self._model_name,
                                model_tier=self._tier,
                                cost_usd=cost_usd,
                                used_fallback_token_count=used_fallback,
                            ),
                        )
                        return
                except (_TransientLLMError, httpx.TimeoutException, httpx.NetworkError) as exc:
                    if attempts >= max_attempts:
                        raise AppError(
                            503,
                            "LLM_PROVIDER_UNAVAILABLE",
                            f"Streaming model '{self._model_name}' unavailable after {attempts} attempts: {exc}",
                        ) from exc
                    sleep_seconds = min(8.0, float(2 ** (attempts - 1)))
                    time.sleep(sleep_seconds)


def get_small_llm_client(
    settings: Settings,
    *,
    transport: httpx.BaseTransport | None = None,
) -> LLMClient:
    return LLMClient(settings, ModelCallTier.SMALL, transport=transport)


def get_large_llm_client(
    settings: Settings,
    *,
    transport: httpx.BaseTransport | None = None,
) -> LLMClient:
    return LLMClient(settings, ModelCallTier.LARGE, transport=transport)


def record_model_call(
    db: Session,
    result: LLMResult,
    *,
    trace_id: UUID | None = None,
    trace_step_id: UUID | None = None,
) -> ModelCall:
    call = ModelCall(
        trace_id=trace_id,
        trace_step_id=trace_step_id,
        model_name=result.model_name,
        model_tier=result.model_tier,
        prompt_tokens=result.prompt_tokens,
        completion_tokens=result.completion_tokens,
        cost_usd=result.cost_usd,
        latency_ms=result.latency_ms,
    )
    db.add(call)
    return call
