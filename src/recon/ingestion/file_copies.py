# src/recon/ingestion/file_copies.py
"""A second copy of each uploaded file, in the database.

Off by default: the copy on disk is enough where the disk lasts. Many hosts wipe it on every
restart, and then every file would be reported missing the next time it is verified.
"""

from __future__ import annotations

import gzip
import hashlib
import os
import uuid
from pathlib import Path

from sqlalchemy.orm import Session

from recon.persistence.models import StoredFile

ENV_VAR = "RECON_KEEP_FILES_IN_DATABASE"


def enabled() -> bool:
    return os.environ.get(ENV_VAR, "").strip().lower() in {"1", "true", "yes"}


def keep(session: Session, ingestion_file_id: uuid.UUID, path: Path) -> None:
    """Adds the copy to the caller's transaction, so it exists exactly when the file row does."""
    session.add(
        StoredFile(
            ingestion_file_id=ingestion_file_id, content_gzip=gzip.compress(path.read_bytes())
        )
    )


def sha256_of_copy(session: Session, ingestion_file_id: uuid.UUID) -> str | None:
    copy = session.get(StoredFile, ingestion_file_id)
    return None if copy is None else hashlib.sha256(gzip.decompress(copy.content_gzip)).hexdigest()
