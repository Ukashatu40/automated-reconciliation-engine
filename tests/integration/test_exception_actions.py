"""The shared action service: what resolving a duplicate by hand does to the extra record."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.orm import Session

from recon.audit.logger import AuditLogger
from recon.excmgmt.actions import (
    ExceptionActions,
    ExceptionClosedError,
    ExceptionNotFoundError,
    InsufficientRoleError,
)
from recon.persistence.models import NormalisedTransaction, ReconException
from recon.security.rbac import Role
from tests.integration.factories import make_ingestion_file, make_txn

_NOW = datetime(2026, 3, 16, 12, 0, tzinfo=UTC)


def _duplicate(
    session: Session, *, copy_status: str = "UNMATCHED", tier: int = 2
) -> tuple[ReconException, NormalisedTransaction, NormalisedTransaction]:
    file = make_ingestion_file(session)
    original = make_txn(file.id, source="EXTERNAL")
    copy = make_txn(file.id, source="EXTERNAL")
    copy.match_status = copy_status
    session.add_all([original, copy])
    session.flush()
    row = ReconException(
        dedupe_key=uuid.uuid4().hex,
        category="DUPLICATE_EXTERNAL",
        severity="HIGH",
        status="OPEN",
        assigned_tier=tier,
        bank_code="HDFC",
        affected_records={
            "normalised_transaction_ids": [str(copy.id)],
            "original_transaction_id": str(original.id),
        },
        suggested_resolution="x",
        rationale="y",
        created_at=_NOW,
        sla_deadline=_NOW + timedelta(hours=2),
    )
    session.add(row)
    session.flush()
    return row, original, copy


def test_resolving_a_duplicate_takes_the_copy_out_of_the_pool(db_session: Session) -> None:
    row, original, copy = _duplicate(db_session)
    ExceptionActions(db_session, AuditLogger(db_session)).resolve(
        row.id, user="asha", role=Role.ANALYST, details="sent twice", now=_NOW
    )
    assert row.status == "RESOLVED"
    assert (copy.match_status, copy.voided_original_id) == ("VOIDED", original.id)
    assert original.match_status == "UNMATCHED"


def test_a_copy_that_has_been_matched_is_left_alone(db_session: Session) -> None:
    row, _, copy = _duplicate(db_session, copy_status="MATCHED")
    ExceptionActions(db_session, AuditLogger(db_session)).resolve(
        row.id, user="asha", role=Role.ANALYST, details="both are real", now=_NOW
    )
    assert row.status == "RESOLVED"
    assert copy.match_status == "MATCHED"


def test_a_refused_action_changes_nothing(db_session: Session) -> None:
    actions = ExceptionActions(db_session, AuditLogger(db_session))
    row, _, copy = _duplicate(db_session, tier=3)
    with pytest.raises(InsufficientRoleError):
        actions.resolve(row.id, user="asha", role=Role.ANALYST, details="x", now=_NOW)
    assert (row.status, copy.match_status) == ("OPEN", "UNMATCHED")

    actions.resolve(row.id, user="farah", role=Role.ADMIN, details="x", now=_NOW)
    with pytest.raises(ExceptionClosedError, match="already resolved"):
        actions.assign(row.id, user="farah", assignee="asha", now=_NOW)
    with pytest.raises(ExceptionNotFoundError):
        actions.assign(uuid.uuid4(), user="farah", assignee="asha", now=_NOW)
