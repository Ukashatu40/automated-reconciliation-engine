"""The demonstration data as files, before any of it reaches the engine."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest

from recon.calendar import default_calendar
from recon.samples.story import Story, build_story, story_fingerprint

_END = datetime(2026, 12, 17, 5, 35, tzinfo=UTC)


@pytest.fixture(scope="module")
def story() -> Story:
    return build_story(_END)


def test_the_same_seed_tells_the_same_story_and_another_seed_a_different_one(story: Story) -> None:
    assert story_fingerprint(build_story(_END)) == story_fingerprint(story)
    assert story_fingerprint(build_story(_END, seed=7)) != story_fingerprint(story)


def test_it_covers_business_days_only_and_ends_at_the_moment_asked_for(story: Story) -> None:
    calendar = default_calendar()
    assert len(story.days) == 30
    assert all(calendar.is_business_day(d.day) for d in story.days)
    assert story.days[-1].run_at == _END
    runs = [d.run_at for d in story.days]
    assert runs == sorted(runs)
    assert all(d.run_at.date() > d.day for d in story.days)


def test_every_file_is_distinct_so_none_is_refused_as_already_ingested(story: Story) -> None:
    files = [f for d in story.days for f in (*d.files, *(item.file for item in d.late))]
    assert len({f.sha256 for f in files}) == len(files)
    assert {f.format_type for f in files} == {"CSV", "MT940", "CAMT053"}


def test_the_format_change_is_re_sent_in_the_old_layout_the_same_morning(story: Story) -> None:
    (day,) = (d for d in story.days if d.late)
    assert day.day == story.format_change_day
    (late,) = day.late
    (changed,) = (f for f in day.files if f.name == late.file.name)
    assert "Gross Amount" in changed.content.splitlines()[0]
    assert "Gross Amount" not in late.file.content
    assert late.at - day.run_at < timedelta(hours=4)


def test_a_weekend_or_another_time_zone_is_a_fine_moment_to_end_on() -> None:
    sunday = datetime(2026, 12, 20, 11, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    assert build_story(sunday).days[-1].day.isoformat() == "2026-12-18"


def test_impossible_requests_are_refused() -> None:
    with pytest.raises(ValueError, match="business days"):
        build_story(_END, business_days=5)
    with pytest.raises(ValueError, match="timezone-aware"):
        build_story(datetime(2026, 12, 17, 5, 35))  # noqa: DTZ001
