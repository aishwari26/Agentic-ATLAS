"""add access_level column to documents

Revision ID: 0002_add_access_level
Revises: 0001_initial_schema
Create Date: 2026-12-24
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_add_access_level"
down_revision: str | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "documents",
        sa.Column(
            "access_level",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'internal'"),
        ),
    )
    op.create_check_constraint(
        "ck_documents_access_level",
        "documents",
        "access_level IN ('internal', 'restricted')",
    )
    op.create_index("ix_documents_access_level", "documents", ["access_level"])


def downgrade() -> None:
    op.drop_index("ix_documents_access_level", table_name="documents")
    op.drop_constraint("ck_documents_access_level", "documents", type_="check")
    op.drop_column("documents", "access_level")
