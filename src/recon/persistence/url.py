# src/recon/persistence/url.py
"""The database URL, in the form SQLAlchemy needs."""

from __future__ import annotations

import os

_DRIVER = "postgresql+psycopg://"


def with_driver(url: str) -> str:
    """Hosted databases hand out postgres:// or postgresql:// addresses. SQLAlchemy would read
    those as the psycopg2 driver, which is not installed."""
    for scheme in ("postgresql://", "postgres://"):
        if url.startswith(scheme):
            return _DRIVER + url[len(scheme) :]
    return url


def database_url() -> str | None:
    """DATABASE_URL, or None when it is unset or blank."""
    url = os.environ.get("DATABASE_URL", "").strip()
    return with_driver(url) if url else None
