"""Run the Finance Ops Review against a scratch database.

    TEST_DATABASE_URL=... python -m recon.cli.review [--scale 5] [--json review.json]

Refuses any database whose name does not end in _test; everything is rolled back."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from recon.review.review import render_text, run_review
from recon.runs.settings import default_settings
from recon.samples.generator import DEFAULT_SEED, build_sample_set


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Finance Ops Review")
    parser.add_argument(
        "--scale",
        type=int,
        default=20,
        help="data volume; the speed score is only meaningful at 20+",
    )
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--database-url", default=None)
    parser.add_argument("--json", type=Path, default=None, help="also write the result as JSON")
    args = parser.parse_args(argv)

    url = args.database_url or os.environ.get("TEST_DATABASE_URL")
    if not url:
        sys.stderr.write("set TEST_DATABASE_URL or pass --database-url\n")
        return 2
    if not (make_url(url).database or "").endswith("_test"):
        sys.stderr.write("refusing to run: the database name must end in _test\n")
        return 2

    sample = build_sample_set(args.seed, args.scale)
    engine = create_engine(url)
    with engine.connect() as connection:
        outer = connection.begin()
        try:
            with Session(bind=connection, join_transaction_mode="create_savepoint") as session:
                result = run_review(
                    session, sample, default_settings(), seed=args.seed, scale=args.scale
                )
        finally:
            outer.rollback()

    sys.stdout.write(render_text(result) + "\n")
    if args.json:
        args.json.write_text(json.dumps(result.to_dict(), indent=2, default=str) + "\n")
    return 0 if all(p.passed for p in result.probes) and not result.accuracy["deviations"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
