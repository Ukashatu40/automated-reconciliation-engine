"""CAMT.053 as banks really send it: a Document wrapper, other versions of the namespace,
several statements per message, and references that are not an end-to-end id. The parser used to
accept only a bare BkToCstmrStmt in the 001.08 namespace and silently read only the first Stmt."""

from __future__ import annotations

import io

import pytest

from recon.config.registry import default_bank_configs
from recon.ingestion.balances import camt_balances, check_statement
from recon.ingestion.parsers.camt053.parser import CAMT053ParseError, CAMT053Parser

_NS08 = "urn:iso:std:iso:20022:tech:xsd:camt.053.001.08"


def _entry(ref_xml: str, amount: str = "100.00", booking: str = "<Dt>2026-03-15</Dt>") -> str:
    return (
        f'<Ntry><Amt Ccy="INR">{amount}</Amt><CdtDbtInd>CRDT</CdtDbtInd><Sts>BOOK</Sts>'
        f"<BookgDt>{booking}</BookgDt><ValDt><Dt>2026-03-16</Dt></ValDt>"
        f"<NtryDtls><TxDtls>{ref_xml}</TxDtls></NtryDtls></Ntry>"
    )


def _stmt(stmt_id: str, account: str, opening: str, closing: str, entries: str) -> str:
    return (
        f"<Stmt><Id>{stmt_id}</Id><Acct><Id><IBAN>{account}</IBAN></Id></Acct>"
        f'<Bal><Tp><CdOrPrtry><Cd>OPBD</Cd></CdOrPrtry></Tp><Amt Ccy="INR">{opening}</Amt>'
        "<CdtDbtInd>CRDT</CdtDbtInd><Dt><Dt>2026-03-15</Dt></Dt></Bal>"
        f'<Bal><Tp><CdOrPrtry><Cd>CLBD</Cd></CdOrPrtry></Tp><Amt Ccy="INR">{closing}</Amt>'
        "<CdtDbtInd>CRDT</CdtDbtInd><Dt><Dt>2026-03-15</Dt></Dt></Bal>"
        f"{entries}</Stmt>"
    )


def _doc(body: str, namespace: str = _NS08, wrapped: bool = True) -> bytes:
    message = f"<BkToCstmrStmt><GrpHdr><MsgId>M1</MsgId></GrpHdr>{body}</BkToCstmrStmt>"
    xml = (
        f'<Document xmlns="{namespace}">{message}</Document>'
        if wrapped
        else (message.replace("<BkToCstmrStmt>", f'<BkToCstmrStmt xmlns="{namespace}">', 1))
    )
    return ('<?xml version="1.0" encoding="UTF-8"?>' + xml).encode()


def _parse(data: bytes):  # type: ignore[no-untyped-def]
    return CAMT053Parser().parse_statements(io.BytesIO(data))


E2E = "<Refs><EndToEndId>E2E-1</EndToEndId></Refs>"


def test_a_document_wrapped_message_is_read() -> None:
    statements = _parse(_doc(_stmt("S1", "IN001", "0.00", "100.00", _entry(E2E))))
    assert len(statements) == 1 and statements[0].rows[0].mapped["reference"] == "E2E-1"


def test_the_bare_form_is_still_read() -> None:
    statements = _parse(_doc(_stmt("S1", "IN001", "0.00", "100.00", _entry(E2E)), wrapped=False))
    assert statements[0].rows[0].is_valid


@pytest.mark.parametrize("version", ["02", "04", "08", "10"])
def test_any_camt_053_version_of_the_namespace_is_accepted(version: str) -> None:
    ns = f"urn:iso:std:iso:20022:tech:xsd:camt.053.001.{version}"
    statements = _parse(_doc(_stmt("S1", "IN001", "0.00", "100.00", _entry(E2E)), namespace=ns))
    assert statements[0].rows[0].mapped["amount"] == "100.00"


@pytest.mark.parametrize(
    "namespace",
    [
        "urn:iso:std:iso:20022:tech:xsd:camt.052.001.08",
        "urn:example:other",
        "urn:iso:std:iso:20022:tech:xsd:camt.053.001.8",
    ],
)
def test_a_different_message_type_or_a_malformed_namespace_is_refused(namespace: str) -> None:
    with pytest.raises(CAMT053ParseError, match=r"does not look like a CAMT\.053"):
        _parse(_doc(_stmt("S1", "IN001", "0.00", "100.00", _entry(E2E)), namespace=namespace))


def test_every_statement_in_the_message_is_read_not_just_the_first() -> None:
    body = _stmt("S1", "IN001", "0.00", "100.00", _entry(E2E)) + _stmt(
        "S2",
        "IN002",
        "0.00",
        "300.00",
        _entry("<Refs><EndToEndId>E2E-2</EndToEndId></Refs>", "100.00")
        + _entry("<Refs><EndToEndId>E2E-3</EndToEndId></Refs>", "200.00"),
    )
    statements = _parse(_doc(body))
    assert [len(s.rows) for s in statements] == [1, 2]
    assert [s.header.account_id for s in statements] == ["IN001", "IN002"]
    lines = [r.line_no for s in statements for r in s.rows]
    assert lines == [1, 2, 3]  # numbered across the file, so line numbers stay unique


def test_parse_with_header_returns_the_first_header_and_every_row() -> None:
    body = _stmt("S1", "IN001", "0.00", "100.00", _entry(E2E)) + _stmt(
        "S2", "IN002", "0.00", "100.00", _entry("<Refs><EndToEndId>E2E-2</EndToEndId></Refs>")
    )
    header, rows = CAMT053Parser().parse_with_header(
        io.BytesIO(_doc(body)), default_bank_configs()["KOTAK"]
    )
    assert header.account_id == "IN001" and len(rows) == 2


def test_each_statements_balance_is_checked_against_its_own_entries() -> None:
    good = _stmt("S1", "IN001", "0.00", "100.00", _entry(E2E))
    bad = _stmt(
        "S2", "IN002", "0.00", "999.00", _entry("<Refs><EndToEndId>E2E-2</EndToEndId></Refs>")
    )
    checks = []
    for statement in _parse(_doc(good + bad)):
        balances = camt_balances(statement.header)
        assert balances is not None
        checks.append(check_statement(balances, statement.rows))
    assert [c.balanced for c in checks] == [True, False]


@pytest.mark.parametrize(
    ("refs", "expected"),
    [
        ("<Refs><EndToEndId>NOTPROVIDED</EndToEndId><TxId>TX-9</TxId></Refs>", "TX-9"),
        (
            "<Refs><EndToEndId>NOTPROVIDED</EndToEndId><AcctSvcrRef>ASR-7</AcctSvcrRef></Refs>",
            "ASR-7",
        ),
        ("<Refs><EndToEndId>real-1</EndToEndId><TxId>TX-9</TxId></Refs>", "real-1"),
    ],
)
def test_a_reference_falls_back_past_notprovided(refs: str, expected: str) -> None:
    statements = _parse(_doc(_stmt("S1", "IN001", "0.00", "100.00", _entry(refs))))
    assert statements[0].rows[0].mapped["reference"] == expected


def test_the_entry_reference_is_the_last_resort() -> None:
    entry = _entry("<Refs><EndToEndId>NOTPROVIDED</EndToEndId></Refs>").replace(
        "<Amt", "<NtryRef>NR-5</NtryRef><Amt", 1
    )
    statements = _parse(_doc(_stmt("S1", "IN001", "0.00", "100.00", entry)))
    assert statements[0].rows[0].mapped["reference"] == "NR-5"


def test_a_booking_date_time_keeps_its_date() -> None:
    entry = _entry(E2E, booking="<DtTm>2026-03-15T23:40:00+05:30</DtTm>")
    statements = _parse(_doc(_stmt("S1", "IN001", "0.00", "100.00", entry)))
    assert statements[0].rows[0].mapped["txn_date"] == "2026-03-15"


def test_a_message_with_no_statement_is_refused() -> None:
    with pytest.raises(CAMT053ParseError, match="Stmt"):
        _parse(_doc(""))
