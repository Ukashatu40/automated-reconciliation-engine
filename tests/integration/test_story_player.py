"""The demonstration history is made by the engine, so it has to obey the engine's own rules."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import ColumnElement, select
from sqlalchemy.orm import Session

from recon.analytics.dashboard import count_where
from recon.anomaly.service import AnomalyService
from recon.audit.chains import ALERTS_CHAIN, EXCEPTIONS_CHAIN, INGESTION_CHAIN, MATCHING_CHAIN
from recon.audit.verifier import verify_chain
from recon.cli import seed
from recon.ingestion.verification import FileVerifier
from recon.persistence.models import (
    Alert,
    ApiKey,
    IngestionFile,
    MatchResult,
    NormalisedTransaction,
    ReconciliationRun,
    ReconException,
)
from recon.runs.settings import default_settings
from recon.samples.story import Story, build_story
from recon.samples.story_player import PlayedSummary, StoryPlayer
from recon.security.api_keys import hash_api_key

_END = datetime(2026, 12, 17, 5, 35, tzinfo=UTC)


def _eventful_days() -> tuple[Story, datetime]:
    """Four days that hold both incidents (the batch sent twice, then the new file layout),
    and a moment in the middle of the last morning."""
    story = build_story(_END, business_days=12)
    first = next(i for i, d in enumerate(story.days) if d.day == story.duplicate_batch_day)
    days = story.days[first : first + 4]
    return replace(story, days=days), days[-1].run_at + timedelta(hours=1)


@pytest.fixture()
def played(db_session: Session, tmp_path: Path) -> tuple[PlayedSummary, datetime]:
    story, now = _eventful_days()
    player = StoryPlayer(db_session, default_settings(), store=tmp_path)
    return player.play(story, now), now


def test_the_history_is_complete_consistent_and_stops_at_now(
    played: tuple[PlayedSummary, datetime], db_session: Session, tmp_path: Path
) -> None:
    summary, now = played

    def count(model: type, *conditions: ColumnElement[bool]) -> int:
        return count_where(db_session, model, *conditions)

    assert summary.rejected_files == 1
    assert count(IngestionFile) == summary.files

    # Every stamp comes from the story's clock, in an order that could have happened.
    assert count(IngestionFile, IngestionFile.ingested_at > now) == 0
    assert count(ReconciliationRun, ReconciliationRun.status != "COMPLETED") == 0
    assert count(MatchResult, MatchResult.created_at > now) == 0
    assert count(MatchResult, MatchResult.reviewed_at < MatchResult.created_at) == 0
    assert count(ReconException, ReconException.resolved_at < ReconException.created_at) == 0
    assert count(ReconException, ReconException.resolved_at > now) == 0

    # The desk has worked, and has not finished.
    assert count(ReconException, ReconException.status == "RESOLVED") > 0
    assert count(ReconException, ReconException.status == "OPEN") > 0
    assert count(MatchResult, MatchResult.status == "CONFIRMED") > 0

    # The batch that was sent twice is out of the pool once someone has dealt with it.
    assert count(Alert, Alert.alert_type == "DUPLICATE_SETTLEMENT") == 1
    assert count(Alert, Alert.alert_type == "FORMAT_CHANGE_DETECTED") == 1
    voided = count(
        NormalisedTransaction,
        NormalisedTransaction.source == "EXTERNAL",
        NormalisedTransaction.match_status == "VOIDED",
    )
    assert voided > 50

    for chain in (INGESTION_CHAIN, MATCHING_CHAIN, EXCEPTIONS_CHAIN, ALERTS_CHAIN):
        assert verify_chain(db_session, chain).ok, chain

    settings = default_settings()
    anomalies = AnomalyService(db_session, settings.anomaly, settings.banks)
    verified = FileVerifier(db_session, anomalies, "system:test").verify_all(now)
    assert (verified.ok, verified.tampered, verified.missing) == (summary.files, 0, 0)
    assert len(list(tmp_path.iterdir())) == summary.files  # the rejected file was not kept


def test_demo_keys_are_created_once_and_can_be_replaced(db_session: Session) -> None:
    first = seed.create_keys(db_session)
    db_session.flush()
    assert set(first) == {"seed-viewer", "seed-analyst", "seed-admin"}
    assert seed.create_keys(db_session) == {}

    second = seed.replace_keys(db_session)
    db_session.flush()
    stored = {
        k.name: k.key_hash
        for k in db_session.scalars(select(ApiKey).where(ApiKey.name.like("seed-%")))
    }
    assert stored == {name: hash_api_key(raw) for name, raw in second.items()}
    assert not set(first.values()) & set(second.values())
