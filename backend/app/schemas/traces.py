from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class TraceStepResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    trace_id: UUID
    step_number: int
    step_type: str
    agent_name: str
    tool_name: str | None = None
    input: dict[str, Any]
    output: dict[str, Any]
    status: str
    error_message: str | None = None
    latency_ms: int
    prompt_tokens: int
    completion_tokens: int
    cost_usd: Decimal
    created_at: datetime


class TraceSummaryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    conversation_id: UUID | None = None
    message_id: UUID | None = None
    user_id: UUID
    user_query_redacted: str
    route: str
    complexity: str
    model_tier_used: str
    cache_hit: bool
    status: str
    failed_step_number: int | None = None
    total_latency_ms: int
    total_prompt_tokens: int
    total_completion_tokens: int
    total_cost_usd: Decimal
    created_at: datetime
    step_count: int = 0
    failed_steps_count: int = 0
    retry_count: int = 0


class TraceDetailResponse(TraceSummaryResponse):
    steps: list[TraceStepResponse] = []
