"""Ingesting in small batches must give exactly the result of ingesting in one (A6.1, Day 6)."""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import ColumnElement, func, select
from sqlalchemy.orm import Session

from recon.ingestion.pipeline import IngestionPipeline
from recon.persistence.models import NormalisedTransaction, RawTransaction, ReconException
from recon.persistence.repositories.normalisation import NormalisationRepository
from recon.runs.settings import default_settings
from recon.samples.generator import DEFAULT_SEED, build_sample_set

_NOW = datetime(2026, 3, 13, 12, 0, tzinfo=UTC)
_FILE = next(
    f
    for f in build_sample_set(DEFAULT_SEED, 5).files
    if f.bank == "HDFC" and f.format_type == "CSV" and f.source == "EXTERNAL"
)


def _ingest(session: Session, tmp_path: Path) -> uuid.UUID:
    path = tmp_path / f"{uuid.uuid4().hex}.csv"
    data = _FILE.content.encode()
    path.write_bytes(data)
    settings = default_settings()
    outcome = IngestionPipeline(session, settings, "test").process(
        path=path,
        display_name=_FILE.name,
        sha256=hashlib.sha256(data).hexdigest(),
        size_bytes=len(data),
        config=settings.banks["HDFC"],
        format_type="CSV",
        source="EXTERNAL",
        now=_NOW,
    )
    return outcome.file_row.id


def _fingerprint(session: Session, file_id: uuid.UUID) -> dict[str, object]:
    def count(model: type, *where: ColumnElement[bool]) -> int:
        return session.scalar(select(func.count()).select_from(model).where(*where)) or 0

    return {
        "raw": count(RawTransaction, RawTransaction.ingestion_file_id == file_id),
        "quarantined": count(
            RawTransaction,
            RawTransaction.ingestion_file_id == file_id,
            RawTransaction.parse_status == "QUARANTINED",
        ),
        "normalised": count(
            NormalisedTransaction, NormalisedTransaction.ingestion_file_id == file_id
        ),
        "exceptions": sorted(session.scalars(select(ReconException.category))),
        "references": sorted(
            str(r)
            for r in session.scalars(
                select(NormalisedTransaction.normalised_reference).where(
                    NormalisedTransaction.ingestion_file_id == file_id
                )
            )
        ),
    }


def test_a_tiny_batch_size_gives_the_same_stored_result_as_the_default(
    db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    results = []
    for size in ("7", "10000"):
        monkeypatch.setenv("INGEST_BATCH_SIZE", size)
        nested = db_session.begin_nested()
        try:
            results.append(_fingerprint(db_session, _ingest(db_session, tmp_path)))
        finally:
            nested.rollback()
    assert results[0] == results[1]
    assert results[0]["normalised"] and results[0]["quarantined"]  # the sample has a bad row


def test_normalisation_reads_the_file_in_bounded_line_ordered_batches(
    db_session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("INGEST_BATCH_SIZE", "50")
    file_id = _ingest(db_session, tmp_path)
    batches = list(NormalisationRepository(db_session).iter_parsed_raw_batches(file_id, 40))
    sizes = [len(b) for b in batches]
    assert max(sizes) == 40 and all(s == 40 for s in sizes[:-1])
    lines = [row.line_no for batch in batches for row in batch]
    assert lines == sorted(lines) and len(set(lines)) == len(lines)
    parsed = db_session.scalar(
        select(func.count())
        .select_from(RawTransaction)
        .where(RawTransaction.ingestion_file_id == file_id, RawTransaction.parse_status == "PARSED")
    )
    assert len(lines) == parsed  # quarantined rows are not offered for normalisation
