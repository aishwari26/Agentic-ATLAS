import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.logging import configure_logging
from app.core.security import hash_password
from app.db.models import (
    Approval,
    ApprovalActionType,
    ApprovalStatus,
    Reimbursement,
    ReimbursementStatus,
    RiskLevel,
    SystemServiceName,
    SystemServiceStatus,
    SystemStatus,
    Ticket,
    TicketCategory,
    TicketPriority,
    TicketStatus,
    User,
    UserRole,
)
from app.db.session import SessionLocal

logger = logging.getLogger(__name__)

_SEED_PENDING_REASON = "Seeded demo request: monitor replacement approval"
_SEED_EXECUTED_REASON = "Seeded demo approval for VPN issue ticket ACME-1001"


@dataclass(frozen=True)
class SeedUserSpec:
    email: str
    full_name: str
    role: UserRole
    department: str | None
    password: str


def seed_demo_users(db: Session) -> int:
    """Idempotently inserts Acme Corp demo accounts (employee, hr, admin)."""
    settings = get_settings()
    if not settings.SEED_EMPLOYEE_PASSWORD or not settings.SEED_ADMIN_PASSWORD:
        raise RuntimeError(
            "SEED_EMPLOYEE_PASSWORD and SEED_ADMIN_PASSWORD must be set in the environment."
        )
    hr_password = settings.SEED_HR_PASSWORD or settings.SEED_EMPLOYEE_PASSWORD

    specs: list[SeedUserSpec] = [
        SeedUserSpec(
            email="employee1@acme-demo.com",
            full_name="Aarav Mehta",
            role=UserRole.EMPLOYEE,
            department="engineering",
            password=settings.SEED_EMPLOYEE_PASSWORD,
        ),
        SeedUserSpec(
            email="employee2@acme-demo.com",
            full_name="Priya Nair",
            role=UserRole.EMPLOYEE,
            department="engineering",
            password=settings.SEED_EMPLOYEE_PASSWORD,
        ),
        SeedUserSpec(
            email="hr@acme-demo.com",
            full_name="Neha Kapoor",
            role=UserRole.HR,
            department="hr",
            password=hr_password,
        ),
        SeedUserSpec(
            email="admin@acme-demo.com",
            full_name="Atlas Admin",
            role=UserRole.ADMIN,
            department=None,
            password=settings.SEED_ADMIN_PASSWORD,
        ),
    ]

    created = 0
    for spec in specs:
        existing = db.scalar(select(User).where(User.email == spec.email))
        if existing is not None:
            continue
        db.add(
            User(
                email=spec.email,
                hashed_password=hash_password(spec.password),
                full_name=spec.full_name,
                role=spec.role,
                department=spec.department,
                is_active=True,
            )
        )
        created += 1

    db.commit()
    return created


def seed_demo_records(db: Session) -> dict[str, int]:
    """Idempotently populates mock system_status, reimbursements, approvals, and tickets."""
    now = datetime.now(timezone.utc)
    counts = {"system_status": 0, "reimbursements": 0, "approvals": 0, "tickets": 0}

    services = [
        (SystemServiceName.VPN, SystemServiceStatus.OPERATIONAL, "All regional gateways healthy."),
        (SystemServiceName.EMAIL, SystemServiceStatus.OPERATIONAL, "Inbound and outbound mail normal."),
        (SystemServiceName.SSO, SystemServiceStatus.DEGRADED, "Intermittent login delays under investigation."),
        (SystemServiceName.WIFI, SystemServiceStatus.OPERATIONAL, "Campus access points operating normally."),
    ]
    for svc_name, svc_status, msg in services:
        if db.scalar(select(SystemStatus).where(SystemStatus.service_name == svc_name)) is None:
            db.add(SystemStatus(service_name=svc_name, status=svc_status, message=msg))
            counts["system_status"] += 1

    emp1 = db.scalar(select(User).where(User.email == "employee1@acme-demo.com"))
    emp2 = db.scalar(select(User).where(User.email == "employee2@acme-demo.com"))
    admin = db.scalar(select(User).where(User.email == "admin@acme-demo.com"))

    if emp1 and emp2:
        claims = [
            ("CLM-1001", emp1.id, Decimal("4500.00"), ReimbursementStatus.PAID, now - timedelta(days=12), date.today() - timedelta(days=3)),
            ("CLM-1002", emp1.id, Decimal("2200.00"), ReimbursementStatus.UNDER_REVIEW, now - timedelta(days=4), date.today() + timedelta(days=5)),
            ("CLM-1003", emp2.id, Decimal("1850.00"), ReimbursementStatus.SUBMITTED, now - timedelta(days=2), None),
        ]
        for claim_id, uid, amt, status, submitted_at, pay_date in claims:
            if db.scalar(select(Reimbursement).where(Reimbursement.claim_id == claim_id)) is None:
                db.add(
                    Reimbursement(
                        claim_id=claim_id,
                        user_id=uid,
                        amount=amt,
                        currency="INR",
                        status=status,
                        submitted_at=submitted_at,
                        expected_payment_date=pay_date,
                    )
                )
                counts["reimbursements"] += 1

    if emp1 and admin:
        if db.scalar(select(Ticket).where(Ticket.ticket_number == "ACME-1001")) is None:
            exec_approval = db.scalar(select(Approval).where(Approval.reason == _SEED_EXECUTED_REASON))
            if exec_approval is None:
                exec_approval = Approval(
                    requested_by_user=emp1.id,
                    action_type=ApprovalActionType.CREATE_TICKET,
                    action_payload={
                        "summary": "VPN disconnects intermittently on macOS client",
                        "description": "GlobalProtect drops session every 10 minutes after OS update.",
                        "category": "vpn",
                        "priority": "medium",
                    },
                    risk_level=RiskLevel.MEDIUM,
                    reason=_SEED_EXECUTED_REASON,
                    status=ApprovalStatus.EXECUTED,
                    reviewed_by=admin.id,
                    review_note="Approved seeded demo ticket.",
                    reviewed_at=now - timedelta(days=1),
                    executed_at=now - timedelta(days=1),
                    result={"ticket_number": "ACME-1001", "status": "open"},
                )
                db.add(exec_approval)
                db.flush()
                counts["approvals"] += 1

            db.add(
                Ticket(
                    ticket_number="ACME-1001",
                    requester_id=emp1.id,
                    summary="VPN disconnects intermittently on macOS client",
                    description="GlobalProtect drops session every 10 minutes after OS update.",
                    category=TicketCategory.VPN,
                    priority=TicketPriority.MEDIUM,
                    status=TicketStatus.OPEN,
                    approval_id=exec_approval.id,
                )
            )
            counts["tickets"] += 1

        if db.scalar(select(Approval).where(Approval.reason == _SEED_PENDING_REASON)) is None:
            db.add(
                Approval(
                    requested_by_user=admin.id,
                    action_type=ApprovalActionType.CREATE_TICKET,
                    action_payload={
                        "summary": "Request external monitor replacement for docking station",
                        "description": "Display flickers over USB-C after waking from sleep.",
                        "category": "laptop",
                        "priority": "low",
                    },
                    risk_level=RiskLevel.LOW,
                    reason=_SEED_PENDING_REASON,
                    status=ApprovalStatus.PENDING,
                )
            )
            counts["approvals"] += 1

    db.commit()
    return counts


def main() -> None:
    settings = get_settings()
    configure_logging(settings.APP_ENV)
    with SessionLocal() as db:
        users_created = seed_demo_users(db)
        records_created = seed_demo_records(db)
    logger.info("Seed completed", extra={"users_created": users_created, **records_created})


if __name__ == "__main__":
    main()
