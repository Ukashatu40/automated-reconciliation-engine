# src/recon/anomaly/actions.py
"""Acknowledging an alert: one place for the API and the demonstration data.

Does not commit. The caller commits."""

from __future__ import annotations

from datetime import datetime

from recon.audit.chains import ALERTS_CHAIN
from recon.audit.logger import AuditLogger
from recon.domain.enums import AuditActionType
from recon.persistence.models import Alert


class AlertAlreadyAcknowledgedError(Exception):
    """Someone has already acknowledged this alert."""


def acknowledge(
    alert: Alert, audit: AuditLogger, *, user: str, now: datetime, note: str | None = None
) -> Alert:
    if alert.status == "ACKNOWLEDGED":
        raise AlertAlreadyAcknowledgedError("alert is already acknowledged")
    alert.status = "ACKNOWLEDGED"
    alert.acknowledged_at = now
    alert.acknowledged_by = user
    audit.append(
        chain_id=ALERTS_CHAIN,
        actor_type="USER",
        actor_id=f"api-key:{user}",
        action_type=AuditActionType.RESOLVE,
        occurred_at=now,
        affected_records={"alert_id": str(alert.id), "alert_type": alert.alert_type},
        before_state={"status": "OPEN"},
        after_state={"status": "ACKNOWLEDGED"},
        rationale=note or "acknowledged",
    )
    return alert
