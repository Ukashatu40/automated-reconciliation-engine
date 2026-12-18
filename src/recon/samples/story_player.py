# src/recon/samples/story_player.py
"""Plays a Story through the engine, one business morning at a time.

Each morning the files go through the real ingestion pipeline and every bank is reconciled by
the real run service, with the clock set to that morning. Between mornings a small desk works
the queue through the services the API uses: assigning, resolving, confirming or rejecting
proposed matches, pairing records by hand, acknowledging alerts. So the trend lines, the SLA
figures and the audit chain are produced by the engine, not written in.

What is invented, and only this: the files, the four people, and how long each one takes.

Work that would fall after `now` is left undone, which is what makes the queue look like a
working morning. Commits after every step.
"""

from __future__ import annotations

import heapq
import io
import random
import uuid
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import TypeVar

from sqlalchemy import select
from sqlalchemy.orm import Session

from recon.anomaly.actions import acknowledge
from recon.anomaly.service import AnomalyService
from recon.audit.chains import USERS_CHAIN
from recon.audit.logger import AuditLogger
from recon.domain.enums import AuditActionType
from recon.excmgmt.actions import ACTIONABLE_STATUSES, ExceptionActions, role_needed
from recon.excmgmt.sla import SlaScanner
from recon.fx.loader import parse_fx_csv
from recon.ingestion.format_check import FormatChangeDetectedError
from recon.ingestion.pipeline import IngestionPipeline
from recon.matching.manual import ManualMatchService
from recon.matching.review import MatchReviewService
from recon.persistence.models import (
    Alert,
    MatchResult,
    NormalisedTransaction,
    ReconException,
    User,
)
from recon.persistence.repositories.fx import FxRateRepository
from recon.runs.settings import RunSettings
from recon.samples.generator import SampleFile
from recon.samples.loader import ingest_sample_file, reconcile_all
from recon.samples.story import Story, StoryDay
from recon.security.rbac import Role

_Row = TypeVar("_Row", ReconException, MatchResult, Alert)

_ACTOR = "system:demo-data"
_ANALYSTS = ("asha", "meera", "rohan")
_LEAD = "farah"
_LATE_SHARE = 0.05  # of decisions, taken after the SLA has run out
_STUCK_SHARE = 0.02  # wait on someone outside for days, and are escalated meanwhile
_PICKED_UP_AT = 0.3  # of the way to the decision
_ASSIGN_ABOVE_TIER = 1
_SYSTEMIC = 50

_NOTES = {
    "MISSING_EXTERNAL": "Bank confirmed it will be in the next statement.",
    "MISSING_INTERNAL": "Posted to the ledger; the booking was one day behind.",
    "STALE_TRANSACTION": "Chased and cleared with the other side.",
    "AMOUNT_MISMATCH": "Two digits were swapped when the ledger was keyed. Ledger corrected.",
    "DUPLICATE_INTERNAL": "Posted twice by the ledger import. Second posting reversed.",
    "DUPLICATE_EXTERNAL": "Bank confirmed the second entry is a repeat and will withdraw it.",
    "DIRECTION_REVERSAL": "Bank booked the wrong direction and has sent a correction.",
    "FX_VARIANCE": "Rate queried with the bank; difference accepted and posted to FX loss.",
    "REGULATORY_HOLD": "Compliance has reviewed the hold and recorded the case number.",
    "REVERSAL_PENDING": "Bank has the reversal and will settle it in the next cycle.",
    "SETTLEMENT_DELAY": "Delay raised with the bank; compensation clause noted.",
    "FORMAT_ERROR": "Bank re-sent the unreadable line; the payment was entered by hand.",
    "TIMEZONE_OFFSET": "Same payment either side of midnight.",
    "REFERENCE_TRUNCATED": "Bank cuts references at 16 characters. Same payment.",
}
_DEFAULT_NOTE = "Checked against both records."
_BATCH_NOTE = "Whole batch was sent twice. Second copy withdrawn by the bank."


@dataclass(slots=True)
class PlayedSummary:
    files: int = 0
    rejected_files: int = 0
    records: int = 0
    runs: int = 0
    exceptions: int = 0
    decisions: int = 0


@dataclass(order=True, slots=True)
class _Task:
    at: datetime
    order: int
    action: Callable[[datetime], bool] = field(compare=False)


class StoryPlayer:
    def __init__(
        self,
        session: Session,
        settings: RunSettings,
        *,
        store: Path,
        seed: int = 1,
        progress: Callable[[str], None] = lambda _line: None,
    ) -> None:
        self._session = session
        self._settings = settings
        self._store = store
        self._rng = random.Random(seed)
        self._progress = progress
        self._audit = AuditLogger(session)
        self._tasks: list[_Task] = []
        self._order = 0
        self._seen: set[uuid.UUID] = set()
        self.summary = PlayedSummary()

    def play(self, story: Story, now: datetime) -> PlayedSummary:
        self._hire(story.days[0].run_at - timedelta(days=1))
        rates = parse_fx_csv(io.StringIO(story.fx_rates_csv)).rates
        FxRateRepository(self._session).insert_many(rates)
        self._session.commit()
        for number, day in enumerate(story.days, 1):
            self._work_until(day.run_at)
            self._morning(day)
            self._progress(
                f"day {number}/{len(story.days)} {day.day:%d %b}: {self.summary.records} records, "
                f"{self.summary.exceptions} exceptions so far"
            )
        self._work_until(now)
        return self.summary

    # -- the engine's part ---------------------------------------------------

    def _morning(self, day: StoryDay) -> None:
        ledgers_first = sorted(day.files, key=lambda f: (f.source != "INTERNAL", f.bank, f.name))
        for file in ledgers_first:
            self._receive(file, day.run_at)
        self._reconcile(day.run_at + timedelta(minutes=2), sorted({f.bank for f in day.files}))
        for late in day.late:
            self._work_until(late.at)
            self._receive(late.file, late.at)
            self._reconcile(late.at + timedelta(minutes=1), [late.file.bank])

    def _receive(self, file: SampleFile, now: datetime) -> None:
        pipeline = IngestionPipeline(self._session, self._settings, _ACTOR)
        try:
            with self._session.begin_nested():
                outcome = ingest_sample_file(
                    pipeline, file, self._settings, store=self._store, now=now
                )
        except FormatChangeDetectedError as exc:
            AnomalyService(
                self._session, self._settings.anomaly, self._settings.banks
            ).format_change_alert(
                bank_code=file.bank, filename=file.name, change=exc.change, blocked=True, now=now
            )
            self.summary.rejected_files += 1
        else:
            self.summary.files += 1
            self.summary.records += outcome.result.record_count
        self._session.commit()

    def _reconcile(self, now: datetime, banks: list[str]) -> None:
        metrics = reconcile_all(self._session, self._settings, now, banks, _ACTOR)
        self.summary.runs += len(metrics)
        self.summary.exceptions += sum(
            int(m.get("exceptions_created", 0)) for m in metrics.values()
        )
        self._plan_work()

    # -- the desk's part --------------------------------------------------------

    def _hire(self, now: datetime) -> None:
        people = [(name, Role.ANALYST) for name in _ANALYSTS] + [(_LEAD, Role.ADMIN)]
        for name, role in people:
            user = User(username=name, role=role, created_at=now)
            self._session.add(user)
            self._session.flush()
            self._audit.append(
                chain_id=USERS_CHAIN,
                actor_type="SYSTEM",
                actor_id=_ACTOR,
                action_type=AuditActionType.CONFIG_CHANGE,
                occurred_at=now,
                affected_records={"user_id": str(user.id)},
                after_state={"username": name, "role": role, "is_active": True},
                rationale=f"user {name} created (fictional, demonstration data)",
            )

    def _schedule(self, at: datetime, action: Callable[[datetime], bool]) -> None:
        self._order += 1
        heapq.heappush(self._tasks, _Task(at, self._order, action))

    def _work_until(self, moment: datetime) -> None:
        while self._tasks and self._tasks[0].at <= moment:
            task = heapq.heappop(self._tasks)
            self.summary.decisions += task.action(task.at)
        SlaScanner(self._session, self._audit).scan(moment)
        self._session.commit()

    def _plan_work(self) -> None:
        """Decides when each thing raised since the last look will be dealt with."""
        named: set[str] = set()
        batches: dict[tuple[str, str], datetime] = {}
        raised = list(self._new(ReconException, ACTIONABLE_STATUSES))
        sizes = Counter((r.bank_code, r.category) for r in raised)
        for row in raised:
            named.add(str(row.affected_records.get("match_result_id")))
            allowed = row.sla_deadline - row.created_at
            late = self._rng.random() < _LATE_SHARE
            share = self._rng.uniform(1.05, 1.5) if late else self._rng.uniform(0.1, 0.8)
            done = row.created_at + allowed * share
            if self._rng.random() < _STUCK_SHARE:
                done = row.created_at + timedelta(days=self._rng.uniform(4, 12))
            note = _NOTES.get(row.category, _DEFAULT_NOTE)
            if sizes[row.bank_code, row.category] > _SYSTEMIC:  # one cause, one decision
                done = batches.setdefault((row.bank_code, row.category), done)
                note = _BATCH_NOTE
            person = self._rng.choice(_ANALYSTS)
            if row.assigned_tier > _ASSIGN_ABOVE_TIER:
                self._schedule(
                    row.created_at + (done - row.created_at) * _PICKED_UP_AT,
                    self._assign(row.id, person),
                )
            self._schedule(done, self._resolve(row.id, person, note))
        for match in self._new(MatchResult, ("PENDING_REVIEW",)):
            if str(match.id) not in named:
                wait = timedelta(minutes=self._rng.randrange(20, 420))
                self._schedule(match.created_at + wait, self._review(match.id))
        for alert in self._new(Alert, ("OPEN",)):
            wait = timedelta(minutes=self._rng.randrange(30, 240))
            self._schedule(alert.created_at + wait, self._acknowledge(alert.id))

    def _new(self, model: type[_Row], statuses: tuple[str, ...]) -> Iterator[_Row]:
        for row in self._session.scalars(
            select(model).where(model.status.in_(statuses)).order_by(model.created_at, model.id)
        ).all():
            if row.id not in self._seen:
                self._seen.add(row.id)
                yield row

    def _assign(self, exception_id: uuid.UUID, person: str) -> Callable[[datetime], bool]:
        def act(now: datetime) -> bool:
            row = self._session.get(ReconException, exception_id)
            if row is None or row.status not in ACTIONABLE_STATUSES:
                return False
            ExceptionActions(self._session, self._audit).assign(
                exception_id, user=_LEAD, assignee=person, now=now
            )
            return True

        return act

    def _resolve(
        self, exception_id: uuid.UUID, person: str, note: str
    ) -> Callable[[datetime], bool]:
        def act(now: datetime) -> bool:
            row = self._session.get(ReconException, exception_id)
            if row is None or row.status not in ACTIONABLE_STATUSES:
                return False
            if row.sla_deadline < now and row.sla_breached_at is None:
                SlaScanner(self._session, self._audit).scan(now)
            role = role_needed(row.assigned_tier, "RESOLVED")
            user = _LEAD if role is Role.ADMIN else person
            self._settle_records(row, user, note, now)
            ExceptionActions(self._session, self._audit).resolve(
                exception_id, user=user, role=role, details=note, now=now
            )
            return True

        return act

    def _settle_records(self, row: ReconException, user: str, note: str, now: datetime) -> None:
        """Deals with the two records behind a pair exception, as a person would: decide the
        proposed match if there is one, otherwise pair them by hand. A wrong direction is left
        alone: the two records do not describe the same movement until the bank corrects it."""
        records = row.affected_records
        if "match_result_id" in records:
            match = self._session.get(MatchResult, uuid.UUID(records["match_result_id"]))
            if match is not None and match.status == "PENDING_REVIEW":
                self._decide(match, user, now)
            return
        if "external_transaction_id" not in records or row.category == "DIRECTION_REVERSAL":
            return
        ids = [uuid.UUID(records[f"{side}_transaction_id"]) for side in ("internal", "external")]
        free = self._session.scalars(
            select(NormalisedTransaction.id).where(
                NormalisedTransaction.id.in_(ids), NormalisedTransaction.match_status == "UNMATCHED"
            )
        ).all()
        if len(free) == len(ids):
            ManualMatchService(self._session, self._audit).create(
                ids[0], ids[1], user=user, note=note, now=now
            )

    def _review(self, match_id: uuid.UUID) -> Callable[[datetime], bool]:
        def act(now: datetime) -> bool:
            match = self._session.get(MatchResult, match_id)
            if match is None or match.status != "PENDING_REVIEW":
                return False
            self._decide(match, self._rng.choice(_ANALYSTS), now)
            return True

        return act

    def _decide(self, match: MatchResult, user: str, now: datetime) -> None:
        service = MatchReviewService(self._session, self._audit)
        invoices = {
            text
            for text in self._session.scalars(
                select(NormalisedTransaction.narration).where(
                    NormalisedTransaction.id.in_(
                        (match.internal_transaction_id, match.external_transaction_id)
                    )
                )
            )
            if text and text.startswith("Invoice")
        }
        if len(invoices) > 1:
            service.reject(
                match.id, reviewer=user, now=now, reason="Two payments: the invoices differ."
            )
        else:
            service.confirm(
                match.id, reviewer=user, now=now, note="Same payment; the reference was mistyped."
            )

    def _acknowledge(self, alert_id: uuid.UUID) -> Callable[[datetime], bool]:
        def act(now: datetime) -> bool:
            alert = self._session.get(Alert, alert_id)
            if alert is None or alert.status == "ACKNOWLEDGED":
                return False
            acknowledge(alert, self._audit, user=_LEAD, now=now, note="Seen and followed up.")
            return True

        return act
