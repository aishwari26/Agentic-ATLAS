"""Phase 8 cost control: semantic cache columns on cache_entries & cache tier enum.

Revision ID: 0004_phase8_cost_control
Revises: 0003_security_events
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision: str = "0004_phase8_cost_control"
down_revision: str | None = "0003_security_events"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_cols = {col["name"] for col in inspector.get_columns("cache_entries")}
    existing_indexes = {idx["name"] for idx in inspector.get_indexes("cache_entries")}

    if "embedding" not in existing_cols:
        op.add_column("cache_entries", sa.Column("embedding", Vector(1536), nullable=True))
    if "route" not in existing_cols:
        op.add_column("cache_entries", sa.Column("route", sa.String(length=50), nullable=True))
    if "model_tier" not in existing_cols:
        op.add_column("cache_entries", sa.Column("model_tier", sa.String(length=20), nullable=True))
    if "access_scope" not in existing_cols:
        op.add_column(
            "cache_entries",
            sa.Column("access_scope", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        )

    if "ix_cache_entries_route" not in existing_indexes:
        op.create_index("ix_cache_entries_route", "cache_entries", ["route"], unique=False)

    if bind.dialect.name == "postgresql":
        with op.get_context().autocommit_block():
            op.execute("ALTER TYPE model_tier_used ADD VALUE IF NOT EXISTS 'cache'")


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_cols = {col["name"] for col in inspector.get_columns("cache_entries")}
    existing_indexes = {idx["name"] for idx in inspector.get_indexes("cache_entries")}

    if "ix_cache_entries_route" in existing_indexes:
        op.drop_index("ix_cache_entries_route", table_name="cache_entries")
    for col in ("access_scope", "model_tier", "route", "embedding"):
        if col in existing_cols:
            op.drop_column("cache_entries", col)
