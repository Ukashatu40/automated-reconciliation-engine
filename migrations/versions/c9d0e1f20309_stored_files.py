"""a copy of uploaded files in the database, for hosts without a lasting disk

Revision ID: c9d0e1f20309
Revises: b8c9d0e1f208
Create Date: 2026-12-18 09:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c9d0e1f20309"
down_revision: str | None = "b8c9d0e1f208"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "stored_files",
        sa.Column(
            "ingestion_file_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("ingestion_files.id"),
            primary_key=True,
        ),
        sa.Column("content_gzip", sa.LargeBinary(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("stored_files")
