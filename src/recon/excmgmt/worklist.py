# src/recon/excmgmt/worklist.py
"""The exception list as a desk works it: filter, search by reference, order, and the
payment each row is about. Read-only.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import StrEnum
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import ColumnElement, Date, String, and_, case, cast, func, or_, select
from sqlalchemy.orm import Session

from recon.domain.enums import ExceptionCategory, ExceptionSeverity, ExceptionStatus
from recon.excmgmt.actions import ACTIONABLE_STATUSES
from recon.persistence.models import NormalisedTransaction, ReconException

UUID_PATTERN = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_SOON = timedelta(hours=4)
_TODAY = timedelta(hours=24)
_MAX_SEARCH_HITS = 200


class SlaBucket(StrEnum):
    """Where an open exception stands against its deadline. The four do not overlap."""

    OVERDUE = "overdue"
    NEXT_4H = "next_4h"
    NEXT_24H = "next_24h"
    LATER = "later"


class SortOrder(StrEnum):
    DEADLINE = "deadline"
    VALUE = "value"
    NEWEST = "newest"


class ExceptionFilters(BaseModel):
    """Query parameters shared by the list and its CSV export, so both show the same rows."""

    model_config = ConfigDict(extra="ignore")

    status: ExceptionStatus | None = None
    open_only: bool = Field(default=False, description="Leave out resolved and written off.")
    severity: ExceptionSeverity | None = None
    category: ExceptionCategory | None = None
    bank_code: str | None = Field(default=None, max_length=20)
    tier: int | None = Field(default=None, ge=1, le=4)
    assigned_to: str | None = Field(default=None, max_length=100)
    date_from: date | None = Field(default=None, description="Created on or after.")
    date_to: date | None = Field(default=None, description="Created on or before.")
    sla: SlaBucket | None = Field(
        default=None, description="Where an open exception stands against its deadline."
    )
    q: Annotated[
        str | None,
        StringConstraints(strip_whitespace=True, max_length=64),
        Field(description="Part of a payment reference, or the start of an exception id."),
    ] = None
    sort: SortOrder = SortOrder.DEADLINE


class ExceptionListQuery(ExceptionFilters):
    limit: int = Field(default=50, ge=1, le=200)
    offset: int = Field(default=0, ge=0)


def is_open() -> ColumnElement[bool]:
    return ReconException.status.in_(ACTIONABLE_STATUSES)


def bucket_condition(bucket: SlaBucket, now: datetime) -> ColumnElement[bool]:
    deadline = ReconException.sla_deadline
    return and_(
        is_open(),
        {
            SlaBucket.OVERDUE: deadline < now,
            SlaBucket.NEXT_4H: deadline.between(now, now + _SOON),
            SlaBucket.NEXT_24H: and_(deadline > now + _SOON, deadline <= now + _TODAY),
            SlaBucket.LATER: deadline > now + _TODAY,
        }[bucket],
    )


def _like(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _matches_search(session: Session, text: str) -> ColumnElement[bool]:
    """The exception itself, or any exception about a payment whose reference contains it."""
    pattern = _like(text.upper())
    transaction_ids = session.scalars(
        select(NormalisedTransaction.id)
        .where(
            or_(
                NormalisedTransaction.normalised_reference.like(pattern, escape="\\"),
                func.upper(NormalisedTransaction.txn_id).like(pattern, escape="\\"),
            )
        )
        .limit(_MAX_SEARCH_HITS)
    ).all()
    by_id = cast(ReconException.id, String).like(_like(text.lower())[1:], escape="\\")
    if not transaction_ids:
        return by_id
    alternatives = "|".join(str(i) for i in transaction_ids)
    return or_(by_id, cast(ReconException.affected_records, String).op("~")(alternatives))


def conditions(
    session: Session, filters: ExceptionFilters, now: datetime
) -> list[ColumnElement[bool]]:
    created_day = cast(ReconException.created_at, Date)
    out: list[ColumnElement[bool]] = []
    for column, value in (
        (ReconException.status, filters.status and filters.status.value),
        (ReconException.severity, filters.severity and filters.severity.value),
        (ReconException.category, filters.category and filters.category.value),
        (ReconException.bank_code, filters.bank_code),
        (ReconException.assigned_tier, filters.tier),
        (ReconException.assigned_to, filters.assigned_to),
    ):
        if value is not None:
            out.append(column == value)
    if filters.open_only:
        out.append(is_open())
    if filters.date_from is not None:
        out.append(created_day >= filters.date_from)
    if filters.date_to is not None:
        out.append(created_day <= filters.date_to)
    if filters.sla is not None:
        out.append(bucket_condition(filters.sla, now))
    if filters.q:
        out.append(_matches_search(session, filters.q))
    return out


def ordering(sort: SortOrder) -> Sequence[ColumnElement[Any]]:
    """Always ends with the id, so a page boundary never repeats or skips a row."""
    first: dict[SortOrder, ColumnElement[Any]] = {
        SortOrder.DEADLINE: ReconException.sla_deadline.asc(),
        SortOrder.VALUE: ReconException.financial_impact_inr_minor.desc().nulls_last(),
        SortOrder.NEWEST: ReconException.created_at.desc(),
    }
    return (first[sort], ReconException.id.asc())


@dataclass(frozen=True, slots=True)
class OpenPosition:
    """What is still open: how many per deadline bucket, and what it is worth."""

    counts: dict[SlaBucket, int]
    value_inr_minor: int


def open_position(session: Session, now: datetime) -> OpenPosition:
    row = session.execute(
        select(
            func.coalesce(func.sum(ReconException.financial_impact_inr_minor), 0),
            *(func.count(case((bucket_condition(b, now), 1))) for b in SlaBucket),
        ).where(is_open())
    ).one()
    return OpenPosition(dict(zip(SlaBucket, row[1:], strict=True)), int(row[0]))


@dataclass(frozen=True, slots=True)
class Payment:
    reference: str | None
    counterparty: str | None


def record_ids(row: ReconException) -> list[uuid.UUID]:
    """Every id the exception points at. Match ids are among them; they find no payment."""
    return [uuid.UUID(m) for m in UUID_PATTERN.findall(json.dumps(row.affected_records))]


def payments(session: Session, rows: Iterable[ReconException]) -> dict[uuid.UUID, Payment]:
    """The payment each exception is about, preferring the ledger's own record of it."""
    wanted = {row.id: record_ids(row) for row in rows}
    every_id = {i for ids in wanted.values() for i in ids}
    if not every_id:
        return {}
    found = {
        r.id: r
        for r in session.execute(
            select(
                NormalisedTransaction.id,
                NormalisedTransaction.source,
                NormalisedTransaction.normalised_reference,
                NormalisedTransaction.txn_id,
                NormalisedTransaction.counterparty_name,
            ).where(NormalisedTransaction.id.in_(every_id))
        )
    }
    out: dict[uuid.UUID, Payment] = {}
    for exception_id, ids in wanted.items():
        records = sorted(
            (found[i] for i in ids if i in found), key=lambda r: (r.source != "INTERNAL", r.txn_id)
        )
        if records:
            named = next((r.counterparty_name for r in records if r.counterparty_name), None)
            first = records[0]
            out[exception_id] = Payment(first.normalised_reference or first.txn_id, named)
    return out
