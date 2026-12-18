"""monthly partitions for 2027

Revision ID: b8c9d0e1f208
Revises: a7b8c9d0e107
Create Date: 2026-12-17 09:00:00.000000

The first migrations created partitions to December 2026; later rows would all have landed in
the DEFAULT partition. PostgreSQL refuses to add a partition while DEFAULT holds rows that
belong in it, so any such rows are lifted out first and put back afterwards, when they route to
their month.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "b8c9d0e1f208"
down_revision: str | None = "a7b8c9d0e107"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES = {"raw_transactions": "ingested_on", "normalised_transactions": "txn_date"}
_MONTHS = [(f"2027-{m:02d}-01", f"2027-{m + 1:02d}-01") for m in range(1, 12)]
_MONTHS.append(("2027-12-01", "2028-01-01"))
_IN_2027 = "{column} >= '2027-01-01' AND {column} < '2028-01-01'"


def upgrade() -> None:
    for table, column in _TABLES.items():
        condition = _IN_2027.format(column=column)
        op.execute(
            f"CREATE TEMP TABLE moved ON COMMIT DROP AS "
            f"SELECT * FROM {table}_default WHERE {condition}"
        )
        op.execute(f"DELETE FROM {table}_default WHERE {condition}")
        for lower, upper in _MONTHS:
            op.execute(
                f"CREATE TABLE {table}_{lower[:7].replace('-', '_')} PARTITION OF {table} "
                f"FOR VALUES FROM ('{lower}') TO ('{upper}')"
            )
        op.execute(f"INSERT INTO {table} SELECT * FROM moved")
        op.execute("DROP TABLE moved")


def downgrade() -> None:
    for table in _TABLES:
        for lower, _upper in _MONTHS:
            month = f"{table}_{lower[:7].replace('-', '_')}"
            op.execute(f"ALTER TABLE {table} DETACH PARTITION {month}")
            op.execute(f"INSERT INTO {table} SELECT * FROM {month}")  # falls back to DEFAULT
            op.execute(f"DROP TABLE {month}")
