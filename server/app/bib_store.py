"""BibTeX fields and the metadata source of each paper (web-only, per library).

linXiv's `paper repair` stores title, authors, date, abstract, category (the
journal), DOI and URL only; nothing else a `.bib` entry needs (volume, pages,
publisher, entry type...) has a CLI command. Those fields live here, in
`<library data dir>/linxiv-web-bib.db`, one row per paper keyed by `source_id`
(which `paper repair` never changes). A paper with no row has every field null.

The row also records where the paper's metadata last came from
(`metadata_source`, `metadata_ref`: the source's own id for it, a DOI, arXiv id,
PMID or OpenAlex work id), so "Refresh metadata" asks that source again.

A second table, `paper_repo`, holds each paper's code and data repository
links (app/repo_url.py), typed in by hand or found by app/repo_detect.py. A
found link is a `candidate` until someone confirms or rejects it; rejected
links stay, so a later search does not offer them again, until restored one by
one or all reset (Settings → Library → Repository links). `paper_repo_check`
records when a paper was last searched.

The CLI does not know this file: merges, hard deletes and backups update it
here (routes/duplicates.py, routes/trash.py, trash_empty.py, db_backup.py).
"""

from __future__ import annotations

import asyncio
import re
import sqlite3
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .libraries import Library

FILE = "linxiv-web-bib.db"
# BibTeX fields not held by linXiv itself, in the order a `.bib` entry lists them.
# title, author, journal (category), year, doi and url come from the CLI record.
BIB_FIELDS = (
    "entry_type",
    "booktitle",
    "editor",
    "edition",
    "series",
    "volume",
    "number",
    "chapter",
    "pages",
    "month",
    "publisher",
    "address",
    "school",
    "institution",
    "organization",
    "howpublished",
    "note",
    "issn",
    "isbn",
    "eprint",
    "archive_prefix",
    "primary_class",
)
SOURCE_COLUMNS = ("metadata_source", "metadata_ref", "metadata_fetched_at")
# Where metadata can come from. The first five can be asked again by id
# (maintenance "Refresh metadata"); the others cannot.
REFRESHABLE = ("crossref", "pubmed", "biorxiv", "arxiv", "openalex")
SOURCES = (*REFRESHABLE, "bibtex", "filename", "ai")
ENTRY_TYPES = (
    "article",
    "book",
    "booklet",
    "conference",
    "inbook",
    "incollection",
    "inproceedings",
    "manual",
    "mastersthesis",
    "misc",
    "phdthesis",
    "proceedings",
    "techreport",
    "unpublished",
)
MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
MAX_VALUE = 2000

_COLUMNS = (*BIB_FIELDS, *SOURCE_COLUMNS)
_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS paper_bib (source_id TEXT PRIMARY KEY, "
    + ", ".join(f"{c} TEXT" for c in _COLUMNS)
    + ")"
)
# Built from the constant column names above, never from input.
_INSERT = (
    f"INSERT OR REPLACE INTO paper_bib (source_id, {', '.join(_COLUMNS)}) "  # noqa: S608
    f"VALUES ({', '.join('?' * (len(_COLUMNS) + 1))})"
)


def month(value: object) -> str | None:
    """BibTeX month macro (jan..dec) from 1-12, "05", "May" or "may"."""
    text = str(value or "").strip().lower()
    if text.isdigit() and 1 <= int(text) <= 12:
        return MONTHS[int(text) - 1]
    return text[:3] if text[:3] in MONTHS else None


def clean(fields: dict | None) -> dict[str, str]:
    """Known BIB_FIELDS with a non-blank single-line value; the rest dropped."""
    out: dict[str, str] = {}
    for key, value in (fields or {}).items():
        if key not in BIB_FIELDS or value is None or isinstance(value, bool):
            continue
        text = re.sub(r"\s+", " ", str(value)).strip()[:MAX_VALUE]
        if key == "month":
            text = month(text) or ""
        elif key == "entry_type":
            text = text.lower() if text.lower() in ENTRY_TYPES else ""
        if text:
            out[key] = text
    return out


def _path(lib: Library) -> Path:
    return lib.data_dir / FILE


# Repository links (code or data) per paper.
REPO_STATUSES = ("confirmed", "candidate", "rejected")
REPO_ORIGINS = (
    "manual",
    "pdf",
    "huggingface",
    "crossref",
    "datacite",
    "zenodo",
    "github",
    "citation_cff",
)
MAX_EVIDENCE = 300
_REPO_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS paper_repo (id INTEGER PRIMARY KEY, source_id TEXT NOT NULL, "
    "url TEXT NOT NULL, kind TEXT NOT NULL, host TEXT NOT NULL, origin TEXT NOT NULL, "
    "status TEXT NOT NULL, evidence TEXT, added_at TEXT NOT NULL, UNIQUE (source_id, url))"
)
_CHECK_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS paper_repo_check (source_id TEXT PRIMARY KEY, "
    "checked_at TEXT NOT NULL)"
)
_TABLES = ("paper_bib", "paper_repo", "paper_repo_check")


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(_SCHEMA)
    conn.execute(_REPO_SCHEMA)
    conn.execute(_CHECK_SCHEMA)
    return conn


def _row(r: sqlite3.Row) -> dict:
    return {
        "bib": {k: r[k] for k in BIB_FIELDS if r[k] is not None},
        "metadata_source": (
            {"source": r["metadata_source"], "ref": r["metadata_ref"]}
            if r["metadata_source"]
            else None
        ),
        "metadata_fetched_at": r["metadata_fetched_at"],
    }


def _get_many(path: Path, sids: list[str]) -> dict[str, dict]:
    if not sids or not path.is_file():
        return {}
    conn = _connect(path)
    try:
        out = {}
        for i in range(0, len(sids), 500):
            chunk = sids[i : i + 500]
            marks = ",".join("?" * len(chunk))
            # Only "?" placeholders are formatted in; the ids are bound.
            sql = f"SELECT * FROM paper_bib WHERE source_id IN ({marks})"  # noqa: S608
            for r in conn.execute(sql, chunk).fetchall():
                out[r["source_id"]] = _row(r)
        return out
    finally:
        conn.close()


def _all(path: Path) -> dict[str, dict]:
    if not path.is_file():
        return {}
    conn = _connect(path)
    try:
        return {r["source_id"]: _row(r) for r in conn.execute("SELECT * FROM paper_bib")}
    finally:
        conn.close()


def _upsert(
    path: Path,
    sid: str,
    fields: dict[str, str],
    source: str | None,
    ref: str | None,
    overwrite: bool,
    fetched_at: str | None,
) -> None:
    conn = _connect(path)
    try:
        with conn:
            current = conn.execute("SELECT * FROM paper_bib WHERE source_id = ?", (sid,)).fetchone()
            row = {c: (current[c] if current else None) for c in _COLUMNS}
            for key, value in fields.items():
                if overwrite or row[key] is None:
                    row[key] = value
            if source and (overwrite or not row["metadata_source"]):
                row["metadata_source"] = source
                row["metadata_ref"] = ref
                row["metadata_fetched_at"] = fetched_at
            conn.execute(_INSERT, (sid, *(row[c] for c in _COLUMNS)))
    finally:
        conn.close()


def _clear(path: Path, sid: str, keys: list[str]) -> None:
    keys = [k for k in keys if k in BIB_FIELDS]
    if not keys or not path.is_file():
        return
    conn = _connect(path)
    try:
        with conn:
            # `keys` are filtered to the constant BIB_FIELDS above.
            sets = ", ".join(f"{k} = NULL" for k in keys)
            conn.execute(f"UPDATE paper_bib SET {sets} WHERE source_id = ?", (sid,))  # noqa: S608
    finally:
        conn.close()


def _move(path: Path, loser: str, winner: str) -> None:
    if not path.is_file():
        return
    conn = _connect(path)
    try:
        with conn:
            # The winner keeps its own links; the loser's other links move over.
            conn.execute(
                "UPDATE OR IGNORE paper_repo SET source_id = ? WHERE source_id = ?",
                (winner, loser),
            )
            conn.execute("DELETE FROM paper_repo WHERE source_id = ?", (loser,))
            conn.execute("DELETE FROM paper_repo_check WHERE source_id = ?", (loser,))
            lose = conn.execute("SELECT * FROM paper_bib WHERE source_id = ?", (loser,)).fetchone()
            if lose is None:
                return
            win = conn.execute("SELECT * FROM paper_bib WHERE source_id = ?", (winner,)).fetchone()
            row = {c: (win[c] if win else None) for c in _COLUMNS}
            for c in BIB_FIELDS:
                if row[c] is None:
                    row[c] = lose[c]
            if not row["metadata_source"]:
                for c in SOURCE_COLUMNS:
                    row[c] = lose[c]
            conn.execute(_INSERT, (winner, *(row[c] for c in _COLUMNS)))
            conn.execute("DELETE FROM paper_bib WHERE source_id = ?", (loser,))
    finally:
        conn.close()


def _delete(path: Path, sids: list[str]) -> int:
    if not sids or not path.is_file():
        return 0
    conn = _connect(path)
    try:
        with conn:
            gone = 0
            for sid in sids:
                gone += conn.execute("DELETE FROM paper_bib WHERE source_id = ?", (sid,)).rowcount
                conn.execute("DELETE FROM paper_repo WHERE source_id = ?", (sid,))
                conn.execute("DELETE FROM paper_repo_check WHERE source_id = ?", (sid,))
            return gone
    finally:
        conn.close()


def _prune(path: Path, keep: set[str]) -> int:
    if not path.is_file():
        return 0
    conn = _connect(path)
    try:
        # Table names come from the constant _TABLES.
        found = {
            r["source_id"]
            for table in _TABLES
            for r in conn.execute(f"SELECT source_id FROM {table}")  # noqa: S608
        }
    finally:
        conn.close()
    return _delete(path, sorted(found - keep))


def _backup(path: Path, target: Path) -> bool:
    if not path.is_file():
        return False
    src = _connect(path)
    try:
        dst = sqlite3.connect(target)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    return True


def _repo_row(r: sqlite3.Row) -> dict:
    return {
        "id": r["id"],
        "url": r["url"],
        "kind": r["kind"],
        "host": r["host"],
        "origin": r["origin"],
        "status": r["status"],
        "evidence": r["evidence"],
        "added_at": r["added_at"],
    }


def _repos(path: Path, sids: list[str], statuses: tuple[str, ...]) -> dict[str, list[dict]]:
    if not sids or not path.is_file():
        return {}
    conn = _connect(path)
    try:
        out: dict[str, list[dict]] = {}
        for i in range(0, len(sids), 500):
            chunk = sids[i : i + 500]
            marks = ",".join("?" * len(chunk))
            smarks = ",".join("?" * len(statuses))
            # Only "?" placeholders are formatted in; values are bound.
            sql = (
                f"SELECT * FROM paper_repo WHERE source_id IN ({marks}) "  # noqa: S608
                f"AND status IN ({smarks}) ORDER BY kind, id"
            )
            for r in conn.execute(sql, [*chunk, *statuses]):
                out.setdefault(r["source_id"], []).append(_repo_row(r))
        return out
    finally:
        conn.close()


def _add_repos(path: Path, sid: str, links: list[dict], status: str, stamp: str) -> list[dict]:
    """Insert links not stored yet for the paper (any status); a manual link
    also confirms an existing candidate or rejected row. Returns new or changed rows."""
    conn = _connect(path)
    try:
        changed = []
        with conn:
            for link in links:
                cur = conn.execute(
                    "INSERT OR IGNORE INTO paper_repo "
                    "(source_id, url, kind, host, origin, status, evidence, added_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        sid,
                        link["url"],
                        link["kind"],
                        link["host"],
                        link["origin"],
                        status,
                        (link.get("evidence") or None) and link["evidence"][:MAX_EVIDENCE],
                        stamp,
                    ),
                )
                if not cur.rowcount and link["origin"] == "manual":
                    cur = conn.execute(
                        "UPDATE paper_repo SET status = ?, kind = ? "
                        "WHERE source_id = ? AND url = ? AND status != ?",
                        (status, link["kind"], sid, link["url"], status),
                    )
                if cur.rowcount:
                    r = conn.execute(
                        "SELECT * FROM paper_repo WHERE source_id = ? AND url = ?",
                        (sid, link["url"]),
                    ).fetchone()
                    changed.append(_repo_row(r))
        return changed
    finally:
        conn.close()


def _set_repo(path: Path, sid: str, repo_id: int, status: str | None, kind: str | None):
    if not path.is_file():
        return None
    conn = _connect(path)
    try:
        with conn:
            if status:
                conn.execute(
                    "UPDATE paper_repo SET status = ? WHERE id = ? AND source_id = ?",
                    (status, repo_id, sid),
                )
            if kind:
                conn.execute(
                    "UPDATE paper_repo SET kind = ? WHERE id = ? AND source_id = ?",
                    (kind, repo_id, sid),
                )
            r = conn.execute(
                "SELECT * FROM paper_repo WHERE id = ? AND source_id = ?", (repo_id, sid)
            ).fetchone()
        return _repo_row(r) if r else None
    finally:
        conn.close()


def _delete_repo(path: Path, sid: str, repo_id: int) -> bool:
    if not path.is_file():
        return False
    conn = _connect(path)
    try:
        with conn:
            cur = conn.execute(
                "DELETE FROM paper_repo WHERE id = ? AND source_id = ?", (repo_id, sid)
            )
        return cur.rowcount > 0
    finally:
        conn.close()


def _count_status(path: Path, status: str) -> int:
    if not path.is_file():
        return 0
    conn = _connect(path)
    try:
        return conn.execute(
            "SELECT COUNT(*) FROM paper_repo WHERE status = ?", (status,)
        ).fetchone()[0]
    finally:
        conn.close()


def _candidate_ids(path: Path) -> list[str]:
    if not path.is_file():
        return []
    conn = _connect(path)
    try:
        return [
            r[0]
            for r in conn.execute(
                "SELECT DISTINCT source_id FROM paper_repo WHERE status = 'candidate' "
                "ORDER BY source_id"
            )
        ]
    finally:
        conn.close()


def _papers_with(path: Path, url: str) -> list[str]:
    if not path.is_file():
        return []
    conn = _connect(path)
    try:
        return [
            r[0]
            for r in conn.execute(
                "SELECT source_id FROM paper_repo WHERE url = ? AND status = 'confirmed' "
                "ORDER BY source_id",
                (url,),
            )
        ]
    finally:
        conn.close()


def _reset_rejected(path: Path) -> int:
    if not path.is_file():
        return 0
    conn = _connect(path)
    try:
        with conn:
            return conn.execute("DELETE FROM paper_repo WHERE status = 'rejected'").rowcount
    finally:
        conn.close()


def _checked(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    conn = _connect(path)
    try:
        return {
            r["source_id"]: r["checked_at"]
            for r in conn.execute("SELECT source_id, checked_at FROM paper_repo_check")
        }
    finally:
        conn.close()


def _mark_checked(path: Path, sid: str, stamp: str) -> None:
    conn = _connect(path)
    try:
        with conn:
            conn.execute(
                "INSERT OR REPLACE INTO paper_repo_check (source_id, checked_at) VALUES (?, ?)",
                (sid, stamp),
            )
    finally:
        conn.close()


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


async def get(lib: Library, sid: str) -> dict:
    """{bib, metadata_source, metadata_fetched_at}; empty values when no row."""
    found = await asyncio.to_thread(_get_many, _path(lib), [sid])
    return found.get(sid) or {"bib": {}, "metadata_source": None, "metadata_fetched_at": None}


async def get_many(lib: Library, sids: Iterable[str]) -> dict[str, dict]:
    return await asyncio.to_thread(_get_many, _path(lib), list(dict.fromkeys(sids)))


async def all_rows(lib: Library) -> dict[str, dict]:
    return await asyncio.to_thread(_all, _path(lib))


async def upsert(
    lib: Library,
    sid: str,
    fields: dict | None,
    source: str | None = None,
    ref: str | None = None,
    overwrite: bool = True,
) -> None:
    """Store a paper's fields (cleaned) and, with `source`, where they came from.
    `overwrite=False` only fills fields (and the source) that are still null."""
    values = clean(fields)
    src = source if source in SOURCES else None
    if not values and not src:
        return
    ref_text = str(ref).strip()[:MAX_VALUE] if ref else None
    await asyncio.to_thread(
        _upsert, _path(lib), sid, values, src, ref_text, overwrite, now() if src else None
    )


async def clear(lib: Library, sid: str, keys: Iterable[str]) -> None:
    """Set these BibTeX fields of a paper back to null."""
    await asyncio.to_thread(_clear, _path(lib), sid, list(keys))


async def move(lib: Library, loser: str, winner: str) -> None:
    """After a merge: the winner keeps its fields, takes the loser's where null."""
    await asyncio.to_thread(_move, _path(lib), loser, winner)


async def delete(lib: Library, sids: Iterable[str]) -> int:
    return await asyncio.to_thread(_delete, _path(lib), list(sids))


async def prune(lib: Library, keep: Iterable[str]) -> int:
    """Drop rows of papers no longer in the library (`keep`: every source_id,
    trash included)."""
    return await asyncio.to_thread(_prune, _path(lib), set(keep))


async def backup_to(lib: Library, target: Path) -> bool:
    """Consistent copy of the file to `target`; False when the library has none."""
    return await asyncio.to_thread(_backup, _path(lib), target)


# --- repository links ------------------------------------------------------


async def repos(lib: Library, sid: str, statuses: tuple[str, ...] = REPO_STATUSES) -> list[dict]:
    """A paper's repository links with these statuses, code first."""
    found = await asyncio.to_thread(_repos, _path(lib), [sid], statuses)
    return found.get(sid, [])


async def repos_many(
    lib: Library, sids: Iterable[str], statuses: tuple[str, ...] = REPO_STATUSES
) -> dict[str, list[dict]]:
    return await asyncio.to_thread(_repos, _path(lib), list(dict.fromkeys(sids)), statuses)


async def add_repos(lib: Library, sid: str, links: list[dict], status: str) -> list[dict]:
    """Store links ({url, kind, host, origin, evidence}) with `status`. A link the
    paper already has (in any status) is left alone, except that a manual one
    confirms it. Returns the rows added or changed."""
    if not links:
        return []
    return await asyncio.to_thread(_add_repos, _path(lib), sid, links, status, now())


async def set_repo(
    lib: Library, sid: str, repo_id: int, status: str | None = None, kind: str | None = None
) -> dict | None:
    """Change a link's status and/or kind; None when the paper has no such link."""
    return await asyncio.to_thread(_set_repo, _path(lib), sid, repo_id, status, kind)


async def delete_repo(lib: Library, sid: str, repo_id: int) -> bool:
    return await asyncio.to_thread(_delete_repo, _path(lib), sid, repo_id)


async def count_repos(lib: Library, status: str) -> int:
    return await asyncio.to_thread(_count_status, _path(lib), status)


async def candidate_ids(lib: Library) -> list[str]:
    """Papers with at least one link waiting for review."""
    return await asyncio.to_thread(_candidate_ids, _path(lib))


async def reset_rejected(lib: Library) -> int:
    """Forget every rejected link of the library, so a search can offer it again."""
    return await asyncio.to_thread(_reset_rejected, _path(lib))


async def repo_checked(lib: Library) -> dict[str, str]:
    """{source_id: ISO time} of the last repository search per paper."""
    return await asyncio.to_thread(_checked, _path(lib))


async def mark_repo_checked(lib: Library, sid: str) -> None:
    await asyncio.to_thread(_mark_checked, _path(lib), sid, now())


async def papers_with_repo(lib: Library, url: str) -> list[str]:
    """Papers with this confirmed repository link (canonical URL)."""
    return await asyncio.to_thread(_papers_with, _path(lib), url)
