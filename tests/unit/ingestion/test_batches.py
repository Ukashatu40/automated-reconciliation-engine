"""Batching: the bound on how much of a file is held at once (A6.1 memory, Day 6 batch size)."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from recon.ingestion.service import DEFAULT_BATCH_SIZE, batches, ingest_batch_size


def test_batches_cover_every_item_once_in_order() -> None:
    assert [list(b) for b in batches(range(7), 3)] == [[0, 1, 2], [3, 4, 5], [6]]
    assert [list(b) for b in batches(range(6), 3)] == [[0, 1, 2], [3, 4, 5]]
    assert list(batches([], 3)) == []


def test_batches_never_read_ahead_of_the_batch_being_handled() -> None:
    consumed = 0

    def source() -> Iterator[int]:
        nonlocal consumed
        for n in range(1000):
            consumed += 1
            yield n

    stream = batches(source(), 100)
    next(stream)
    assert consumed == 100  # one batch read, nothing more
    next(stream)
    assert consumed == 200


def test_the_batch_size_defaults_to_ten_thousand_and_can_be_set() -> None:
    assert DEFAULT_BATCH_SIZE == 10_000


def test_the_batch_size_comes_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("INGEST_BATCH_SIZE", raising=False)
    assert ingest_batch_size() == DEFAULT_BATCH_SIZE
    monkeypatch.setenv("INGEST_BATCH_SIZE", "250")
    assert ingest_batch_size() == 250
    monkeypatch.setenv("INGEST_BATCH_SIZE", "0")
    assert ingest_batch_size() == 1  # never zero: that would never advance
