"""The exception work list: search, order, deadline buckets, bulk assignment; the records on a
match; and the summary figures the overview leads with."""

from __future__ import annotations

import csv
import io
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from recon.api.deps import get_db, get_now
from recon.api.main import app
from recon.audit.chains import EXCEPTIONS_CHAIN
from recon.audit.verifier import verify_chain
from recon.persistence.models import ApiKey, AuditLog, ReconException
from recon.security.api_keys import generate_api_key, hash_api_key
from tests.integration.factories import make_ingestion_file, make_pending_review_pair, make_txn

_NOW = datetime(2026, 3, 16, 12, 0, tzinfo=UTC)
_URL = "/api/v1/exceptions"


@pytest.fixture()
def client(db_session: Session) -> Iterator[TestClient]:
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_now] = lambda: _NOW
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def _headers(session: Session, role: str = "ANALYST") -> dict[str, str]:
    raw = generate_api_key()
    session.add(ApiKey(key_hash=hash_api_key(raw), name=f"k-{uuid.uuid4().hex[:8]}", role=role))
    session.flush()
    return {"X-API-Key": raw}


def _exc(session: Session, **overrides: Any) -> ReconException:
    values: dict[str, Any] = {
        "dedupe_key": uuid.uuid4().hex,
        "category": "MISSING_INTERNAL",
        "severity": "HIGH",
        "status": "OPEN",
        "assigned_tier": 2,
        "bank_code": "HDFC",
        "affected_records": {},
        "suggested_resolution": "x",
        "rationale": "y",
        "created_at": _NOW - timedelta(days=1),
        "sla_deadline": _NOW + timedelta(hours=2),
    }
    row = ReconException(**{**values, **overrides})
    session.add(row)
    session.flush()
    return row


def _ids(client: TestClient, headers: dict[str, str], **params: object) -> list[str]:
    response = client.get(_URL, params=params, headers=headers)
    assert response.status_code == 200, response.text
    return [item["id"] for item in response.json()["items"]]


def test_search_finds_an_exception_by_part_of_its_payment_reference(
    client: TestClient, db_session: Session
) -> None:
    headers = _headers(db_session)
    file = make_ingestion_file(db_session)
    txn = make_txn(file.id, normalised_reference="NHAC22B9GGJN", counterparty_name="ACME LTD")
    db_session.add(txn)
    db_session.flush()
    wanted = _exc(db_session, affected_records={"normalised_transaction_ids": [str(txn.id)]})
    _exc(db_session)

    row = client.get(_URL, params={"q": " c22b9g "}, headers=headers).json()["items"]
    assert [r["id"] for r in row] == [str(wanted.id)]
    assert (row[0]["reference"], row[0]["counterparty_name"]) == ("NHAC22B9GGJN", "ACME LTD")
    assert _ids(client, headers, q=str(wanted.id)[:8]) == [str(wanted.id)]
    # wildcards are text, not patterns
    assert _ids(client, headers, q="%") == []
    assert _ids(client, headers, q="NHAC_2") == []


def test_a_row_with_no_payment_behind_it_has_no_reference(
    client: TestClient, db_session: Session
) -> None:
    _exc(db_session, affected_records={"line_numbers": [4]})
    row = client.get(_URL, headers=_headers(db_session)).json()["items"][0]
    assert (row["reference"], row["counterparty_name"]) == (None, None)


def test_the_list_sorts_by_deadline_value_or_age(client: TestClient, db_session: Session) -> None:
    headers = _headers(db_session)
    late = _exc(db_session, sla_deadline=_NOW - timedelta(hours=1), financial_impact_inr_minor=100)
    rich = _exc(db_session, financial_impact_inr_minor=900, created_at=_NOW - timedelta(days=9))
    bare = _exc(db_session, sla_deadline=_NOW + timedelta(days=2), created_at=_NOW)

    assert _ids(client, headers) == [str(late.id), str(rich.id), str(bare.id)]
    assert _ids(client, headers, sort="value") == [str(rich.id), str(late.id), str(bare.id)]
    assert _ids(client, headers, sort="newest") == [str(bare.id), str(late.id), str(rich.id)]
    assert client.get(_URL, params={"sort": "x"}, headers=headers).status_code == 422


def test_deadline_buckets_do_not_overlap_and_agree_with_the_summary(
    client: TestClient, db_session: Session
) -> None:
    headers = _headers(db_session)
    hours = {"overdue": [-30, -1], "next_4h": [0, 4], "next_24h": [5, 24], "later": [25]}
    expected = {
        bucket: {
            str(
                _exc(
                    db_session,
                    sla_deadline=_NOW + timedelta(hours=h),
                    financial_impact_inr_minor=1_000,
                ).id
            )
            for h in offsets
        }
        for bucket, offsets in hours.items()
    }
    done = _exc(
        db_session,
        status="RESOLVED",
        sla_deadline=_NOW - timedelta(days=1),
        financial_impact_inr_minor=5_000,
    )
    for bucket, ids in expected.items():
        assert set(_ids(client, headers, sla=bucket)) == ids

    assert str(done.id) in _ids(client, headers)
    assert str(done.id) not in _ids(client, headers, open_only="true")

    summary = client.get("/api/v1/dashboard/summary", headers=headers).json()
    assert summary["open_by_deadline"] == {b: len(h) for b, h in hours.items()}
    assert summary["open_value_inr_minor"] == 7_000


def test_the_export_applies_the_same_filters(client: TestClient, db_session: Session) -> None:
    headers = _headers(db_session)
    late = _exc(db_session, sla_deadline=_NOW - timedelta(hours=1))
    _exc(db_session)
    text = client.get(f"{_URL}/export", params={"sla": "overdue"}, headers=headers).text
    assert [r["id"] for r in csv.DictReader(io.StringIO(text))] == [str(late.id)]


def test_bulk_assign_hands_over_what_it_can_and_names_what_it_cannot(
    client: TestClient, db_session: Session
) -> None:
    one, two = _exc(db_session), _exc(db_session)
    closed = _exc(db_session, status="RESOLVED")
    missing = uuid.uuid4()
    body = {
        "exception_ids": [str(i) for i in (one.id, two.id, two.id, closed.id, missing)],
        "assignee": "priya",
        "note": "morning split",
    }
    response = client.post(f"{_URL}/assign", json=body, headers=_headers(db_session))
    assert response.status_code == 200
    out = response.json()
    assert set(out["assigned"]) == {str(one.id), str(two.id)}
    assert {r["exception_id"]: r["reason"] for r in out["refused"]} == {
        str(closed.id): "this exception is already resolved",
        str(missing): "exception not found",
    }
    for row in (one, two):
        db_session.refresh(row)
        assert row.assigned_to == "priya"
    entries = db_session.scalars(select(AuditLog).where(AuditLog.action_type == "ASSIGN")).all()
    assert [e.rationale for e in entries] == ["morning split", "morning split"]
    assert verify_chain(db_session, EXCEPTIONS_CHAIN).ok


def test_bulk_assign_is_refused_for_a_viewer_and_for_an_empty_list(
    client: TestClient, db_session: Session
) -> None:
    body = {"exception_ids": [str(_exc(db_session).id)], "assignee": "priya"}
    viewer = _headers(db_session, "VIEWER")
    assert client.post(f"{_URL}/assign", json=body, headers=viewer).status_code == 403
    analyst = _headers(db_session)
    empty = {"exception_ids": [], "assignee": "priya"}
    assert client.post(f"{_URL}/assign", json=empty, headers=analyst).status_code == 422


def test_a_match_waiting_for_review_carries_both_records(
    client: TestClient, db_session: Session
) -> None:
    internal, external, match = make_pending_review_pair(db_session)
    response = client.get("/api/v1/matches", headers=_headers(db_session, "VIEWER"))
    (item,) = response.json()["items"]
    assert item["id"] == str(match.id)
    assert item["internal"]["id"] == str(internal.id)
    assert item["external"]["id"] == str(external.id)
    assert "counterparty_account" not in item["internal"]


def test_the_trend_length_can_be_chosen(client: TestClient, db_session: Session) -> None:
    headers = _headers(db_session)
    url = "/api/v1/dashboard/summary"
    assert len(client.get(url, headers=headers).json()["daily_trend"]) == 7
    month = client.get(url, params={"days": 30}, headers=headers).json()["daily_trend"]
    assert (len(month), month[-1]["day"]) == (30, "2026-03-16")
    assert client.get(url, params={"days": 400}, headers=headers).status_code == 422


def test_each_bank_says_what_is_still_open_and_how_current_it_is(
    client: TestClient, db_session: Session
) -> None:
    file = make_ingestion_file(db_session)
    db_session.add(make_txn(file.id, source="EXTERNAL", bank_code="HDFC"))
    due = _NOW + timedelta(hours=1)
    _exc(db_session, sla_deadline=due, financial_impact_inr_minor=2_500)
    _exc(db_session, status="RESOLVED", sla_deadline=_NOW, financial_impact_inr_minor=9_000)
    banks = client.get("/api/v1/dashboard/banks", headers=_headers(db_session)).json()["banks"]
    by_code = {b["bank_code"]: b for b in banks}
    hdfc, sbi = by_code["HDFC"], by_code["SBI"]
    assert hdfc["open_value_inr_minor"] == 2_500
    assert datetime.fromisoformat(hdfc["next_deadline"]) == due
    assert hdfc["last_statement_day"] == "2026-03-15"
    assert (sbi["open_value_inr_minor"], sbi["next_deadline"], sbi["last_statement_day"]) == (
        0,
        None,
        None,
    )
