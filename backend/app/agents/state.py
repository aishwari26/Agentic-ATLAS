from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, TypedDict
from uuid import UUID

from sqlalchemy.orm import Session

from app.config import Settings
from app.services.llm import LLMClient

MAX_TOOL_ITERATIONS = 4
DEFAULT_RECURSION_LIMIT = 28


class AtlasState(TypedDict, total=False):
    # Request & RBAC scope
    query: str
    standalone_query: str
    current_query: str
    user_id: str
    user_role: str
    allowed_access_levels: list[str]
    conversation_id: str
    trace_id: str

    # Conversation memory
    history: list[dict[str, str]]
    memory_rewritten: bool

    # Supervisor routing
    route: str
    route_node: str
    route_confidence: float
    complexity: str
    route_reason: str
    compare_versions: bool

    # Specialist tool loop (hard-capped at MAX_TOOL_ITERATIONS = 4)
    tool_iterations: int
    pending_tool_action: str
    rewrite_history: list[str]
    chunks: list[dict[str, Any]]
    tool_results: list[dict[str, Any]]
    retrieval_confidence: float
    retrieval_found: bool
    live_data_used: bool

    # Generation & Verification
    direct_response: bool
    draft_answer: str
    draft_citations: list[dict[str, Any]]
    draft_invalid_citations: list[str]
    draft_is_abstention: bool
    verify_passed: bool
    verify_supported: bool
    verify_confidence: float
    verify_retries: int
    retry_feedback: str
    best_draft: dict[str, Any]
    best_rank: list[float] | None

    # Phase 7 approval hook (LangGraph interrupt() / Command(resume=...))
    pending_approval: dict[str, Any] | None
    approval_decision: dict[str, Any] | None

    # Phase 6 security & governance (never stores raw PII token_map)
    security_blocked: bool
    security_block_reason: str
    security_events: list[dict[str, Any]]
    pii_tokens_count: int
    injection_blocked_chunks: int
    policy_results: list[dict[str, Any]]
    policy_flagged: bool

    # Final output & accounting
    final_answer: str
    final_citations: list[dict[str, Any]]
    model_tier_used: str
    total_prompt_tokens: int
    total_completion_tokens: int
    total_cost_usd: str
    current_step_num: int

    # Phase 8 semantic cache
    cache_hit: bool
    cache_layer: str
    cache_key: str
    cache_similarity: float
    cache_department: str
    cache_reason: str


@dataclass
class GraphDeps:
    """Non-serializable runtime dependencies kept outside checkpointed AtlasState."""

    db: Session
    settings: Settings
    trace_id: UUID
    user_id: UUID
    user_role: str
    large_llm: LLMClient
    small_llm: LLMClient
    max_verification_retries: int = 2
    max_tool_iterations: int = MAX_TOOL_ITERATIONS
    emit_event: Callable[[dict[str, Any]], None] = field(default=lambda _evt: None)
    create_step: Callable[..., tuple[Any, float]] | None = None
    finish_step: Callable[..., None] | None = None
    step_counter: int = 1
    embedding_client: Any = None
    failed_step_number: int | None = None
    pii_token_map: dict[str, str] = field(default_factory=dict)
    cache_query_embedding: list[float] | None = None
    cache_query_norm: str = ""
    cache_access_scope: tuple[str, ...] = ()

    def next_step_num(self) -> int:
        num = self.step_counter
        self.step_counter += 1
        return num

    def add_cost(
        self,
        state: AtlasState,
        llm_result: Any,
    ) -> dict[str, Any]:
        if llm_result is None:
            return {}
        prompt_t = int(state.get("total_prompt_tokens", 0)) + int(
            getattr(llm_result, "prompt_tokens", 0) or 0
        )
        comp_t = int(state.get("total_completion_tokens", 0)) + int(
            getattr(llm_result, "completion_tokens", 0) or 0
        )
        prev_cost = Decimal(str(state.get("total_cost_usd", "0.000000")))
        added = Decimal(str(getattr(llm_result, "cost_usd", 0) or 0))
        return {
            "total_prompt_tokens": prompt_t,
            "total_completion_tokens": comp_t,
            "total_cost_usd": f"{prev_cost + added:.6f}",
        }
