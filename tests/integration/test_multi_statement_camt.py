"""A CAMT.053 message with several statements: every one is ingested, and each statement's
balance is stored and checked against that statement's own entries."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from recon.ingestion.pipeline import IngestionPipeline
from recon.persistence.models import Alert, NormalisedTransaction, StatementBalance
from recon.runs.settings import default_settings

_NS = "urn:iso:std:iso:20022:tech:xsd:camt.053.001.02"


def _entry(ref: str, amount: str) -> str:
    return (
        f'<Ntry><Amt Ccy="INR">{amount}</Amt><CdtDbtInd>CRDT</CdtDbtInd><Sts>BOOK</Sts>'
        "<BookgDt><Dt>2026-03-15</Dt></BookgDt><ValDt><Dt>2026-03-15</Dt></ValDt>"
        f"<NtryDtls><TxDtls><Refs><EndToEndId>{ref}</EndToEndId></Refs></TxDtls></NtryDtls></Ntry>"
    )


def _stmt(stmt_id: str, account: str, closing: str, entries: str) -> str:
    bal = '<Bal><Tp><CdOrPrtry><Cd>{}</Cd></CdOrPrtry></Tp><Amt Ccy="INR">{}</Amt>'
    bal += "<CdtDbtInd>CRDT</CdtDbtInd><Dt><Dt>2026-03-15</Dt></Dt></Bal>"
    return (
        f"<Stmt><Id>{stmt_id}</Id><Acct><Id><IBAN>{account}</IBAN></Id></Acct>"
        + bal.format("OPBD", "0.00")
        + bal.format("CLBD", closing)
        + entries
        + "</Stmt>"
    )


def test_each_statement_is_ingested_and_balance_checked_on_its_own(
    db_session: Session, tmp_path: Path
) -> None:
    xml = (
        f'<?xml version="1.0"?><Document xmlns="{_NS}"><BkToCstmrStmt>'
        "<GrpHdr><MsgId>M1</MsgId></GrpHdr>"
        + _stmt("S1", "IN-ACC-1", "300.00", _entry("MS-1", "100.00") + _entry("MS-2", "200.00"))
        + _stmt("S2", "IN-ACC-2", "999.00", _entry("MS-3", "50.00"))  # does not add up
        + "</BkToCstmrStmt></Document>"
    ).encode()
    path = tmp_path / "multi.xml"
    path.write_bytes(xml)
    settings = default_settings()

    outcome = IngestionPipeline(db_session, settings, "test").process(
        path=path,
        display_name="multi.xml",
        sha256=hashlib.sha256(xml).hexdigest(),
        size_bytes=len(xml),
        config=settings.banks["KOTAK"],
        format_type="CAMT053",
        source="EXTERNAL",
        now=datetime(2026, 3, 16, 12, 0, tzinfo=UTC),
    )

    assert outcome.result.record_count == 3  # nothing from the second statement was dropped
    assert [c.balanced for c in outcome.result.balance_checks] == [True, False]
    assert outcome.result.balance_check is not None and not outcome.result.balance_check.balanced
    refs = set(
        db_session.scalars(
            select(NormalisedTransaction.normalised_reference).where(
                NormalisedTransaction.ingestion_file_id == outcome.file_row.id
            )
        )
    )
    assert refs == {"MS1", "MS2", "MS3"}
    rows = db_session.scalars(
        select(StatementBalance)
        .where(StatementBalance.ingestion_file_id == outcome.file_row.id)
        .order_by(StatementBalance.account)
    ).all()
    assert [(r.account, r.balanced) for r in rows] == [("IN-ACC-1", True), ("IN-ACC-2", False)]
    alerts = db_session.scalar(
        select(func.count()).select_from(Alert).where(Alert.alert_type == "BALANCE_MISMATCH")
    )
    assert alerts == 1
