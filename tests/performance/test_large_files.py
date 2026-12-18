"""Edge cases about size (A8.2, Day 7): a file over a million rows, and memory that does not grow
with the file. Parser only (no database), so they are stable; the end-to-end figure for a file of
that size is measured by hand and recorded in docs/PERFORMANCE.md."""

from __future__ import annotations

import tracemalloc
from pathlib import Path

import pytest

from recon.config.registry import default_bank_configs
from recon.ingestion.parsers.csv_parser import CSVParser, open_stream
from recon.samples.generator import DEFAULT_SEED, build_sample_set

pytestmark = pytest.mark.performance


def _write_csv(path: Path, rows: int) -> None:
    f = next(
        f
        for f in build_sample_set(DEFAULT_SEED, 20).files
        if f.format_type == "CSV" and f.bank == "HDFC" and f.source == "EXTERNAL"
    )
    header, *data = f.content.splitlines()
    with path.open("w", encoding="utf-8") as out:
        out.write(header + "\n")
        for i in range(rows):
            out.write(data[i % len(data)] + "\n")


def _count(path: Path) -> int:
    config = default_bank_configs()["HDFC"]
    assert config.csv is not None
    with open_stream(path, config.csv) as stream:
        return sum(1 for _ in CSVParser().parse(stream, config))


@pytest.mark.slow
def test_a_csv_of_more_than_a_million_rows_is_read_as_a_stream(tmp_path: Path) -> None:
    path = tmp_path / "million.csv"
    _write_csv(path, 1_100_000)
    assert _count(path) == 1_100_000


def test_parsing_memory_does_not_grow_with_the_size_of_the_file(tmp_path: Path) -> None:
    peaks = []
    for rows in (20_000, 80_000):
        path = tmp_path / f"{rows}.csv"
        _write_csv(path, rows)
        tracemalloc.start()
        try:
            assert _count(path) == rows
            peaks.append(tracemalloc.get_traced_memory()[1])
        finally:
            tracemalloc.stop()
    assert peaks[1] < peaks[0] * 1.5, f"peak grew from {peaks[0]:,} to {peaks[1]:,} bytes"
