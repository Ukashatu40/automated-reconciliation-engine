# src/recon/ingestion/service.py
"""IngestionService: orchestrates hashing, duplicate rejection, parsing and
persistence for a single source file, across all three supported formats.

This is the first piece of code where recon.ingestion (infrastructure-
adjacent) and recon.persistence meet — recon.domain and recon.ingestion's
parser/config layers stay pure and untested-against-a-database, as before;
this module is where a real Session is required, which is why its tests
live under tests/integration/, not tests/unit/.

CSVParser and MT940Parser open their source in TEXT mode (IO[str]),
decoding with the bank's configured encoding up front. CAMT053Parser
opens in BINARY mode (IO[bytes]) so lxml can honor the XML prolog's own
declared encoding rather than have it pre-decided by us (see
recon.ingestion.parsers.camt053.parser's module docstring). This is why
ingest_file dispatches to format-specific private methods rather than
sharing one generic "open and parse" code path — the two parser families
genuinely need different file-opening semantics, not just different
parser classes.
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypeVar

from sqlalchemy.orm import Session

from recon.config.models import BankConfig
from recon.ingestion.balances import (
    BalanceCheck,
    camt_balances,
    check_statement,
    mt940_balances,
)
from recon.ingestion.format_check import (
    FormatChange,
    FormatChangeDetectedError,
    compare_header,
    read_header,
)
from recon.ingestion.integrity import compute_sha256, file_size_bytes
from recon.ingestion.pan import mask_mapping, mask_pans
from recon.ingestion.parsed_row import ParsedRow, ParseError
from recon.ingestion.parsers.camt053.parser import CAMT053Parser
from recon.ingestion.parsers.csv_parser import CSVParser, open_stream
from recon.ingestion.parsers.mt940.state_machine import MT940Parser
from recon.persistence.models import IngestionFile, StatementBalance
from recon.persistence.repositories.ingestion import IngestionRepository


@dataclass(frozen=True, slots=True)
class IngestionResult:
    ingestion_file_id: str
    record_count: int
    parsed_count: int
    error_count: int
    status: str
    pan_masked_count: int = 0
    format_change: FormatChange | None = None
    # One per statement in the file (a CAMT.053 message may carry several).
    balance_checks: tuple[BalanceCheck, ...] = ()

    @property
    def balance_check(self) -> BalanceCheck | None:
        """The check that matters most: the first that fails, else the first."""
        failing = next((c for c in self.balance_checks if not c.balanced), None)
        return failing or (self.balance_checks[0] if self.balance_checks else None)


def ingest_batch_size() -> int:
    """Rows handled at a time; bounds the memory a file of any size needs (A6.1, Day 6)."""
    return max(1, int(os.environ.get("INGEST_BATCH_SIZE", DEFAULT_BATCH_SIZE)))


def batches(items: Iterable[T], size: int) -> Iterator[list[T]]:
    """Consecutive lists of at most `size` items, without ever holding more than one."""
    batch: list[T] = []
    for item in items:
        batch.append(item)
        if len(batch) >= size:
            yield batch
            batch = []
    if batch:
        yield batch


@dataclass(frozen=True, slots=True)
class _Parsed:
    rows: Iterable[ParsedRow]
    balance_checks: tuple[BalanceCheck, ...] = ()
    format_change: FormatChange | None = None


DEFAULT_BATCH_SIZE = 10_000
T = TypeVar("T")


class UnsupportedFormatError(ValueError):
    """Raised when ingest_file is asked to handle a format_type this
    service has no dispatch entry for."""


class IngestionService:
    _SUPPORTED_FORMATS = ("CSV", "MT940", "CAMT053")

    def __init__(self, session: Session, ingested_by: str) -> None:
        self._session = session
        self._repository = IngestionRepository(session)
        self._ingested_by = ingested_by

    def ingest_file(
        self, path: Path, config: BankConfig, format_type: str, *, now: datetime | None = None
    ) -> IngestionResult:
        """`now` is the moment of ingestion (the wall clock unless the caller has its own).

        Dispatches to the correct parser and stream-opening mode for
        format_type. format_type is passed explicitly rather than
        inferred from config.supported_formats, since a bank config may
        legitimately support more than one format (see axis.v1.yaml,
        which supports both CSV and MT940) — the caller decides which
        format this particular file is."""
        if format_type not in self._SUPPORTED_FORMATS:
            raise UnsupportedFormatError(
                f"{format_type!r} is not supported; expected one of {self._SUPPORTED_FORMATS}"
            )
        if format_type not in config.supported_formats:
            raise UnsupportedFormatError(
                f"{config.bank_code}'s configuration does not list {format_type!r} "
                f"among its supported_formats ({config.supported_formats})"
            )

        ingested_at = now or datetime.now(UTC)
        with self._open_rows(path, config, format_type) as parsed:
            content_sha256 = compute_sha256(path)
            ingestion_file = self._repository.create_ingestion_file(
                bank_code=config.bank_code,
                format_type=format_type,
                original_filename=path.name,
                content_sha256=content_sha256,
                size_bytes=file_size_bytes(path),
                ingested_by=self._ingested_by,
                ingested_at=ingested_at,
            )
            result, masked = self._persist_rows(ingestion_file, parsed.rows, format_type)
        for check in parsed.balance_checks:
            self._persist_balance(ingestion_file, check)
        return replace(
            result,
            pan_masked_count=masked,
            format_change=parsed.format_change,
            balance_checks=parsed.balance_checks,
        )

    @staticmethod
    def _mask_pans(rows: list[ParsedRow]) -> tuple[list[ParsedRow], int]:
        """Masks card numbers in every text value of every row before anything is
        stored (AE-26). Error details are masked too: they quote the offending value."""
        masked_total = 0
        out: list[ParsedRow] = []
        for row in rows:
            raw_fields, raw_count = mask_mapping(row.raw_fields)
            mapped, mapped_count = mask_mapping(row.mapped)
            errors: list[ParseError] = []
            error_count = 0
            for error in row.errors:
                detail = mask_pans(error.detail)
                error_count += detail.masked_count
                errors.append(replace(error, detail=detail.text))
            # The same card number shows up in the raw text and in its mapped field; it is
            # one number, so a row counts the larger of the two, not their sum.
            count = max(raw_count, mapped_count) + error_count
            masked_total += count
            out.append(
                replace(row, raw_fields=raw_fields, mapped=mapped, errors=errors) if count else row
            )
        return out, masked_total

    def _persist_balance(self, ingestion_file: IngestionFile, check: BalanceCheck) -> None:
        balances = check.balances
        self._session.add(
            StatementBalance(
                ingestion_file_id=ingestion_file.id,
                bank_code=ingestion_file.bank_code,
                statement_ref=balances.statement_ref,
                account=balances.account,
                currency=balances.currency,
                opening_minor=balances.opening_minor,
                closing_minor=balances.closing_minor,
                computed_closing_minor=check.computed_closing_minor,
                net_entries_minor=check.net_entries_minor,
                difference_minor=check.difference_minor,
                entry_count=check.entry_count,
                unparseable_entries=check.unparseable_entries,
                balanced=check.balanced,
                opening_date=balances.opening_date,
                closing_date=balances.closing_date,
            )
        )
        self._session.flush()

    @contextmanager
    def _open_rows(self, path: Path, config: BankConfig, format_type: str) -> Iterator[_Parsed]:
        """Yields the file's rows. A CSV is read as a stream, row by row, while the caller
        consumes it (so a file of a million rows is never in memory at once); the header check
        happens first, so a changed layout is refused before anything is stored."""
        if format_type == "CSV":
            if config.csv is None:
                raise ValueError(f"{config.bank_code}: no CSV configuration present")
            with open_stream(path, config.csv) as stream:
                change = compare_header(config, read_header(stream, config))
                if change.blocks_ingestion:
                    raise FormatChangeDetectedError(config.bank_code, change)
                yield _Parsed(
                    CSVParser().parse(stream, config),
                    format_change=change if change.has_drift else None,
                )
            return

        if format_type == "MT940":
            if config.mt940 is None:
                raise ValueError(f"{config.bank_code}: no MT940 configuration present")
            with path.open("r", encoding="utf-8") as stream:
                header, rows = MT940Parser().parse_with_header(stream, config)
            statement = mt940_balances(header, config.mt940.decimal_separator)
            check = (
                check_statement(statement, rows, config.mt940.decimal_separator)
                if statement
                else None
            )
            yield _Parsed(rows, balance_checks=(check,) if check else ())
            return

        if format_type == "CAMT053":
            with path.open("rb") as binary_stream:
                camt_statements = CAMT053Parser().parse_statements(binary_stream)
            checks = []
            for st in camt_statements:
                camt_balance = camt_balances(st.header)
                if camt_balance is not None:
                    checks.append(check_statement(camt_balance, st.rows))
            yield _Parsed(
                [row for st in camt_statements for row in st.rows],
                balance_checks=tuple(checks),
            )
            return

        # Unreachable given the check in ingest_file, but kept explicit
        # rather than relying on that earlier check alone.
        raise UnsupportedFormatError(f"no parser dispatch for {format_type!r}")

    def _persist_rows(
        self, ingestion_file: IngestionFile, rows: Iterable[ParsedRow], format_type: str
    ) -> tuple[IngestionResult, int]:
        """Masks and stores the rows one batch at a time. Returns the result and the number of
        card numbers masked."""
        ingested_on = ingestion_file.ingested_at.astimezone(UTC).date()
        error_count = 0
        parsed_count = 0
        masked_total = 0

        for raw_chunk in batches(rows, ingest_batch_size()):
            chunk, masked = self._mask_pans(raw_chunk)
            masked_total += masked
            batch: list[dict[str, Any]] = []
            for row in chunk:
                if row.is_valid:
                    parsed_count += 1
                else:
                    error_count += 1
                batch.append(
                    {
                        "ingestion_file_id": ingestion_file.id,
                        "ingested_on": ingested_on,
                        "bank_code": ingestion_file.bank_code,
                        "format_type": format_type,
                        "source_line_no": row.line_no,
                        "raw_payload": self._row_to_payload(row),
                        "parse_status": "PARSED" if row.is_valid else "QUARANTINED",
                        "parse_errors": self._errors_to_payload(row) if not row.is_valid else None,
                    }
                )
            self._repository.add_raw_transactions(batch)

        total = parsed_count + error_count
        file_status = (
            "PARSED" if error_count == 0 else "PARTIALLY_PARSED" if parsed_count else "FAILED"
        )
        self._repository.update_file_status(
            ingestion_file,
            status=file_status,
            record_count=total,
            parse_error_count=error_count,
        )
        return (
            IngestionResult(
                ingestion_file_id=str(ingestion_file.id),
                record_count=total,
                parsed_count=parsed_count,
                error_count=error_count,
                status=file_status,
            ),
            masked_total,
        )

    @staticmethod
    def _row_to_payload(row: ParsedRow) -> dict[str, object]:
        return {
            "raw_fields": row.raw_fields,
            "mapped": row.mapped,
        }

    @staticmethod
    def _errors_to_payload(row: ParsedRow) -> dict[str, object]:
        return {
            "errors": [
                {"code": str(e.code), "field": e.field, "detail": e.detail} for e in row.errors
            ]
        }
