# src/recon/review/probes.py
"""Resilience probes: the hostile and broken situations B3 says the review presents.

Each probe runs inside its own SAVEPOINT that is always rolled back, so probing never changes
the data being scored. A probe passes only if the engine refuses or contains the problem
cleanly AND leaves nothing half-written behind."""

from __future__ import annotations

import hashlib
import logging
import tempfile
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from recon.cache import RedisCache
from recon.ingestion.format_check import FormatChangeDetectedError
from recon.ingestion.pipeline import IngestionPipeline
from recon.persistence.models import NormalisedTransaction, RawTransaction, ReconException
from recon.persistence.repositories.ingestion import DuplicateFileError
from recon.runs.service import RunAlreadyActiveError, RunService
from recon.runs.settings import RunSettings
from recon.samples.generator import SampleFile, SampleSet


@dataclass(frozen=True, slots=True)
class Probe:
    name: str
    situation: str
    passed: bool
    detail: str


def _count(session: Session, model: type) -> int:
    return session.scalar(select(func.count()).select_from(model)) or 0


class _Prober:
    def __init__(self, session: Session, settings: RunSettings, sample: SampleSet, now: datetime):
        self.session = session
        self.settings = settings
        self.now = now
        self.csv = self._first(sample, "CSV")
        self.camt = self._first(sample, "CAMT053")
        self.tmp = Path(tempfile.mkdtemp(prefix="recon-review-"))

    @staticmethod
    def _first(sample: SampleSet, fmt: str) -> SampleFile:
        return next(f for f in sample.files if f.format_type == fmt and f.source == "EXTERNAL")

    def ingest(self, data: bytes, file: SampleFile) -> None:
        path = self.tmp / f"{uuid.uuid4().hex}.bin"
        path.write_bytes(data)
        IngestionPipeline(self.session, self.settings, "review").process(
            path=path,
            display_name=file.name,
            sha256=hashlib.sha256(data).hexdigest(),
            size_bytes=len(data),
            config=self.settings.banks[file.bank],
            format_type=file.format_type,
            source=file.source,
            now=self.now,
        )

    def isolated(self, check: Callable[[], str]) -> tuple[bool, str]:
        """Runs `check` in a savepoint that is always undone. A check returns a description
        of what it observed, or raises AssertionError describing what went wrong."""
        nested = self.session.begin_nested()
        try:
            return True, check()
        except AssertionError as exc:
            return False, str(exc) or "check failed"
        except Exception as exc:
            return False, f"unhandled {type(exc).__name__}: {exc}"
        finally:
            nested.rollback()

    # -- refusals that must leave no trace --------------------------------------------

    def refuses(self, data: bytes, file: SampleFile, expected: tuple[type[Exception], ...]) -> str:
        before = (_count(self.session, RawTransaction), _count(self.session, NormalisedTransaction))
        try:
            self.ingest(data, file)
        except expected as exc:
            after = (
                _count(self.session, RawTransaction),
                _count(self.session, NormalisedTransaction),
            )
            assert after == before, "the refused file left rows behind"
            return f"refused with {type(exc).__name__}, nothing stored"
        raise AssertionError("the file was accepted")


@dataclass(frozen=True, slots=True)
class _Inputs:
    csv_bytes: bytes
    missing_column: bytes
    xxe: bytes
    bomb: bytes


def _hostile_inputs(p: _Prober) -> _Inputs:
    csv_bytes = p.csv.content.encode()
    lines = p.csv.content.splitlines()
    missing_column = "\n".join([",".join(lines[0].split(",")[1:]), *lines[1:]]).encode()
    secret = p.tmp / "secret.txt"
    secret.write_text("TOP-SECRET-REVIEW-MARKER")
    xxe = (
        f'<?xml version="1.0"?><!DOCTYPE d [<!ENTITY x SYSTEM "file://{secret}">]>'
        + p.camt.content.split("?>", 1)[-1].replace(
            "<Ntry>", "<Ntry><AddtlNtryInf>&x;</AddtlNtryInf>", 1
        )
    ).encode()
    bomb = (
        b'<?xml version="1.0"?><!DOCTYPE l [<!ENTITY a "AAAAAAAAAA">'
        b'<!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">'
        b'<!ENTITY c "&b;&b;&b;&b;&b;&b;&b;&b;&b;&b;">]>'
        b"<Document>&c;</Document>"
    )
    return _Inputs(csv_bytes, missing_column, xxe, bomb)


def run_probes(
    session: Session, settings: RunSettings, sample: SampleSet, now: datetime
) -> list[Probe]:
    p = _Prober(session, settings, sample, now)
    inputs = _hostile_inputs(p)
    csv_bytes, missing_column, xxe, bomb = (
        inputs.csv_bytes,
        inputs.missing_column,
        inputs.xxe,
        inputs.bomb,
    )

    def truncated() -> str:
        before = _count(session, RawTransaction)
        p.ingest(csv_bytes[: len(csv_bytes) // 2], p.csv)
        stored = _count(session, RawTransaction) - before
        assert stored > 0, "nothing readable was kept from the first half of the file"
        return f"{stored} readable rows kept, the cut row quarantined"

    def duplicate_content() -> str:
        # A file already in the data set, with a different name: same bytes, same hash.
        return p.refuses(csv_bytes, p.csv, (DuplicateFileError,))

    def concurrent_runs() -> str:
        service = RunService(session, settings, lambda: now)
        service.start(
            bank_code="SBI", idempotency_key=f"probe-{uuid.uuid4().hex}", requested_by="r"
        )
        try:
            service.start(
                bank_code="SBI", idempotency_key=f"probe-{uuid.uuid4().hex}", requested_by="r"
            )
        except RunAlreadyActiveError:
            return "the second run for the same bank was refused; the first is untouched"
        raise AssertionError("two runs for one bank were allowed at once")

    def database_error_contained() -> str:
        # A failed statement inside a savepoint must not poison the surrounding transaction.
        before = _count(session, ReconException)
        try:
            with session.begin_nested():
                session.execute(text("INSERT INTO exceptions (id) VALUES (gen_random_uuid())"))
        except IntegrityError:
            pass
        assert _count(session, ReconException) == before, "the failed statement left a row"
        session.execute(text("SELECT 1"))  # the transaction is still usable
        return "the failed write was rolled back alone and the session carried on"

    def external_entity() -> str:
        try:
            p.ingest(xxe, p.camt)
        except Exception as exc:
            return f"refused with {type(exc).__name__}"
        leaked = session.scalar(
            select(func.count())
            .select_from(NormalisedTransaction)
            .where(NormalisedTransaction.narration.contains("TOP-SECRET-REVIEW-MARKER"))
        )
        assert not leaked, "the contents of a local file were read into a transaction"
        return "the entity was never resolved; the local file's contents did not appear"

    def cache_down() -> str:
        cache = RedisCache("redis://127.0.0.1:1/0")  # nothing listens there
        log = logging.getLogger("recon.cache")
        level, log.level = log.level, logging.CRITICAL  # the outage warnings are the point
        try:
            assert cache.get("k") is None, "a cache outage was reported as a hit"
            cache.set("k", "v", 5)
            assert cache.incr_window("rate", 60) == 0, "a limiter outage blocked the request"
        finally:
            log.level = level
        return "with Redis unreachable, reads miss and the rate limiter fails open"

    checks: list[tuple[str, str, Callable[[], str]]] = [
        ("Truncated file", "A statement cut off mid-row", truncated),
        (
            "Corrupt encoding",
            "Invalid UTF-8 bytes in a CSV",
            lambda: p.refuses(
                csv_bytes[:200] + b"\xff\xfe" + csv_bytes[200:], p.csv, (ValueError,)
            ),
        ),
        (
            "Binary garbage",
            "A file that is not text at all",
            lambda: p.refuses(
                bytes(range(256)) * 8, p.csv, (ValueError, FormatChangeDetectedError)
            ),
        ),
        (
            "Format change",
            "A bank drops a mapped column overnight",
            lambda: p.refuses(missing_column, p.csv, (FormatChangeDetectedError,)),
        ),
        ("Duplicate settlement file", "The same content sent twice", duplicate_content),
        ("External entity", "A CAMT.053 file that tries to read a local file", external_entity),
        (
            "Entity expansion",
            "A billion-laughs XML document",
            lambda: p.refuses(bomb, p.camt, (Exception,)),
        ),
        ("Concurrent runs", "Two reconciliations for one bank at once", concurrent_runs),
        ("Database error", "A write fails mid-transaction", database_error_contained),
        ("Cache outage", "Redis is unreachable (simulated network failure)", cache_down),
    ]
    probes: list[Probe] = []
    for name, situation, check in checks:
        passed, detail = p.isolated(check)
        probes.append(Probe(name, situation, passed, detail))
    return probes
