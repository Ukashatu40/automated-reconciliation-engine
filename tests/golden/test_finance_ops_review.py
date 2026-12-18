"""The Finance Ops Review run end to end on the golden data."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from recon.persistence.models import IngestionFile
from recon.review.review import ReviewResult, run_review
from recon.runs.settings import default_settings
from recon.samples.generator import DEFAULT_SEED, build_sample_set

pytestmark = [pytest.mark.golden, pytest.mark.slow]


@pytest.fixture()
def result(db_session: Session) -> ReviewResult:
    return run_review(
        db_session,
        build_sample_set(DEFAULT_SEED, 1),
        default_settings(),
        seed=DEFAULT_SEED,
        scale=1,
    )


def test_every_planted_scenario_and_category_is_scored_correct(result: ReviewResult) -> None:
    assert result.accuracy["deviations"] == []
    assert result.scores["accuracy"] == 1.0
    assert result.accuracy["categories_detected"] == result.accuracy["categories_planted"] == 19


def test_every_audit_check_passes(result: ReviewResult) -> None:
    failed = [c for c in result.audit_checks if not c.passed]
    assert not failed, failed
    assert result.scores["auditability"] == 1.0


def test_every_resilience_probe_passes_and_there_are_ten(result: ReviewResult) -> None:
    failed = [p for p in result.probes if not p.passed]
    assert not failed, failed
    assert len(result.probes) == 10


def test_probing_does_not_change_the_data_that_was_scored(
    result: ReviewResult, db_session: Session
) -> None:
    assert db_session.scalar(select(func.count()).select_from(IngestionFile)) == 17


def test_the_final_score_is_the_weighted_sum_and_the_badges_are_earned_honestly(
    result: ReviewResult,
) -> None:
    s = result.scores
    expected = (
        0.4 * s["accuracy"] + 0.2 * s["speed"] + 0.25 * s["auditability"] + 0.15 * s["resilience"]
    )
    assert s["final"] == pytest.approx(expected)
    earned = {b.name for b in result.badges if b.earned}
    assert {"First Parse", "First Match", "Zero Exception Leak", "Audit Trail Complete"} <= earned
    assert "Speed Demon" not in earned  # needs 100,000 records; this run has about 400
