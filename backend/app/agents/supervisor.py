import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from app.services.llm import LLMClient, record_model_call
from app.services.retrieval import is_version_comparison_query

_PROMPT_PATH = Path(__file__).resolve().parents[1] / "prompts" / "supervisor.txt"
_VALID_ROUTES = {"hr", "it", "finance", "general"}
_LOW_CONFIDENCE_THRESHOLD = 0.55

_HR_KW = re.compile(
    r"\b(leave|casual|sick|earned|parental|maternity|paternity|handbook|onboarding|"
    r"attendance|remote\s+work|benefit|insurance|conduct|harassment|performance\s+review|"
    r"appraisal|salary|compensation|pay\s*band|ctc|hr)\b",
    re.IGNORECASE,
)
_IT_KW = re.compile(
    r"\b(vpn|password|lockout|mfa|sso|wifi|wi-fi|laptop|hardware|software|license|"
    r"access\s+request|infosec|security|incident|on-?call|sev-?[123]|postmortem|"
    r"gpu|compute|model\s+release|responsible\s+ai|data\s+privacy|ticket|acme-\d+|outage)\b",
    re.IGNORECASE,
)
_FIN_KW = re.compile(
    r"\b(expense|reimburs\w*|travel|flight|hotel|cap|procurement|vendor|invoice|"
    r"budget|corporate\s+card|per\s+diem|tax|form\s*16|claim|clm-|finance|gst)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class RoutingDecision:
    route: str
    confidence: float
    complexity: str
    reason: str
    compare_versions: bool
    llm_result: Any = None


def _load_supervisor_prompt() -> str:
    if _PROMPT_PATH.exists():
        return _PROMPT_PATH.read_text(encoding="utf-8").strip()
    return (
        "Route the query to hr, it, finance, or general and return strict JSON: "
        '{"route": "hr|it|finance|general", "confidence": 0.0, "complexity": "simple|complex", "reason": "..."}'
    )


def _extract_json_obj(raw: str) -> dict[str, Any]:
    cleaned = re.sub(r"^```(?:json)?\s*", "", (raw or "").strip(), flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("{")
    if start == -1:
        raise ValueError("No JSON object in supervisor output.")
    obj, _ = json.JSONDecoder().raw_decode(cleaned[start:])
    if not isinstance(obj, dict):
        raise ValueError("Supervisor JSON root must be an object.")
    return obj


def _keyword_fallback(query: str) -> tuple[str, float, str]:
    hits = {
        "hr": len(_HR_KW.findall(query)),
        "it": len(_IT_KW.findall(query)),
        "finance": len(_FIN_KW.findall(query)),
    }
    best_dept = max(hits, key=lambda k: hits[k])
    best_count = hits[best_dept]
    if best_count == 0:
        return "general", 0.45, "No strong domain keyword match; defaulting to general."
    total = sum(hits.values())
    if best_count / total < 0.6 and sum(1 for v in hits.values() if v > 0) > 1:
        return "general", 0.50, "Multi-department query; routing to general."
    conf = 0.85 if best_count >= 2 else 0.72
    return best_dept, conf, f"Keyword fallback matched {best_dept.upper()} terms."


def route_query(
    query: str,
    llm: LLMClient,
    *,
    db: Session | None = None,
    trace_id: UUID | None = None,
    trace_step_id: UUID | None = None,
) -> RoutingDecision:
    compare_versions = is_version_comparison_query(query)
    messages = [
        {"role": "system", "content": _load_supervisor_prompt()},
        {"role": "user", "content": query.strip()},
    ]
    llm_result = None
    try:
        llm_result = llm.complete(messages, temperature=0.0, max_tokens=200)
        if db is not None:
            record_model_call(db, llm_result, trace_id=trace_id, trace_step_id=trace_step_id)
        parsed = _extract_json_obj(llm_result.content)
        route = str(parsed.get("route", "general")).strip().lower()
        if route not in _VALID_ROUTES:
            route = "general"
        confidence = max(0.0, min(1.0, float(parsed.get("confidence", 0.5))))
        complexity = str(parsed.get("complexity", "simple")).strip().lower()
        if complexity not in {"simple", "complex"}:
            complexity = "complex" if compare_versions else "simple"
        elif compare_versions:
            complexity = "complex"
        reason = str(parsed.get("reason", "")).strip() or "Supervisor classification."
    except Exception:
        route, confidence, reason = _keyword_fallback(query)
        complexity = "complex" if compare_versions else "simple"

    # Blueprint rule: low-confidence routing falls back to the general agent.
    if route != "general" and confidence < _LOW_CONFIDENCE_THRESHOLD:
        reason = f"Low confidence ({confidence:.2f}) for {route}; routed to general."
        route = "general"

    return RoutingDecision(
        route=route,
        confidence=confidence,
        complexity=complexity,
        reason=reason,
        compare_versions=compare_versions,
        llm_result=llm_result,
    )
