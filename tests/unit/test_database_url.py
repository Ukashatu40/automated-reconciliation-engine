"""The address a hosted database gives out must work as it is pasted."""

from __future__ import annotations

import pytest
from sqlalchemy.engine import make_url

from recon.persistence.url import database_url, with_driver


@pytest.mark.parametrize("scheme", ["postgres", "postgresql", "postgresql+psycopg"])
def test_every_usual_scheme_gets_the_installed_driver(scheme: str) -> None:
    url = make_url(with_driver(f"{scheme}://u:p%25w@ep-x.neon.tech/neondb?sslmode=require"))
    assert url.drivername == "postgresql+psycopg"
    assert (url.password, url.host, url.query["sslmode"]) == ("p%w", "ep-x.neon.tech", "require")


def test_an_explicit_other_driver_is_left_alone() -> None:
    assert with_driver("postgresql+asyncpg://h/d") == "postgresql+asyncpg://h/d"


@pytest.mark.parametrize("value", [None, "", "  "])
def test_unset_and_blank_are_the_same(monkeypatch: pytest.MonkeyPatch, value: str | None) -> None:
    if value is None:
        monkeypatch.delenv("DATABASE_URL", raising=False)
    else:
        monkeypatch.setenv("DATABASE_URL", value)
    assert database_url() is None
