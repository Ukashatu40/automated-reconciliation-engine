# src/recon/persistence/models/stored_file.py
"""ORM model for the optional second copy of an uploaded file."""

from __future__ import annotations

import uuid

from sqlalchemy import ForeignKey, LargeBinary
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from recon.persistence.models.base import Base


class StoredFile(Base):
    """The gzipped bytes of an uploaded file, kept when RECON_KEEP_FILES_IN_DATABASE is on:
    for hosts whose disk is wiped on every restart."""

    __tablename__ = "stored_files"

    ingestion_file_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("ingestion_files.id"), primary_key=True
    )
    content_gzip: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
