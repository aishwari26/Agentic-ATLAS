"""Create security_events table for Phase 6 security & governance auditing."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003_security_events"
down_revision: str | None = "0002_add_access_level"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "security_events",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column(
            "timestamp",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "trace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("traces.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("event_type", sa.String(length=20), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("route", sa.String(length=50), nullable=True),
        sa.Column("rule_id", sa.String(length=100), nullable=True),
        sa.Column("detector", sa.String(length=64), nullable=True),
        sa.Column(
            "action_taken",
            sa.String(length=32),
            server_default=sa.text("'blocked'"),
            nullable=False,
        ),
        sa.Column(
            "detail",
            sa.String(length=500),
            server_default=sa.text("''"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "event_type IN ('pii', 'injection', 'rbac', 'policy')",
            name="ck_security_events_type",
        ),
        sa.CheckConstraint(
            "severity IN ('low', 'medium', 'high')",
            name="ck_security_events_severity",
        ),
    )
    op.create_index("ix_security_events_timestamp", "security_events", ["timestamp"])
    op.create_index("ix_security_events_trace_id", "security_events", ["trace_id"])
    op.create_index("ix_security_events_event_type", "security_events", ["event_type"])
    op.create_index("ix_security_events_severity", "security_events", ["severity"])


def downgrade() -> None:
    op.drop_index("ix_security_events_severity", table_name="security_events")
    op.drop_index("ix_security_events_event_type", table_name="security_events")
    op.drop_index("ix_security_events_trace_id", table_name="security_events")
    op.drop_index("ix_security_events_timestamp", table_name="security_events")
    op.drop_table("security_events")
