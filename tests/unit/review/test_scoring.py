"""The review's scoring formulas, on made-up numbers: they are the part a reader will argue with."""

from __future__ import annotations

import pytest

from recon.cli import review as review_cli
from recon.review.review import (
    EXACT_TARGET_PER_SECOND,
    INGEST_TARGET_PER_MINUTE,
    WEIGHTS,
    Badge,
    Check,
    ReviewResult,
    _score_speed,
    _xp,
    render_text,
)


def _runs(
    pool: int, exact_matched: int, exact_s: float, fuzzy_s: float
) -> dict[str, dict[str, object]]:
    return {
        "HDFC": {
            "internal_pool": pool // 2,
            "external_pool": pool - pool // 2,
            "exact_matched": exact_matched,
            "duration_seconds": {"exact": exact_s, "fuzzy": fuzzy_s},
        }
    }


def test_the_weights_are_the_pdfs_and_sum_to_one() -> None:
    assert WEIGHTS == {"accuracy": 0.40, "speed": 0.20, "auditability": 0.25, "resilience": 0.15}
    assert sum(WEIGHTS.values()) == pytest.approx(1.0)


def test_meeting_every_a6_1_rate_scores_one() -> None:
    fast = _runs(pool=1_000_000, exact_matched=400_000, exact_s=1.0, fuzzy_s=1.0)
    speed = _score_speed(records=2 * INGEST_TARGET_PER_MINUTE, ingest_seconds=60, runs=fast)
    assert speed["score"] == pytest.approx(1.0)


def test_a_slow_exact_stage_is_scored_in_proportion_to_the_target() -> None:
    runs = _runs(pool=500_000, exact_matched=100_000, exact_s=34.6, fuzzy_s=0.0)
    speed = _score_speed(records=INGEST_TARGET_PER_MINUTE, ingest_seconds=60, runs=runs)
    exact_share = (500_000 / 34.6) / EXACT_TARGET_PER_SECOND
    assert speed["score"] == pytest.approx((1.0 + exact_share + 1.0) / 3)
    assert speed["exact_records_per_second"] == round(500_000 / 34.6)


def test_with_nothing_left_for_the_fuzzy_stage_it_cannot_lower_the_score() -> None:
    runs = _runs(pool=1000, exact_matched=500, exact_s=0.001, fuzzy_s=0.0)
    assert _score_speed(10**7, 1.0, runs)["fuzzy_records_per_second"] is None


def test_xp_is_capped_per_day_as_in_b2_1() -> None:
    result = ReviewResult(seed=1, scale=1, records=50_000, scenarios=1)
    result.accuracy = {
        "by_kind": {"exact": {"ok": 96, "total": 100}},
        "exception_scenarios_correct": 40,
    }
    assert _xp(result) == {"ingestion": 200, "matching": 100, "exception_handling": 250}
    result.accuracy["by_kind"]["exact"] = {"ok": 90, "total": 100}
    assert _xp(result)["matching"] == 0


def test_the_text_report_names_failures_plainly() -> None:
    result = ReviewResult(seed=1, scale=1, records=10, scenarios=2)
    result.scores = {
        "accuracy": 0.5,
        "speed": 1.0,
        "auditability": 1.0,
        "resilience": 1.0,
        "final": 0.9,
    }
    result.accuracy = {
        "scenarios": 2,
        "scenarios_correct": 1,
        "categories_detected": 18,
        "categories_planted": 19,
        "deviations": ["exact:1: expected match EXACT, got match None"],
    }
    result.speed = {
        "ingest_records_per_minute": 5,
        "ingest_target_per_minute": 100_000,
        "exact_records_per_second": 5,
        "exact_target_per_second": 50_000,
    }
    result.audit_checks = [Check("Hash chains verify", False, "failed: ['runs']")]
    result.badges = [Badge("First Parse", "Bronze", True, "")]
    text = render_text(result)
    assert "DEVIATION exact:1" in text and "[FAIL] Hash chains verify" in text
    assert "Badges earned: First Parse" in text


def test_the_cli_refuses_a_database_that_is_not_a_scratch_one(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert review_cli.main(["--database-url", "postgresql+psycopg://u:p@h/recon"]) == 2
    assert "_test" in capsys.readouterr().err


def test_the_cli_needs_a_database(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("TEST_DATABASE_URL", raising=False)
    assert review_cli.main([]) == 2
    assert "TEST_DATABASE_URL" in capsys.readouterr().err
