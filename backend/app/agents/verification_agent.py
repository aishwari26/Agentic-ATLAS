import json
import re
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from app.agents.rag_agent import RAGDraftResult
from app.prompts.verification import build_verification_messages
from app.services.llm import LLMClient, LLMResult, record_model_call

MIN_VERIFICATION_CONFIDENCE = 0.70


@dataclass(frozen=True)
class VerificationResult:
    passed: bool
    supported: bool
    confidence: float
    unsupported_claims: list[str] = field(default_factory=list)
    invalid_citations: list[str] = field(default_factory=list)
    missing_citations: bool = False
    feedback: str = ""
    llm_result: LLMResult | None = None

    def to_retry_feedback(self) -> str:
        parts: list[str] = []
        if self.invalid_citations:
            parts.append(
                "Remove or fix these invalid citations (not present in retrieved sources): "
                + ", ".join(self.invalid_citations)
            )
        if self.missing_citations:
            parts.append(
                "Add inline citations in the exact format [Document Title, Section X.Y] "
                "immediately after each factual claim."
            )
        if self.unsupported_claims:
            parts.append(
                "Remove or correct these unsupported claims: "
                + "; ".join(self.unsupported_claims)
            )
        if self.feedback:
            parts.append(self.feedback)
        return "\n".join(f"- {p}" for p in parts)

    def to_dict(self, *, attempt: int, retries_used: int) -> dict[str, Any]:
        return {
            "attempt": attempt,
            "retries_used": retries_used,
            "passed": self.passed,
            "supported": self.supported,
            "confidence": round(self.confidence, 4),
            "unsupported_claims": self.unsupported_claims,
            "invalid_citations": self.invalid_citations,
            "missing_citations": self.missing_citations,
            "feedback": self.feedback,
        }


def _extract_json_object(raw: str) -> dict[str, Any]:
    cleaned = raw.strip()
    # Strip optional markdown code fences like ```json ... ```
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)

    first_brace = cleaned.find("{")
    if first_brace == -1:
        raise ValueError("No JSON object found in verification response.")

    decoder = json.JSONDecoder()
    obj, _ = decoder.raw_decode(cleaned[first_brace:])
    if not isinstance(obj, dict):
        raise ValueError("Verification JSON root must be an object.")
    return obj


class VerificationAgent:
    """Checks factual grounding and [Document Title, Section X.Y] citations."""

    def __init__(
        self,
        llm_client: LLMClient,
        *,
        min_confidence: float = MIN_VERIFICATION_CONFIDENCE,
    ) -> None:
        self._llm = llm_client
        self._min_confidence = min_confidence

    def verify(
        self,
        query: str,
        draft: RAGDraftResult,
        chunks: list[Any],
        *,
        db: Session | None = None,
        trace_id: UUID | None = None,
        trace_step_id: UUID | None = None,
    ) -> VerificationResult:
        # No source chunks retrieved means abstention is the grounded answer.
        if not chunks:
            return VerificationResult(
                passed=draft.is_abstention,
                supported=draft.is_abstention,
                confidence=1.0 if draft.is_abstention else 0.0,
                unsupported_claims=[] if draft.is_abstention else ["Answer provided without retrieved sources."],
                invalid_citations=draft.invalid_citations,
                missing_citations=False,
                feedback="" if draft.is_abstention else "Abstain when no source excerpts are available.",
                llm_result=None,
            )

        invalid_citations = list(draft.invalid_citations)
        missing_citations = (not draft.is_abstention) and (len(draft.citations) == 0)

        messages = build_verification_messages(
            query,
            draft.answer,
            chunks,
            invalid_citations=invalid_citations,
            missing_citations=missing_citations,
        )
        llm_result = self._llm.complete(messages, temperature=0.0, max_tokens=2000)
        if db is not None:
            record_model_call(
                db,
                llm_result,
                trace_id=trace_id,
                trace_step_id=trace_step_id,
            )

        try:
            parsed = _extract_json_object(llm_result.content)
            llm_supported = bool(parsed.get("supported", False))
            raw_conf = float(parsed.get("confidence", 0.0))
            confidence = max(0.0, min(1.0, raw_conf))
            raw_claims = parsed.get("unsupported_claims") or []
            unsupported_claims = [str(c).strip() for c in raw_claims if str(c).strip()]
            feedback = str(parsed.get("feedback", "") or "").strip()
        except (ValueError, TypeError, json.JSONDecodeError):
            return VerificationResult(
                passed=False,
                supported=False,
                confidence=0.0,
                unsupported_claims=["Verification response was not valid JSON."],
                invalid_citations=invalid_citations,
                missing_citations=missing_citations,
                feedback="Regenerate cleanly with explicit [Document Title, Section X.Y] citations.",
                llm_result=llm_result,
            )

        passed = (
            llm_supported
            and not invalid_citations
            and not missing_citations
            and confidence >= self._min_confidence
        )
        return VerificationResult(
            passed=passed,
            supported=llm_supported,
            confidence=confidence,
            unsupported_claims=unsupported_claims,
            invalid_citations=invalid_citations,
            missing_citations=missing_citations,
            feedback=feedback,
            llm_result=llm_result,
        )
