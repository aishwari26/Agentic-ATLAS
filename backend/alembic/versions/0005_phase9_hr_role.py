"""Add hr value to user_role enum for Phase 9 demo account.

Revision ID: 0005_phase9_hr_role
Revises: 0004_phase8_cost_control
"""
from alembic import op

revision = "0005_phase9_hr_role"
down_revision = "0004_phase8_cost_control"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE user_role ADD VALUE IF NOT EXISTS 'hr'")


def downgrade() -> None:
    # PostgreSQL does not support dropping enum values safely in place.
    pass
