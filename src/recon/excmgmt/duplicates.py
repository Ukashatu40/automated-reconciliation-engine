# src/recon/excmgmt/duplicates.py
"""Taking a duplicate out of the pool once someone, or a rule, has decided it is one.

Without this the extra copy stays UNMATCHED forever: there is nothing left for it to match,
and every later run counts it against the bank's match rate.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from recon.domain.enums import ExceptionCategory
from recon.persistence.models import MatchClaim, NormalisedTransaction

DUPLICATE_CATEGORIES = (
    ExceptionCategory.DUPLICATE_INTERNAL,
    ExceptionCategory.DUPLICATE_EXTERNAL,
)


def void_duplicate(session: Session, affected_records: dict[str, Any]) -> uuid.UUID | None:
    """Marks the copy VOIDED and links it to its original, whose id is returned. None, and no
    change, if the copy is matched, held by a proposed match, or already voided."""
    copy_id = uuid.UUID(affected_records["normalised_transaction_ids"][0])
    original_id = uuid.UUID(affected_records["original_transaction_id"])
    copy = session.scalars(
        select(NormalisedTransaction).where(NormalisedTransaction.id == copy_id).with_for_update()
    ).first()
    held = session.scalar(
        select(MatchClaim.id).where(
            MatchClaim.normalised_transaction_id == copy_id, MatchClaim.status == "ACTIVE"
        )
    )
    if copy is None or copy.match_status != "UNMATCHED" or held is not None:
        return None
    copy.match_status = "VOIDED"
    copy.voided_original_id = original_id
    return original_id
