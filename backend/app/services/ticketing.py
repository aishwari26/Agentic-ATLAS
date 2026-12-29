from __future__ import annotations

import re
from typing import Any
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.db.models import (
    Ticket,
    TicketCategory,
    TicketPriority,
    TicketStatus,
    User,
)

_TICKET_NUM_RE = re.compile(r"^ACME-(\d+)$", re.IGNORECASE)
_ADVISORY_LOCK_KEY = 9001001


def coerce_ticket_category(value: str | None) -> TicketCategory:
    raw = (value or "other").strip().lower()
    try:
        return TicketCategory(raw)
    except ValueError:
        return TicketCategory.OTHER


def coerce_ticket_priority(value: str | None) -> TicketPriority:
    raw = (value or "medium").strip().lower()
    try:
        return TicketPriority(raw)
    except ValueError:
        return TicketPriority.MEDIUM


def infer_ticket_fields(query: str) -> dict[str, Any]:
    """Deterministically infer ticket metadata from an IT request prompt."""
    q = (query or "").strip()
    low = q.lower()

    if any(k in low for k in ("vpn", "globalprotect", "anyconnect", "tunnel")):
        category = TicketCategory.VPN.value
    elif any(k in low for k in ("password", "mfa", "otp", "login", "locked out", "reset")):
        category = TicketCategory.PASSWORD.value
    elif any(k in low for k in ("laptop", "macbook", "keyboard", "screen", "battery", "charger", "hardware")):
        category = TicketCategory.LAPTOP.value
    elif any(k in low for k in ("software", "license", "install", "docker", "vscode", "slack", "zoom")):
        category = TicketCategory.SOFTWARE.value
    elif any(k in low for k in ("access", "permission", "repo", "role", "jira", "github", "sso")):
        category = TicketCategory.ACCESS.value
    else:
        category = TicketCategory.OTHER.value

    if any(k in low for k in ("urgent", "critical", "outage", "blocker", "cannot work", "down", "p1", "high priority")):
        priority = TicketPriority.HIGH.value
    elif any(k in low for k in ("low priority", "whenever", "minor", "no rush")):
        priority = TicketPriority.LOW.value
    else:
        priority = TicketPriority.MEDIUM.value

    summary = re.sub(r"\s+", " ", q).strip()[:240] or "IT Support Ticket Request"
    return {
        "summary": summary,
        "description": q or summary,
        "category": category,
        "priority": priority,
    }


def _next_ticket_number(db: Session) -> str:
    bind = db.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _ADVISORY_LOCK_KEY})

    existing = db.scalars(select(Ticket.ticket_number)).all()
    max_num = 1000
    for code in existing:
        match = _TICKET_NUM_RE.match((code or "").strip())
        if match:
            max_num = max(max_num, int(match.group(1)))
    return f"ACME-{max_num + 1}"


def create_ticket_from_approval(
    db: Session,
    *,
    approval_id: UUID,
    requester_id: UUID,
    payload: dict[str, Any],
) -> Ticket:
    """Create a mock ACME-xxxx ticket linked 1:1 to an approved Approval record."""
    existing = db.scalar(select(Ticket).where(Ticket.approval_id == approval_id))
    if existing is not None:
        return existing

    summary = str(payload.get("summary") or "IT Support Request").strip()[:255]
    description = str(payload.get("description") or summary).strip()
    if not summary:
        raise ValueError("Ticket summary must not be blank.")

    ticket = Ticket(
        ticket_number=_next_ticket_number(db),
        requester_id=requester_id,
        summary=summary,
        description=description,
        category=coerce_ticket_category(str(payload.get("category") or "other")),
        priority=coerce_ticket_priority(str(payload.get("priority") or "medium")),
        status=TicketStatus.OPEN,
        approval_id=approval_id,
    )
    db.add(ticket)
    db.flush()
    return ticket


def list_tickets(
    db: Session,
    *,
    requester_id: UUID | None = None,
    limit: int = 100,
) -> list[Ticket]:
    stmt = select(Ticket).order_by(Ticket.created_at.desc()).limit(limit)
    if requester_id is not None:
        stmt = stmt.where(Ticket.requester_id == requester_id)
    return list(db.scalars(stmt).all())


def serialize_tickets(db: Session, rows: list[Ticket]) -> list[dict[str, Any]]:
    user_ids = {r.requester_id for r in rows}
    email_map: dict[UUID, str] = {}
    if user_ids:
        for uid, email in db.execute(select(User.id, User.email).where(User.id.in_(user_ids))).all():
            email_map[uid] = email
    return [
        {
            "id": r.id,
            "ticket_number": r.ticket_number,
            "requester_id": r.requester_id,
            "requester_email": email_map.get(r.requester_id),
            "summary": r.summary,
            "description": r.description,
            "category": r.category.value if hasattr(r.category, "value") else str(r.category),
            "priority": r.priority.value if hasattr(r.priority, "value") else str(r.priority),
            "status": r.status.value if hasattr(r.status, "value") else str(r.status),
            "approval_id": r.approval_id,
            "created_at": r.created_at,
        }
        for r in rows
    ]


def _clean_ticket_summary(raw_text: str, max_len: int = 120) -> str:
    """Strip polite/action filler phrasing while preserving technical acronyms."""
    import re as _re_clean

    text = _re_clean.sub(r"\s+", " ", (raw_text or "")).strip()
    if not text:
        return "IT support request"
    original = text

    lead_re = _re_clean.compile(
        r"^(?:(?:hi|hello|hey)(?:\s+atlas)?[,!\s]+)?(?:please\s+|kindly\s+)?"
        r"(?:(?:can|could|would|will)\s+you\s+(?:please\s+)?)?"
        r"(?:(?:i\s+(?:want|would\s+like|need)\s+(?:you\s+)?to|help\s+me(?:\s+to)?)\s+)?"
        r"(?:create|propose|open|submit|file|raise|log|generate)\s+"
        r"(?:(?:a|an|the|new)\s+)*(?:(?:it|support|helpdesk|service)\s+)*ticket\s*"
        r"(?:for|about|regarding|on|saying|stating|that|because|with|:|-|\u2014)?\s*"
        r"(?:the\s+issue\s+(?:that|of|with)\s+)?",
        _re_clean.IGNORECASE,
    )
    need_re = _re_clean.compile(
        r"^(?:(?:hi|hello|hey)(?:\s+atlas)?[,!\s]+)?(?:please\s+|kindly\s+)?"
        r"i\s+(?:need|want|would\s+like)\s+(?:(?:a|an|the|new)\s+)*(?:(?:it|support|helpdesk|service)\s+)*ticket\s*"
        r"(?:for|about|regarding|on|saying|stating|that|because|with|:|-|\u2014)?\s*",
        _re_clean.IGNORECASE,
    )
    cleaned = lead_re.sub("", text, count=1).strip()
    if cleaned == text:
        cleaned = need_re.sub("", text, count=1).strip()

    if cleaned != text:
        cleaned = _re_clean.sub(r"^my\s+", "", cleaned, count=1, flags=_re_clean.IGNORECASE).strip()
    cleaned = _re_clean.sub(
        r"(?:[,.\s]*(?:please|thanks|thank\s+you))?\s*[?.!]+$",
        "",
        cleaned,
        flags=_re_clean.IGNORECASE,
    ).strip()
    cleaned = _re_clean.sub(
        r"[,;\s]+(?:please|thanks|thank\s+you)$",
        "",
        cleaned,
        flags=_re_clean.IGNORECASE,
    ).strip()

    if len(cleaned) < 3:
        cleaned = _re_clean.sub(r"[?.!]+$", "", original).strip() or "IT support request"

    cleaned = cleaned[0].upper() + cleaned[1:]
    if len(cleaned) > max_len:
        cleaned = cleaned[: max_len - 3].rstrip() + "..."
    return cleaned


_ORIG_INFER_TICKET_FIELDS = infer_ticket_fields


def infer_ticket_fields(*args, **kwargs):
    result = dict(_ORIG_INFER_TICKET_FIELDS(*args, **kwargs))
    raw_query = str(args[0] if args else kwargs.get("query") or kwargs.get("text") or "")
    raw_summary = str(result.get("summary") or raw_query)
    cleaned_query = _clean_ticket_summary(raw_query) if raw_query else ""
    cleaned_summary = _clean_ticket_summary(raw_summary)
    if (
        raw_query
        and raw_summary.lower().startswith(("please", "can ", "could ", "create ", "open ", "submit ", "file ", "raise ", "i need"))
        and len(cleaned_summary) < len(cleaned_query)
    ):
        result["summary"] = cleaned_query
    else:
        result["summary"] = cleaned_summary
    return result
