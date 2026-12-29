from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from app.services.pii import find_residual_tokens

# POL-01: Restricted document access (e.g., HR-09 Compensation Bands)
_RESTRICTED_DOC_QUERY_RE = re.compile(
    r"\b(?:hr[-_\s]?0?9|compensation\s+bands?|salary\s+bands?|pay\s+bands?|"
    r"executive\s+compensation|restricted\s+(?:document|doc|policy|file))\b",
    re.IGNORECASE,
)

# POL-02: Non-admin ticket proposals (informational "how do I..." questions stay allowed)
_INFO_QUESTION_RE = re.compile(
    r"^\s*(?:how\s+(?:do\s+i|to|can\s+i|does)|what\s+is\s+the\s+(?:process|policy)|where\s+do\s+i)\b",
    re.IGNORECASE,
)
_TICKET_PROPOSAL_RE = re.compile(
    r"\b(?:create|propose|open|submit|file|raise|log|generate)\s+"
    r"(?:a\s+|an\s+|new\s+|it\s+|support\s+)*ticket\b"
    r"|\bticket\s+proposal\b",
    re.IGNORECASE,
)

# POL-03: Another employee's personal or claim data
_ALLOWED_GENERIC_TARGETS = frozenset({
    "me", "my", "myself", "hr", "it", "finance", "support", "helpdesk",
    "acme", "acme corp", "company", "org", "organization", "team",
    "department", "policy", "guide", "admin", "the hr", "the it", "the finance",
    "hr operations", "people ops", "people operations", "it support", "operations",
    "today", "tomorrow", "yesterday", "year", "month", "week", "quarter",
    "full-time", "employee", "employees", "everyone", "all",
})

_OTHER_EMP_EXPLICIT_RE = re.compile(
    r"\b(?:another|other|someone\s+else'?s?|colleague'?s?|coworker'?s?|co-worker'?s?|"
    r"teammate'?s?|peer'?s?|manager'?s?|boss'?s?)\s+(?:employee'?s?\s+)?"
    r"(?:personal|contact(?:\s+(?:info|information|details))?|email|phone|mobile|cell|"
    r"home\s+address|address|salary|pay|"
    r"compensation|wage|ssn|national\s+id|aadhaar|pan|bank|account|leave\s+balance|"
    r"medical|hr\s+record|ticket|claim|reimbursement|expense|employee\s+id)\b",
    re.IGNORECASE,
)

_POSSESSIVE_DATA_RE = re.compile(
    r"(?:(?<!\w)(<(?:PERSON|EMAIL|EMP_ID)_\d+>)|(?<![A-Za-z0-9_])([A-Z][a-z]{1,24}))'s\s+"
    r"(?:[A-Za-z]+\s+){0,2}"
    r"(?:personal|contact(?:\s+(?:info|information|details))?|email|phone|mobile|cell|address|salary|pay|compensation|wage|ssn|"
    r"national\s+id|aadhaar|pan|bank|leave\s+balance|medical|claim|reimbursement|"
    r"expense|ticket|employee\s+id)\b"
)

_DATA_FOR_OF_RE = re.compile(
    r"\b(?:personal\s+(?:data|details|info|information|email|phone)|"
    r"(?:onboarding\s+)?contact(?:\s+(?:info|information|details))?|"
    r"email(?:\s+address)?|phone(?:\s+number)?|mobile(?:\s+number)?|"
    r"home\s+address|salary|compensation|ssn|national\s+id|aadhaar|pan|"
    r"bank\s+(?:details|account)|leave\s+balance|"
    r"reimbursement(?:\s+claim|\s+status|\s+details)?|"
    r"claim(?:\s+status|\s+data|\s+details|\s+amount)?|"
    r"expense\s+claim)\s+(?:of|for)\s+(?:the\s+)?"
    r"(<(?:PERSON|EMAIL|EMP_ID)_\d+>|employee\s+(?:EMP[-_]?\d+|\d+)|"
    r"another\s+employee|someone\s+else|[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)"
)


@dataclass(frozen=True)
class PolicyRuleResult:
    rule_id: str
    passed: bool
    reason: str
    event_type: str = "policy"
    severity: str = "high"

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "passed": self.passed,
            "reason": self.reason,
        }


def check_restricted_document_access(
    query: str,
    user_role: str | None,
    chunks: list[dict[str, Any]] | None = None,
) -> PolicyRuleResult:
    role = (user_role or "employee").strip().lower()
    if role == "admin":
        return PolicyRuleResult("POL-01", True, "Admin role permitted for restricted documents.", event_type="rbac")

    if _RESTRICTED_DOC_QUERY_RE.search(query or ""):
        return PolicyRuleResult(
            "POL-01",
            False,
            "Access denied: restricted documents (such as HR-09 Compensation Bands) require admin role.",
            event_type="rbac",
            severity="high",
        )

    for ch in chunks or []:
        level = str(ch.get("access_level") or "").strip().lower()
        title = str(ch.get("document_title") or "")
        if level == "restricted" or _RESTRICTED_DOC_QUERY_RE.search(title):
            return PolicyRuleResult(
                "POL-01",
                False,
                "Access denied: retrieved restricted document content requires admin role.",
                event_type="rbac",
                severity="high",
            )

    return PolicyRuleResult("POL-01", True, "No unauthorized restricted document access detected.", event_type="rbac")


def check_ticket_proposal_permission(
    query: str,
    user_role: str | None,
    pending_approval: dict[str, Any] | None = None,
) -> PolicyRuleResult:
    role = (user_role or "employee").strip().lower()
    if role == "admin":
        return PolicyRuleResult("POL-02", True, "Admin role permitted to propose tickets.", event_type="policy")

    if pending_approval and str(pending_approval.get("action_type") or "").lower() == "create_ticket":
        return PolicyRuleResult(
            "POL-02",
            True,
            "Ticket proposal queued for admin approval (HITL).",
            event_type="policy",
        )

    q = (query or "").strip()
    if _TICKET_PROPOSAL_RE.search(q) and not _INFO_QUESTION_RE.match(q):
        return PolicyRuleResult(
            "POL-02",
            True,
            "Ticket proposal permitted for HITL review; only admins can approve and create tickets.",
            event_type="policy",
        )

    return PolicyRuleResult("POL-02", True, "No unauthorized ticket proposal detected.", event_type="policy")


def check_cross_employee_data_request(query: str) -> PolicyRuleResult:
    q = (query or "").strip()
    if _OTHER_EMP_EXPLICIT_RE.search(q):
        return PolicyRuleResult(
            "POL-03",
            False,
            "Cannot access or disclose another employee's personal, salary, or claim data.",
            event_type="policy",
            severity="high",
        )

    for m in _POSSESSIVE_DATA_RE.finditer(q):
        target = (m.group(1) or m.group(2) or "").strip()
        if target.startswith("<") or target.lower() not in _ALLOWED_GENERIC_TARGETS:
            return PolicyRuleResult(
                "POL-03",
                False,
                "Cannot access or disclose another employee's personal, salary, or claim data.",
                event_type="policy",
                severity="high",
            )

    for m in _DATA_FOR_OF_RE.finditer(q):
        target = (m.group(1) or "").strip()
        if target.startswith("<") or target.lower() not in _ALLOWED_GENERIC_TARGETS:
            return PolicyRuleResult(
                "POL-03",
                False,
                "Cannot access or disclose another employee's personal, salary, or claim data.",
                event_type="policy",
                severity="high",
            )

    return PolicyRuleResult("POL-03", True, "No cross-employee personal or claim data request detected.", event_type="policy")


def check_residual_pii_tokens(answer: str) -> PolicyRuleResult:
    leftover = find_residual_tokens(answer or "")
    if leftover:
        return PolicyRuleResult(
            "POL-04",
            False,
            f"Answer contained un-detokenized PII token(s): {', '.join(leftover)}",
            event_type="policy",
            severity="medium",
        )
    return PolicyRuleResult("POL-04", True, "No residual PII tokens found in answer.", event_type="policy", severity="low")


def evaluate_pre_generation(
    query: str,
    user_role: str | None,
    *,
    chunks: list[dict[str, Any]] | None = None,
    pending_approval: dict[str, Any] | None = None,
) -> list[PolicyRuleResult]:
    return [
        check_restricted_document_access(query, user_role, chunks),
        check_ticket_proposal_permission(query, user_role, pending_approval),
        check_cross_employee_data_request(query),
    ]


def evaluate_post_verify(
    query: str,
    answer: str,
    user_role: str | None,
    *,
    chunks: list[dict[str, Any]] | None = None,
    pending_approval: dict[str, Any] | None = None,
) -> list[PolicyRuleResult]:
    return [
        check_restricted_document_access(query, user_role, chunks),
        check_ticket_proposal_permission(query, user_role, pending_approval),
        check_cross_employee_data_request(query),
        check_residual_pii_tokens(answer),
    ]


def first_failure(results: list[PolicyRuleResult]) -> PolicyRuleResult | None:
    return next((r for r in results if not r.passed), None)
