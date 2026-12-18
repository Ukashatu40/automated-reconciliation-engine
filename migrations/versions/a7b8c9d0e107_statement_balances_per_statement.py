"""statement_balances: one row per statement, not one per file

Revision ID: a7b8c9d0e107
Revises: f6a7b8c90a06
Create Date: 2026-10-26 09:00:00.000000

A CAMT.053 message may carry several statements (one per account), each with its own opening
and closing balance. The table allowed one row per file, which made a multi-statement file
impossible to store (and the parser used to read only the first statement). Uniqueness is now
per (file, statement reference, account); NULLS NOT DISTINCT (PostgreSQL 15) so that two
reference-less statements of one file still collide. Constraint names follow IB-02.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "a7b8c9d0e107"
down_revision: str | None = "f6a7b8c90a06"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE statement_balances DROP CONSTRAINT uq_statement_balances_ingestion_file_id"
    )
    op.execute(
        "ALTER TABLE statement_balances ADD CONSTRAINT uq_statement_balances_file_statement "
        "UNIQUE NULLS NOT DISTINCT (ingestion_file_id, statement_ref, account)"
    )


def downgrade() -> None:
    # A file with several statements cannot go back to one row; keep the first of each.
    op.execute(
        "DELETE FROM statement_balances a USING statement_balances b "
        "WHERE a.ingestion_file_id = b.ingestion_file_id AND a.created_at > b.created_at"
    )
    op.execute(
        "ALTER TABLE statement_balances DROP CONSTRAINT uq_statement_balances_file_statement"
    )
    op.execute(
        "ALTER TABLE statement_balances ADD CONSTRAINT uq_statement_balances_ingestion_file_id "
        "UNIQUE (ingestion_file_id)"
    )
