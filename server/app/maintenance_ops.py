"""The maintenance operations offered in Settings → Server Admin, in panel order."""

from __future__ import annotations

from . import (
    authors_clean,
    db_backup,
    duplicates,
    metadata_fill,
    metadata_refresh,
    pdf_check,
    repo_find,
    tags_clean,
    trash_empty,
)
from .maintenance import Op

OPS: list[Op] = [
    duplicates.OP,
    metadata_fill.OP,
    metadata_refresh.OP,
    repo_find.OP,
    pdf_check.OP,
    db_backup.OP,
    authors_clean.OP,
    tags_clean.OP,
    trash_empty.OP,
]
