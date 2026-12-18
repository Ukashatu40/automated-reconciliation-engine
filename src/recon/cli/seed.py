"""Seed the application database with demonstration data.

    python -m recon.cli.seed --story            # six weeks of a working desk, ending now
    python -m recon.cli.seed                    # the golden data, dated to the last Thursday
    python -m recon.cli.seed --scale 50         # a bigger volume, same planted cases
    python -m recon.cli.seed --new-keys         # replace the demo API keys and print them

Everything goes through the real ingestion pipeline and runs, so the dashboard, the
reports and the audit trail are all genuinely populated. Statement files are
synthetic and deterministic (see recon.samples). It also creates one API key per
role (seed-viewer, seed-analyst, seed-admin) the first time, printing each ONCE.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from recon.persistence.models import ApiKey, IngestionFile
from recon.persistence.session import get_engine, get_session_factory
from recon.runs.settings import default_settings
from recon.samples.generator import DEFAULT_SEED, SampleSet, build_sample_set
from recon.samples.loader import load_files, reconcile_all
from recon.samples.story import DEFAULT_BUSINESS_DAYS, Story, build_story
from recon.samples.story_player import StoryPlayer
from recon.security.api_keys import generate_api_key, hash_api_key

_ROLES = ("VIEWER", "ANALYST", "ADMIN")
_THURSDAY = 3
_LAST_RUN_BEFORE_NOW = timedelta(minutes=25)
_BUSY = "the database already holds ingested files; refusing to seed on top of them"


def last_thursday(today: date) -> date:
    """The most recent Thursday strictly before today, so the data has a full day behind it."""
    day = today - timedelta(days=1)
    while day.weekday() != _THURSDAY:
        day -= timedelta(days=1)
    return day


def _seed_key(session: Session, role: str) -> ApiKey | None:
    return session.scalar(select(ApiKey).where(ApiKey.name == f"seed-{role.lower()}"))


def create_keys(session: Session) -> dict[str, str]:
    """One key per role, only for names that do not exist yet. Returns {name: raw key}."""
    created: dict[str, str] = {}
    for role in _ROLES:
        if _seed_key(session, role) is not None:
            continue
        raw = generate_api_key()
        name = f"seed-{role.lower()}"
        session.add(ApiKey(key_hash=hash_api_key(raw), name=name, role=role))
        created[name] = raw
    return created


def replace_keys(session: Session) -> dict[str, str]:
    """New secrets for the demo keys, for when the first printout is gone. The old ones stop
    working at once; only hashes are stored, so they cannot be shown again."""
    replaced: dict[str, str] = {}
    for role in _ROLES:
        key = _seed_key(session, role)
        if key is None:
            continue
        raw = generate_api_key()
        key.key_hash = hash_api_key(raw)
        key.revoked_at = None
        replaced[key.name] = raw
    return replaced | create_keys(session)


def upload_directory() -> Path | None:
    """Where uploads are kept, if this process may write there. Files stored there can be
    re-verified against their SHA-256 later, like any upload."""
    path = Path(os.environ.get("RECON_UPLOAD_DIR", "/var/lib/recon/uploads"))
    return path if path.is_dir() and os.access(path, os.W_OK) else None


def print_keys(keys: dict[str, str]) -> None:
    if keys:
        print("\nAPI keys, shown once. Paste one into the dashboard to sign in:")
    for name, raw in keys.items():
        print(f"  {name}: {raw}")


def seed_story(session: Session, story: Story, now: datetime, store: Path, seed: int) -> None:
    player = StoryPlayer(
        session, default_settings(), store=store, seed=seed, progress=lambda s: print(s, flush=True)
    )
    played = player.play(story, now)
    print(
        f"{played.files} files ingested and {played.rejected_files} rejected, "
        f"{played.records} records, {played.runs} runs, {played.exceptions} exceptions, "
        f"{played.decisions} decisions by the desk"
    )


def golden_weeks(args: argparse.Namespace) -> list[SampleSet]:
    """Oldest first, so the newest week ends the series and sets the reconciliation time."""
    if args.weeks < 1:
        raise ValueError("--weeks must be at least 1")
    anchor: date = args.anchor or last_thursday(datetime.now(UTC).date())
    return [
        build_sample_set(args.seed + n, args.scale, anchor - timedelta(weeks=n))
        for n in reversed(range(args.weeks))
    ]


def seed_golden(session: Session, samples: list[SampleSet], *, reconcile: bool) -> None:
    settings = default_settings()
    for week in samples:
        summary = load_files(
            session, week, settings, week.as_of, "system:seed", store=upload_directory()
        )
        session.commit()
        print(
            f"week of {week.anchor.isoformat()}: ingested {summary.files} files, "
            f"{summary.records} records ({summary.parse_errors} malformed), "
            f"{summary.fx_rates} exchange rates"
        )
    newest = samples[-1]
    if reconcile:
        runs = reconcile_all(session, settings, newest.as_of, sorted(settings.banks), "system:seed")
        exceptions = sum(int(m.get("exceptions_created", 0)) for m in runs.values())
        print(f"reconciled {len(runs)} banks; {exceptions} exceptions raised")
    day = newest.anchor.isoformat()
    print(f"data is dated {day}; try /api/v1/reports/daily?date={day}")


def _already_seeded(session: Session, if_empty: bool) -> int:
    """The exit code for a database that already holds files."""
    if not if_empty:
        print(_BUSY, file=sys.stderr)
        return 1
    if _seed_key(session, "ADMIN") is None:
        print(
            "the database holds files but no demo keys: either it is not a demo database, or an "
            "earlier seeding was interrupted. `make demo-fresh` wipes it and starts again.",
            file=sys.stderr,
        )
        return 1
    print("demo data is already loaded. `make demo-keys` prints new API keys.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Seed demonstration data")
    parser.add_argument("--story", action="store_true", help="a working history ending now")
    parser.add_argument(
        "--days", type=int, default=DEFAULT_BUSINESS_DAYS, help="business days of --story"
    )
    parser.add_argument(
        "--if-empty", action="store_true", help="succeed and do nothing if already seeded"
    )
    parser.add_argument("--new-keys", action="store_true", help="only replace the demo API keys")
    parser.add_argument("--scale", type=int, default=1)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--anchor", type=date.fromisoformat, default=None, help="a Thursday")
    parser.add_argument(
        "--weeks",
        type=int,
        default=1,
        help="seed this many consecutive weeks ending at the anchor (older weeks use other seeds)",
    )
    parser.add_argument("--no-reconcile", action="store_true", help="ingest only; do not match")
    args = parser.parse_args(argv)

    now = datetime.now(UTC)
    story: Story | None = None
    samples: list[SampleSet] = []
    store = upload_directory()
    try:
        if args.story:
            story = build_story(now - _LAST_RUN_BEFORE_NOW, business_days=args.days, seed=args.seed)
            if store is None:
                raise ValueError("RECON_UPLOAD_DIR is not a writable directory")
        elif not args.new_keys:
            samples = golden_weeks(args)
    except ValueError as exc:
        print(f"cannot seed: {exc}", file=sys.stderr)
        return 2

    with get_session_factory(get_engine())() as session:
        if args.new_keys:
            keys = replace_keys(session)
            session.commit()
            print_keys(keys)
            return 0
        if (session.scalar(select(func.count()).select_from(IngestionFile)) or 0) > 0:
            return _already_seeded(session, args.if_empty)
        if story is not None and store is not None:
            seed_story(session, story, now, store, args.seed)
        else:
            seed_golden(session, samples, reconcile=not args.no_reconcile)
        keys = create_keys(session)  # last, so that keys existing means the data is complete
        session.commit()
        print_keys(keys)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
