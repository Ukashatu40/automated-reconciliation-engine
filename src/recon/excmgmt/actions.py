# src/recon/excmgmt/actions.py
"""What a person can do to an open exception: take it on, hand it over, close it.

The API and the demonstration data both go through here, so a history shown in a demo was
written by the same code, with the same events and audit entries, as one made by a user.

Does not commit. The caller commits.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from recon.audit.chains import EXCEPTIONS_CHAIN
from recon.audit.logger import AuditLogger
from recon.domain.enums import AuditActionType
from recon.domain.wording import status_text
from recon.excmgmt.duplicates import DUPLICATE_CATEGORIES, void_duplicate
from recon.excmgmt.queues import holder_text
from recon.persistence.models import ExceptionEvent, ReconException
from recon.security.rbac import Role, has_at_least

ACTIONABLE_STATUSES = ("OPEN", "IN_REVIEW", "ESCALATED", "REOPENED")
_SENIOR_TIER = 3
_OUTCOME = {"RESOLVED": "Resolved", "WRITTEN_OFF": "Written off"}
_PEOPLE = {Role.ANALYST: "an analyst or an administrator", Role.ADMIN: "an administrator"}


class ExceptionActionError(Exception):
    """Base class: the action was refused and nothing was changed."""


class ExceptionNotFoundError(ExceptionActionError):
    """No exception with that id."""


class ExceptionClosedError(ExceptionActionError):
    """The exception is already resolved or written off."""


class InsufficientRoleError(ExceptionActionError):
    """The person's role may not take this decision (DD-14)."""


def role_needed(tier: int, outcome: str) -> Role:
    """Tiers 3 and 4, and every write-off, need an ADMIN; the rest an ANALYST."""
    return Role.ADMIN if outcome == "WRITTEN_OFF" or tier >= _SENIOR_TIER else Role.ANALYST


class ExceptionActions:
    def __init__(self, session: Session, audit: AuditLogger) -> None:
        self._session = session
        self._audit = audit

    def resolve(
        self,
        exception_id: uuid.UUID,
        *,
        user: str,
        role: Role,
        details: str,
        now: datetime,
        outcome: str = "RESOLVED",
    ) -> ReconException:
        row = self._lock_open(exception_id)
        needed = role_needed(row.assigned_tier, outcome)
        if not has_at_least(role, needed):
            raise InsufficientRoleError(f"only {_PEOPLE[needed]} can take this decision")
        before = {"status": row.status, "tier": row.assigned_tier}
        row.status = outcome
        row.resolved_at = now
        row.resolved_by = user
        row.resolution_details = details
        after: dict[str, Any] = {"status": outcome, "tier": row.assigned_tier}
        if row.category in DUPLICATE_CATEGORIES:
            original = void_duplicate(self._session, row.affected_records)
            if original is not None:
                after["voided_copy_of"] = str(original)
        self._record(
            row,
            event="RESOLVED",
            detail=f"{_OUTCOME[outcome]}: {details}",
            action=AuditActionType.RESOLVE,
            user=user,
            now=now,
            before=before,
            after=after,
            rationale=details,
        )
        return row

    def assign(
        self,
        exception_id: uuid.UUID,
        *,
        user: str,
        assignee: str,
        now: datetime,
        note: str | None = None,
    ) -> ReconException:
        """Hands an open exception to a named person, or back to a tier queue."""
        row = self._lock_open(exception_id)
        before = row.assigned_to
        row.assigned_to = assignee
        self._record(
            row,
            event="ASSIGNED",
            detail=f"Assigned to {holder_text(assignee)}",
            action=AuditActionType.ASSIGN,
            user=user,
            now=now,
            before={"assigned_to": before},
            after={"assigned_to": assignee},
            rationale=note or "assigned",
        )
        return row

    # -- internals ------------------------------------------------------

    def _lock_open(self, exception_id: uuid.UUID) -> ReconException:
        row = self._session.get(ReconException, exception_id, with_for_update=True)
        if row is None:
            raise ExceptionNotFoundError("exception not found")
        if row.status not in ACTIONABLE_STATUSES:
            raise ExceptionClosedError(f"this exception is already {status_text(row.status)}")
        return row

    def _record(
        self,
        row: ReconException,
        *,
        event: str,
        detail: str,
        action: AuditActionType,
        user: str,
        now: datetime,
        before: dict[str, Any],
        after: dict[str, Any],
        rationale: str,
    ) -> None:
        actor = f"api-key:{user}"
        self._session.add(
            ExceptionEvent(
                exception_id=row.id,
                event_type=event,
                from_tier=row.assigned_tier,
                to_tier=row.assigned_tier,
                actor=actor,
                detail=detail,
                occurred_at=now,
            )
        )
        self._audit.append(
            chain_id=EXCEPTIONS_CHAIN,
            actor_type="USER",
            actor_id=actor,
            action_type=action,
            occurred_at=now,
            affected_records={"exception_id": str(row.id)},
            before_state=before,
            after_state=after,
            rationale=rationale,
        )
        self._session.flush()
