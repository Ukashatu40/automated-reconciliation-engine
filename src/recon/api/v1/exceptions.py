# src/recon/api/v1/exceptions.py
"""Exception endpoints. Resolve authority is tier-based (DD-14): ANALYST
may resolve tiers 1-2; tiers 3-4 and every write-off need ADMIN."""

from __future__ import annotations

import csv
import io
import re
import uuid
from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from recon.api.auth import Principal, require_admin, require_analyst, require_viewer
from recon.api.deps import NowDep, SessionDep
from recon.api.v1.schemas.responses import (
    AssignRequest,
    BulkAssignOut,
    BulkAssignRequest,
    ExceptionContext,
    ExceptionDetail,
    ExceptionEventOut,
    ExceptionListRow,
    ExceptionOut,
    MatchResultOut,
    OverrideRequest,
    Page,
    RefusedOut,
    ReopenRequest,
    ResolveRequest,
    SlaScanOut,
    TransactionOut,
)
from recon.audit.chains import EXCEPTIONS_CHAIN
from recon.audit.logger import AuditLogger
from recon.domain.enums import (
    AuditActionType,
)
from recon.excmgmt.actions import (
    ACTIONABLE_STATUSES,
    ExceptionActionError,
    ExceptionActions,
    ExceptionClosedError,
    ExceptionNotFoundError,
    InsufficientRoleError,
)
from recon.excmgmt.queues import is_queue, queue_for_tier
from recon.excmgmt.sla import SlaScanner
from recon.excmgmt.worklist import (
    ExceptionFilters,
    ExceptionListQuery,
    conditions,
    ordering,
    payments,
    record_ids,
)
from recon.persistence.models import (
    ExceptionEvent,
    MatchResult,
    NormalisedTransaction,
    ReconException,
)

router = APIRouter(prefix="/api/v1/exceptions", tags=["exceptions"])

_EXPORT_LIMIT = 50_000
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _safe(value: object) -> str:
    """A CSV cell, neutralised if it would be read as a spreadsheet formula."""
    text = "" if value is None else str(value)
    return "'" + text if text.startswith(_FORMULA_PREFIXES) else text


@router.get("", response_model=Page[ExceptionListRow], dependencies=[Depends(require_viewer)])
def list_exceptions(
    session: SessionDep, now: NowDep, query: Annotated[ExceptionListQuery, Query()]
) -> Page[ExceptionListRow]:
    """The work list. Ordered by deadline unless asked otherwise, each row with the payment
    it is about."""
    filters = conditions(session, query, now)
    total = session.scalar(select(func.count()).select_from(ReconException).where(*filters)) or 0
    rows = session.scalars(
        select(ReconException)
        .where(*filters)
        .order_by(*ordering(query.sort))
        .limit(query.limit)
        .offset(query.offset)
    ).all()
    about = payments(session, rows)
    return Page(
        items=[
            ExceptionListRow(
                **ExceptionOut.model_validate(r).model_dump(),
                reference=about[r.id].reference if r.id in about else None,
                counterparty_name=about[r.id].counterparty if r.id in about else None,
            )
            for r in rows
        ],
        total=total,
        limit=query.limit,
        offset=query.offset,
    )


@router.get("/export", dependencies=[Depends(require_viewer)])
def export_exceptions(
    session: SessionDep, now: NowDep, query: Annotated[ExceptionFilters, Query()]
) -> Response:
    """The exception list as CSV (at most 50,000 rows), for audit tools and spreadsheets."""
    rows = session.scalars(
        select(ReconException)
        .where(*conditions(session, query, now))
        .order_by(*ordering(query.sort))
        .limit(_EXPORT_LIMIT)
    ).all()
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(
        [
            "id",
            "category",
            "severity",
            "status",
            "tier",
            "assigned_to",
            "bank_code",
            "run_id",
            "amount",
            "currency",
            "amount_inr_minor",
            "created_at",
            "sla_deadline",
            "sla_breached_at",
            "resolved_at",
            "resolved_by",
            "rationale",
        ]
    )
    for r in rows:
        writer.writerow(
            [
                _safe(v)
                for v in (
                    r.id,
                    r.category,
                    r.severity,
                    r.status,
                    r.assigned_tier,
                    r.assigned_to,
                    r.bank_code,
                    r.run_id,
                    r.financial_impact_amount,
                    r.financial_impact_currency,
                    r.financial_impact_inr_minor,
                    r.created_at.isoformat(),
                    r.sla_deadline.isoformat(),
                    r.sla_breached_at.isoformat() if r.sla_breached_at else None,
                    r.resolved_at.isoformat() if r.resolved_at else None,
                    r.resolved_by,
                    r.rationale,
                )
            ]
        )
    return Response(
        out.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="exceptions.csv"'},
    )


@router.get(
    "/{exception_id}", response_model=ExceptionDetail, dependencies=[Depends(require_viewer)]
)
def get_exception(exception_id: uuid.UUID, session: SessionDep) -> ExceptionDetail:
    row = session.get(ReconException, exception_id)
    if row is None:
        raise HTTPException(status_code=404, detail="exception not found")
    events = session.scalars(
        select(ExceptionEvent)
        .where(ExceptionEvent.exception_id == exception_id)
        .order_by(ExceptionEvent.occurred_at, ExceptionEvent.id)
    ).all()
    return ExceptionDetail(
        **ExceptionOut.model_validate(row).model_dump(),
        events=[ExceptionEventOut.model_validate(e) for e in events],
    )


_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_CONTEXT_LIMIT = 50


@router.get(
    "/{exception_id}/context",
    response_model=ExceptionContext,
    dependencies=[Depends(require_viewer)],
)
def get_exception_context(exception_id: uuid.UUID, session: SessionDep) -> ExceptionContext:
    """The transactions an exception refers to and the matches proposed for them."""
    row = session.get(ReconException, exception_id)
    if row is None:
        raise HTTPException(status_code=404, detail="exception not found")
    ids = sorted(set(record_ids(row)))
    if not ids:
        return ExceptionContext(transactions=[], matches=[])
    transactions = session.scalars(
        select(NormalisedTransaction)
        .where(NormalisedTransaction.id.in_(ids))
        .order_by(NormalisedTransaction.source, NormalisedTransaction.source_line_no)
        .limit(_CONTEXT_LIMIT)
    ).all()
    txn_ids = [t.id for t in transactions]
    matches = session.scalars(
        select(MatchResult)
        .where(
            or_(
                MatchResult.id.in_(ids),
                MatchResult.internal_transaction_id.in_(txn_ids),
                MatchResult.external_transaction_id.in_(txn_ids),
            )
        )
        .order_by(MatchResult.created_at.desc())
        .limit(_CONTEXT_LIMIT)
    ).all()
    return ExceptionContext(
        transactions=[TransactionOut.model_validate(t) for t in transactions],
        matches=[MatchResultOut.model_validate(m) for m in matches],
    )


def _act(session: Session, action: Callable[[], ReconException]) -> ExceptionOut:
    """Runs one action and commits it, translating a refusal into its HTTP status."""
    try:
        row = action()
    except ExceptionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ExceptionClosedError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except InsufficientRoleError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    result = ExceptionOut.model_validate(row)
    session.commit()
    return result


@router.put("/{exception_id}/resolve", response_model=ExceptionOut)
def resolve_exception(
    exception_id: uuid.UUID,
    body: ResolveRequest,
    session: SessionDep,
    principal: Annotated[Principal, Depends(require_analyst)],
    now: NowDep,
) -> ExceptionOut:
    actions = ExceptionActions(session, AuditLogger(session))
    return _act(
        session,
        lambda: actions.resolve(
            exception_id,
            user=principal.name,
            role=principal.role,
            details=body.resolution_details,
            outcome=body.outcome,
            now=now,
        ),
    )


@router.put("/{exception_id}/assign", response_model=ExceptionOut)
def assign_exception(
    exception_id: uuid.UUID,
    body: AssignRequest,
    session: SessionDep,
    principal: Annotated[Principal, Depends(require_analyst)],
    now: NowDep,
) -> ExceptionOut:
    """Hands an open exception to a named person (or back to a tier queue)."""
    actions = ExceptionActions(session, AuditLogger(session))
    return _act(
        session,
        lambda: actions.assign(
            exception_id, user=principal.name, assignee=body.assignee, note=body.note, now=now
        ),
    )


@router.post("/assign", response_model=BulkAssignOut)
def assign_exceptions(
    body: BulkAssignRequest,
    session: SessionDep,
    principal: Annotated[Principal, Depends(require_analyst)],
    now: NowDep,
) -> BulkAssignOut:
    """Hands several open exceptions to one person or queue. Those that cannot be assigned are
    named with the reason, and do not stop the others."""
    actions = ExceptionActions(session, AuditLogger(session))
    assigned: list[uuid.UUID] = []
    refused: list[RefusedOut] = []
    for exception_id in sorted(set(body.exception_ids)):  # one lock order for every caller
        try:
            actions.assign(
                exception_id, user=principal.name, assignee=body.assignee, note=body.note, now=now
            )
        except ExceptionActionError as exc:
            refused.append(RefusedOut(exception_id=exception_id, reason=str(exc)))
        else:
            assigned.append(exception_id)
    session.commit()
    return BulkAssignOut(assigned=assigned, refused=refused)


@router.post("/sla-scan", response_model=SlaScanOut)
def run_sla_scan(
    session: SessionDep,
    _principal: Annotated[Principal, Depends(require_admin)],
    now: NowDep,
) -> SlaScanOut:
    """Escalates every open exception whose SLA has passed. Also run after
    each reconciliation; this endpoint lets an operator or a scheduler do it on demand."""
    outcome = SlaScanner(session, AuditLogger(session)).scan(now)
    session.commit()
    return SlaScanOut(
        escalated_count=outcome.escalated_count,
        breached_at_top_tier_count=outcome.breached_at_top_tier_count,
    )


@router.put("/{exception_id}/override", response_model=ExceptionOut)
def override_exception(
    exception_id: uuid.UUID,
    body: OverrideRequest,
    session: SessionDep,
    principal: Annotated[Principal, Depends(require_admin)],
    now: NowDep,
) -> ExceptionOut:
    """ADMIN overrides the routing the rules chose: moves an open exception to any tier."""
    row = session.get(ReconException, exception_id, with_for_update=True)
    if row is None:
        raise HTTPException(status_code=404, detail="exception not found")
    if row.status not in ACTIONABLE_STATUSES:
        raise HTTPException(status_code=409, detail=f"exception is already {row.status}")
    actor = f"api-key:{principal.name}"
    before = {"tier": row.assigned_tier, "assigned_to": row.assigned_to}
    previous_tier = row.assigned_tier
    row.assigned_tier = body.tier
    if is_queue(row.assigned_to):  # a named person keeps the item
        row.assigned_to = queue_for_tier(body.tier)
    session.add(
        ExceptionEvent(
            exception_id=row.id,
            event_type="OVERRIDDEN",
            from_tier=previous_tier,
            to_tier=body.tier,
            actor=actor,
            detail=f"tier overridden: {body.reason}",
            occurred_at=now,
        )
    )
    AuditLogger(session).append(
        chain_id=EXCEPTIONS_CHAIN,
        actor_type="USER",
        actor_id=actor,
        action_type=AuditActionType.OVERRIDE,
        occurred_at=now,
        affected_records={"exception_id": str(row.id)},
        before_state=before,
        after_state={"tier": row.assigned_tier, "assigned_to": row.assigned_to},
        rationale=body.reason,
    )
    session.flush()
    result = ExceptionOut.model_validate(row)
    session.commit()
    return result


@router.post("/{exception_id}/reopen", response_model=ExceptionOut)
def reopen_exception(
    exception_id: uuid.UUID,
    body: ReopenRequest,
    session: SessionDep,
    principal: Annotated[Principal, Depends(require_analyst)],
    now: NowDep,
) -> ExceptionOut:
    """Reopens a resolved exception (including one the auto-resolver closed) for a person
    to look at. It returns to at least Tier 2: it was wrong to treat it as automatic."""
    row = session.get(ReconException, exception_id, with_for_update=True)
    if row is None:
        raise HTTPException(status_code=404, detail="exception not found")
    if row.status not in ("RESOLVED", "WRITTEN_OFF"):
        raise HTTPException(status_code=409, detail=f"exception is {row.status}, not resolved")
    actor = f"api-key:{principal.name}"
    before = {"status": row.status, "tier": row.assigned_tier, "resolved_by": row.resolved_by}
    previous_tier = row.assigned_tier
    row.status = "REOPENED"
    row.assigned_tier = max(row.assigned_tier, 2)
    row.resolved_at = None
    row.resolved_by = None
    row.resolution_details = None
    row.assigned_to = queue_for_tier(row.assigned_tier)
    session.add(
        ExceptionEvent(
            exception_id=row.id,
            event_type="REOPENED",
            from_tier=previous_tier,
            to_tier=row.assigned_tier,
            actor=actor,
            detail=f"reopened: {body.reason}",
            occurred_at=now,
        )
    )
    AuditLogger(session).append(
        chain_id=EXCEPTIONS_CHAIN,
        actor_type="USER",
        actor_id=actor,
        action_type=AuditActionType.OVERRIDE,
        occurred_at=now,
        affected_records={"exception_id": str(row.id)},
        before_state=before,
        after_state={"status": "REOPENED", "tier": row.assigned_tier},
        rationale=body.reason,
    )
    session.flush()
    result = ExceptionOut.model_validate(row)
    session.commit()
    return result
