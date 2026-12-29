import json
from dataclasses import dataclass
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest

from app.agents.rag_agent import GeneralRAGAgent, resolve_citations
from app.agents.verification_agent import VerificationAgent
from app.config import Settings
from app.core.errors import AppError
from app.db.models import ModelCallTier
from app.services.chat_service import (
    chunk_text_for_sse,
    format_sse,
    run_verified_rag_pipeline,
    sse_done,
)
from app.services.llm import LLMClient, estimate_llm_cost


@dataclass
class FakeChunk:
    chunk_id: str
    document_id: str
    document_title: str
    section_heading: str
    content: str
    score: float
    vector_rank: int = 1
    fts_rank: int = 1
    page_number: int = 1


class _NoopDB:
    def __init__(self) -> None:
        self.added: list[object] = []

    def add(self, obj: object) -> None:
        self.added.append(obj)

    def flush(self) -> None:
        pass


def _test_settings(**overrides) -> Settings:
    defaults = dict(
        SECRET_KEY="test-secret-key-for-unit-tests-only-1234567890",
        DATABASE_URL="postgresql://atlas:atlas@localhost:5432/atlas",
        REDIS_URL="redis://localhost:6379/0",
        LARGE_MODEL_API_KEY="fake-large-key",
        LARGE_MODEL_BASE_URL="https://large.example/v1",
        LARGE_MODEL_NAME="gemini-helium",
        SMALL_MODEL_API_KEY="fake-small-key",
        SMALL_MODEL_BASE_URL="https://small.example/v1",
        SMALL_MODEL_NAME="openai/gpt-oss-20b",
        EMBEDDING_API_KEY="fake-embed-key",
        EMBEDDING_BASE_URL="https://embed.example/v1",
        EMBEDDING_MODEL_NAME="gemini-embedding-001",
        EMBEDDING_DIMENSION=1536,
        LLM_TIMEOUT_SECONDS=10,
        LLM_MAX_RETRIES=2,
        PRICE_SMALL_PER_1K_INPUT=Decimal("0.0010"),
        PRICE_SMALL_PER_1K_OUTPUT=Decimal("0.0020"),
        PRICE_LARGE_PER_1K_INPUT=Decimal("0.0100"),
        PRICE_LARGE_PER_1K_OUTPUT=Decimal("0.0300"),
        MAX_VERIFICATION_RETRIES=2,
    )
    defaults.update(overrides)
    return Settings(**defaults)


def test_estimate_llm_cost_precision():
    settings = _test_settings()
    assert estimate_llm_cost(ModelCallTier.SMALL, 500, 250, settings) == Decimal("0.001000")
    assert estimate_llm_cost(ModelCallTier.LARGE, 1000, 1000, settings) == Decimal("0.040000")


def test_llm_client_retries_on_503_then_succeeds():
    attempts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        if attempts["count"] == 1:
            return httpx.Response(503, json={"error": {"message": "busy"}})
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "OK"}}],
                "usage": {"prompt_tokens": 120, "completion_tokens": 30},
            },
        )

    client = LLMClient(
        _test_settings(),
        ModelCallTier.LARGE,
        transport=httpx.MockTransport(handler),
    )
    result = client.complete([{"role": "user", "content": "hi"}])
    assert attempts["count"] == 2
    assert result.content == "OK"
    assert result.prompt_tokens == 120
    assert result.completion_tokens == 30
    assert result.cost_usd == Decimal("0.002100")
    assert not result.used_fallback_token_count


def test_llm_client_does_not_retry_on_400():
    attempts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        return httpx.Response(400, text="bad request")

    client = LLMClient(
        _test_settings(),
        ModelCallTier.SMALL,
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(AppError) as exc_info:
        client.complete([{"role": "user", "content": "bad"}])
    assert attempts["count"] == 1
    assert exc_info.value.status_code == 502


def test_llm_client_fallback_token_counting_when_usage_missing():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "Casual leave is 12 days per year."}}]},
        )

    client = LLMClient(
        _test_settings(),
        ModelCallTier.SMALL,
        transport=httpx.MockTransport(handler),
    )
    result = client.complete([{"role": "user", "content": "How many casual leave days?"}])
    assert result.used_fallback_token_count is True
    assert result.prompt_tokens > 0
    assert result.completion_tokens > 0


def test_llm_client_stream_parses_deltas_and_retries_without_stream_options():
    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        body = json.loads(request.content.decode("utf-8"))
        if "stream_options" in body:
            return httpx.Response(400, text="stream_options unsupported")
        sse_body = (
            'data: {"choices":[{"delta":{"content":"Hello "}}]}\n\n'
            'data: {"choices":[{"delta":{"content":"world!"}}]}\n\n'
            "data: [DONE]\n\n"
        )
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=sse_body.encode("utf-8"),
        )

    client = LLMClient(
        _test_settings(),
        ModelCallTier.SMALL,
        transport=httpx.MockTransport(handler),
    )
    chunks = list(client.stream([{"role": "user", "content": "hi"}]))
    assert calls["count"] == 2
    assert "".join(c.delta for c in chunks) == "Hello world!"
    assert chunks[-1].done is True
    assert chunks[-1].result is not None
    assert chunks[-1].result.content == "Hello world!"


def test_resolve_citations_matches_section_11_shape():
    chunk = FakeChunk(
        chunk_id="c1",
        document_id="d1",
        document_title="HR-01 Leave Policy",
        section_heading="4.2 Casual Leave",
        content="Employees receive 12 casual leave days annually.",
        score=0.9919,
        page_number=3,
    )
    text = (
        "You get 12 casual leave days [HR-01 Leave Policy, Section 4.2]. "
        "No carry forward [HR-01 Leave Policy, Section 9.9]."
    )
    verified, invalid = resolve_citations(text, [chunk])
    assert len(verified) == 1
    assert verified[0].to_dict() == {
        "title": "HR-01 Leave Policy",
        "section": "4.2 Casual Leave",
        "page": 3,
        "chunk_id": "c1",
    }
    assert invalid == ["[HR-01 Leave Policy, Section 9.9]"]


def test_verification_retry_loop_recovers_on_second_attempt():
    gen_calls = {"count": 0}
    ver_calls = {"count": 0}

    def gen_handler(request: httpx.Request) -> httpx.Response:
        gen_calls["count"] += 1
        body = json.loads(request.content.decode("utf-8"))
        user_msg = body["messages"][-1]["content"]
        if "VERIFICATION FEEDBACK" in user_msg:
            reply = "You get 12 casual leave days [HR-01 Leave Policy, Section 4.2]."
        else:
            reply = "You get 15 casual leave days [HR-01 Leave Policy, Section 9.9]."
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": reply}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 20},
            },
        )

    def ver_handler(request: httpx.Request) -> httpx.Response:
        ver_calls["count"] += 1
        if ver_calls["count"] == 1:
            ver_json = {
                "supported": False,
                "confidence": 0.2,
                "unsupported_claims": ["15 days instead of 12"],
                "feedback": "Use 12 days from Section 4.2.",
            }
        else:
            ver_json = {
                "supported": True,
                "confidence": 0.96,
                "unsupported_claims": [],
                "feedback": "",
            }
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(ver_json)}}],
                "usage": {"prompt_tokens": 80, "completion_tokens": 25},
            },
        )

    settings = _test_settings()
    rag = GeneralRAGAgent(
        LLMClient(settings, ModelCallTier.LARGE, transport=httpx.MockTransport(gen_handler))
    )
    ver = VerificationAgent(
        LLMClient(settings, ModelCallTier.SMALL, transport=httpx.MockTransport(ver_handler))
    )
    chunk = FakeChunk(
        chunk_id="c1",
        document_id="d1",
        document_title="HR-01 Leave Policy",
        section_heading="4.2 Casual Leave",
        content="Employees receive 12 casual leave days annually.",
        score=0.9919,
    )
    db = _NoopDB()

    events = list(
        run_verified_rag_pipeline(
            db,  # type: ignore[arg-type]
            query="How many casual leave days do I get?",
            chunks=[chunk],
            history=[],
            rag_agent=rag,
            verifier=ver,
            max_retries=2,
            trace_id=uuid4(),
            starting_step_number=2,
        )
    )
    result_tuple = [e for e in events if e[0] == "__result__"][0]
    _, final_draft, final_ver, retries_used, total_in, total_out, _, next_step = result_tuple

    assert gen_calls["count"] == 2
    assert ver_calls["count"] == 2
    assert retries_used == 1
    assert final_ver.passed is True
    assert "Section 4.2" in final_draft.answer
    assert total_in == 360
    assert total_out == 90
    # steps 2 (gen), 3 (verify fail), 4 (retry), 5 (gen), 6 (verify pass) -> next is 7
    assert next_step == 7


def test_verification_stops_after_max_two_retries():
    gen_calls = {"count": 0}

    def gen_handler(request: httpx.Request) -> httpx.Response:
        gen_calls["count"] += 1
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "Unsupported claim with no citation."}}],
                "usage": {"prompt_tokens": 50, "completion_tokens": 10},
            },
        )

    def ver_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "supported": False,
                                    "confidence": 0.1,
                                    "unsupported_claims": ["No citation"],
                                    "feedback": "Cite Section 4.2.",
                                }
                            )
                        }
                    }
                ],
                "usage": {"prompt_tokens": 50, "completion_tokens": 15},
            },
        )

    settings = _test_settings()
    rag = GeneralRAGAgent(
        LLMClient(settings, ModelCallTier.LARGE, transport=httpx.MockTransport(gen_handler))
    )
    ver = VerificationAgent(
        LLMClient(settings, ModelCallTier.SMALL, transport=httpx.MockTransport(ver_handler))
    )
    chunk = FakeChunk(
        chunk_id="c1",
        document_id="d1",
        document_title="HR-01 Leave Policy",
        section_heading="4.2 Casual Leave",
        content="Employees receive 12 casual leave days annually.",
        score=0.9919,
    )

    events = list(
        run_verified_rag_pipeline(
            _NoopDB(),  # type: ignore[arg-type]
            query="How many casual leave days do I get?",
            chunks=[chunk],
            history=[],
            rag_agent=rag,
            verifier=ver,
            max_retries=2,
            trace_id=uuid4(),
            starting_step_number=2,
        )
    )
    result_tuple = [e for e in events if e[0] == "__result__"][0]
    _, _, final_ver, retries_used, _, _, _, _ = result_tuple

    assert gen_calls["count"] == 3
    assert retries_used == 2
    assert final_ver.passed is False


def test_section_11_sse_helpers():
    frame = format_sse({"type": "token", "text": "Hi"})
    assert frame == 'data: {"type": "token", "text": "Hi"}\n\n'

    tid = uuid4()
    mid = uuid4()
    done_evt = sse_done(
        trace_id=tid,
        message_id=mid,
        model_tier="large",
        cache_hit=False,
        cost_usd=Decimal("0.000400"),
        latency_ms=1830,
    )
    assert done_evt == {
        "type": "done",
        "trace_id": str(tid),
        "message_id": str(mid),
        "model_tier": "large",
        "cache_hit": False,
        "cost_usd": 0.0004,
        "latency_ms": 1830,
    }

    sample = "  Hello  world!\nLine 2 [HR-01 Leave Policy, Section 4.2]"
    assert "".join(chunk_text_for_sse(sample)) == sample
