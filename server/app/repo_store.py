"""Starred GitHub repositories of a library (web-only): `<library data dir>/linxiv-web-repos.db`.

Filled by the GitHub stars import (app/gh_stars.py), or one repository at a
time by hand (`source = 'manual'`): one row per repository, the user's star lists, and an FTS5 index over name, description,
topics and README text. Each README is also kept as a PDF in
`<library data dir>/repos/`. Unstarred repositories are marked
`removed_upstream`, never deleted by an import; ones added by hand are never
marked.
"""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .libraries import Library

FILE = "linxiv-web-repos.db"
PDF_DIR = "repos"
MAX_TEXT = 1_000_000

REPO_FIELDS = (
    "gh_id",
    "full_name",
    "url",
    "description",
    "language",
    "topics",
    "stars",
    "private",
    "starred_at",
    "pushed_at",
    "license",
    "homepage",
    "default_branch",
)
_SCHEMA = """
CREATE TABLE IF NOT EXISTS repo (
    id INTEGER PRIMARY KEY,
    gh_id INTEGER UNIQUE,
    full_name TEXT NOT NULL UNIQUE,
    url TEXT NOT NULL,
    description TEXT,
    language TEXT,
    topics TEXT NOT NULL DEFAULT '[]',
    stars INTEGER,
    private INTEGER NOT NULL DEFAULT 0,
    starred_at TEXT,
    pushed_at TEXT,
    license TEXT,
    homepage TEXT,
    default_branch TEXT,
    readme_sha TEXT,
    pdf_file TEXT,
    readme_error TEXT,
    imported_at TEXT NOT NULL,
    removed_upstream INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS repo_list (
    id INTEGER PRIMARY KEY,
    gh_id TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    slug TEXT,
    description TEXT,
    is_private INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS repo_list_item (
    list_id INTEGER NOT NULL REFERENCES repo_list (id) ON DELETE CASCADE,
    repo_id INTEGER NOT NULL REFERENCES repo (id) ON DELETE CASCADE,
    PRIMARY KEY (list_id, repo_id)
);
CREATE VIRTUAL TABLE IF NOT EXISTS repo_fts USING fts5 (
    full_name, description, topics, readme_text
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
_WORD = re.compile(r"[\w.+-]+", re.UNICODE)


def _path(lib: Library) -> Path:
    return lib.data_dir / FILE


def pdf_dir(lib: Library) -> Path:
    return lib.data_dir / PDF_DIR


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(_SCHEMA)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(repo)")}
    if "source" not in cols:
        conn.execute("ALTER TABLE repo ADD COLUMN source TEXT NOT NULL DEFAULT 'star'")
    return conn


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _row(r: sqlite3.Row, lists: list[dict] | None = None) -> dict[str, Any]:
    out = {k: r[k] for k in r.keys()}  # noqa: SIM118 - sqlite3.Row
    out["topics"] = json.loads(out.get("topics") or "[]")
    out["private"] = bool(out.get("private"))
    out["removed_upstream"] = bool(out.get("removed_upstream"))
    out["has_pdf"] = bool(out.pop("pdf_file", None))
    out.pop("readme_sha", None)
    if lists is not None:
        out["lists"] = lists
    return out


def _fts_query(q: str) -> str:
    """Every word as a prefix term, quoted so FTS5 operators in input do nothing."""
    words = _WORD.findall(q)[:20]
    return " ".join('"' + w.replace('"', "") + '"*' for w in words)


# --- writes (import) ------------------------------------------------------------


def _upsert(path: Path, repo: dict, source: str = "star") -> int:
    conn = _connect(path)
    try:
        with conn:
            values = {k: repo.get(k) for k in REPO_FIELDS}
            values["topics"] = json.dumps(repo.get("topics") or [])
            values["private"] = 1 if repo.get("private") else 0
            cols = ", ".join(REPO_FIELDS)
            marks = ", ".join("?" * len(REPO_FIELDS))
            updates = ", ".join(f"{k} = excluded.{k}" for k in REPO_FIELDS if k != "full_name")
            # Column names come from the constant REPO_FIELDS.
            conn.execute(
                f"INSERT INTO repo ({cols}, imported_at, removed_upstream, source) "  # noqa: S608
                f"VALUES ({marks}, ?, 0, ?) ON CONFLICT (full_name) DO UPDATE SET {updates}, "
                "imported_at = excluded.imported_at, removed_upstream = 0, "
                # A starred repository stays 'star' when it is also added by hand.
                "source = CASE WHEN excluded.source = 'star' THEN 'star' ELSE repo.source END",
                (*(values[k] for k in REPO_FIELDS), _now(), source),
            )
            rid = conn.execute(
                "SELECT id FROM repo WHERE full_name = ?", (repo["full_name"],)
            ).fetchone()[0]
            _index(conn, rid)
            return rid
    finally:
        conn.close()


def _index(conn: sqlite3.Connection, rid: int, readme: str | None = None) -> None:
    r = conn.execute(
        "SELECT full_name, description, topics FROM repo WHERE id = ?", (rid,)
    ).fetchone()
    if readme is None:
        old = conn.execute("SELECT readme_text FROM repo_fts WHERE rowid = ?", (rid,)).fetchone()
        readme = old[0] if old else ""
    conn.execute("DELETE FROM repo_fts WHERE rowid = ?", (rid,))
    topics = " ".join(json.loads(r["topics"] or "[]"))
    conn.execute(
        "INSERT INTO repo_fts (rowid, full_name, description, topics, readme_text) "
        "VALUES (?, ?, ?, ?, ?)",
        (rid, r["full_name"], r["description"] or "", topics, readme[:MAX_TEXT]),
    )


def _readme_sha(path: Path, rid: int) -> str | None:
    conn = _connect(path)
    try:
        row = conn.execute("SELECT readme_sha, pdf_file FROM repo WHERE id = ?", (rid,)).fetchone()
        return row["readme_sha"] if row and row["pdf_file"] else None
    finally:
        conn.close()


def _set_readme(
    path: Path, rid: int, sha: str | None, pdf_file: str | None, text: str, error: str | None
) -> None:
    conn = _connect(path)
    try:
        with conn:
            conn.execute(
                "UPDATE repo SET readme_sha = ?, pdf_file = ?, readme_error = ? WHERE id = ?",
                (sha, pdf_file, error, rid),
            )
            _index(conn, rid, text)
    finally:
        conn.close()


def _set_lists(path: Path, lists: list[dict]) -> int:
    """Replace the star lists and their members (repos by full_name)."""
    conn = _connect(path)
    try:
        with conn:
            keep = []
            for item in lists:
                conn.execute(
                    "INSERT INTO repo_list (gh_id, name, slug, description, is_private) "
                    "VALUES (?, ?, ?, ?, ?) ON CONFLICT (gh_id) DO UPDATE SET name = excluded.name, "
                    "slug = excluded.slug, description = excluded.description, "
                    "is_private = excluded.is_private",
                    (
                        item["gh_id"],
                        item["name"],
                        item.get("slug"),
                        item.get("description"),
                        1 if item.get("is_private") else 0,
                    ),
                )
                lid = conn.execute(
                    "SELECT id FROM repo_list WHERE gh_id = ?", (item["gh_id"],)
                ).fetchone()[0]
                keep.append(lid)
                conn.execute("DELETE FROM repo_list_item WHERE list_id = ?", (lid,))
                for name in item.get("repos") or []:
                    conn.execute(
                        "INSERT OR IGNORE INTO repo_list_item (list_id, repo_id) "
                        "SELECT ?, id FROM repo WHERE full_name = ?",
                        (lid, name),
                    )
            marks = ",".join("?" * len(keep)) or "NULL"
            # Only "?" placeholders are formatted in.
            conn.execute(f"DELETE FROM repo_list WHERE id NOT IN ({marks})", keep)  # noqa: S608
            return len(keep)
    finally:
        conn.close()


def _mark_removed(path: Path, starred: set[str]) -> int:
    conn = _connect(path)
    try:
        with conn:
            gone = [
                r["id"]
                for r in conn.execute(
                    "SELECT id, full_name FROM repo WHERE removed_upstream = 0 AND source = 'star'"
                )
                if r["full_name"] not in starred
            ]
            for rid in gone:
                conn.execute("UPDATE repo SET removed_upstream = 1 WHERE id = ?", (rid,))
            return len(gone)
    finally:
        conn.close()


def _set_meta(path: Path, key: str, value: str) -> None:
    conn = _connect(path)
    try:
        with conn:
            conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, value))
    finally:
        conn.close()


def _meta(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    conn = _connect(path)
    try:
        return {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM meta")}
    finally:
        conn.close()


def _delete(path: Path, rid: int) -> str | None:
    """Delete one repository; returns its PDF file name (for the caller to remove)."""
    if not path.is_file():
        return None
    conn = _connect(path)
    try:
        with conn:
            row = conn.execute("SELECT pdf_file FROM repo WHERE id = ?", (rid,)).fetchone()
            if row is None:
                return None
            conn.execute("DELETE FROM repo_fts WHERE rowid = ?", (rid,))
            conn.execute("DELETE FROM repo WHERE id = ?", (rid,))
            return row["pdf_file"] or ""
    finally:
        conn.close()


# --- reads ---------------------------------------------------------------------


def _lists_of(conn: sqlite3.Connection, ids: list[int]) -> dict[int, list[dict]]:
    out: dict[int, list[dict]] = {}
    if not ids:
        return out
    marks = ",".join("?" * len(ids))
    # Only "?" placeholders are formatted in.
    sql = (
        "SELECT i.repo_id, l.id, l.name, l.is_private FROM repo_list_item i "  # noqa: S608
        f"JOIN repo_list l ON l.id = i.list_id WHERE i.repo_id IN ({marks}) ORDER BY l.name"
    )
    for r in conn.execute(sql, ids):
        out.setdefault(r[0], []).append({"id": r[1], "name": r[2], "is_private": bool(r[3])})
    return out


# Sortable columns (stars list headers); each sorts either way, empty last.
SORTS = {
    "name": "r.full_name COLLATE NOCASE",
    "description": "NULLIF(TRIM(r.description), '') COLLATE NOCASE",
    "language": "r.language COLLATE NOCASE",
    "lists": (
        "(SELECT MIN(l.name COLLATE NOCASE) FROM repo_list_item i "
        "JOIN repo_list l ON l.id = i.list_id WHERE i.repo_id = r.id)"
    ),
    "stars": "r.stars",
    "starred": "r.starred_at",
    "pushed": "r.pushed_at",
    "readme": "CASE WHEN r.pdf_file IS NOT NULL AND r.pdf_file != '' THEN 1 END",
}
# Direction when a column is first clicked: text A-Z, numbers and dates high first.
DEFAULT_DIR = {"name": "asc", "description": "asc", "language": "asc", "lists": "asc"}


def _search(
    path: Path,
    q: str,
    list_id: int | None,
    language: str | None,
    removed: bool,
    sort: str,
    limit: int,
    offset: int,
    direction: str | None = None,
) -> tuple[list[dict], int]:
    if not path.is_file():
        return [], 0
    conn = _connect(path)
    try:
        where, args = [], []
        if not removed:
            where.append("r.removed_upstream = 0")
        if list_id is not None:
            where.append("r.id IN (SELECT repo_id FROM repo_list_item WHERE list_id = ?)")
            args.append(list_id)
        if language:
            where.append("r.language = ?")
            args.append(language)
        match = _fts_query(q) if q else ""
        if match:
            where.append("r.id IN (SELECT rowid FROM repo_fts WHERE repo_fts MATCH ?)")
            args.append(match)
        clause = f"WHERE {' AND '.join(where)}" if where else ""
        key = sort if sort in SORTS else "starred"
        way = direction if direction in ("asc", "desc") else DEFAULT_DIR.get(key, "desc")
        # Empty values last in both directions, then the column, then id for stable pages.
        order = f"({SORTS[key]}) IS NULL, {SORTS[key]} {way.upper()}"
        # Clauses and order are built from constants; values are bound.
        total = conn.execute(f"SELECT COUNT(*) FROM repo r {clause}", args).fetchone()[0]  # noqa: S608
        rows = conn.execute(
            f"SELECT r.* FROM repo r {clause} ORDER BY {order}, r.id LIMIT ? OFFSET ?",  # noqa: S608
            [*args, limit, offset],
        ).fetchall()
        lists = _lists_of(conn, [r["id"] for r in rows])
        return [_row(r, lists.get(r["id"], [])) for r in rows], total
    finally:
        conn.close()


def _get(path: Path, rid: int) -> dict | None:
    if not path.is_file():
        return None
    conn = _connect(path)
    try:
        r = conn.execute("SELECT * FROM repo WHERE id = ?", (rid,)).fetchone()
        if r is None:
            return None
        out = _row(r, _lists_of(conn, [rid]).get(rid, []))
        out["pdf_file"] = r["pdf_file"]
        return out
    finally:
        conn.close()


def _all_lists(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    conn = _connect(path)
    try:
        return [
            {
                "id": r["id"],
                "name": r["name"],
                "slug": r["slug"],
                "description": r["description"],
                "is_private": bool(r["is_private"]),
                "count": r["n"],
            }
            for r in conn.execute(
                "SELECT l.*, (SELECT COUNT(*) FROM repo_list_item i WHERE i.list_id = l.id) AS n "
                "FROM repo_list l ORDER BY l.name COLLATE NOCASE"
            )
        ]
    finally:
        conn.close()


def _languages(path: Path) -> list[str]:
    if not path.is_file():
        return []
    conn = _connect(path)
    try:
        return [
            r[0]
            for r in conn.execute(
                "SELECT DISTINCT language FROM repo WHERE language IS NOT NULL ORDER BY language"
            )
        ]
    finally:
        conn.close()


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


# --- async API ---------------------------------------------------------------------


async def upsert(lib: Library, repo: dict, source: str = "star") -> int:
    """Insert or update a repository; `source` 'manual' = added by hand."""
    return await asyncio.to_thread(_upsert, _path(lib), repo, source)


async def readme_sha(lib: Library, rid: int) -> str | None:
    """The README version the stored PDF was made from (None: no PDF yet)."""
    return await asyncio.to_thread(_readme_sha, _path(lib), rid)


async def set_readme(
    lib: Library, rid: int, sha: str | None, pdf_file: str | None, text: str, error: str | None
) -> None:
    await asyncio.to_thread(_set_readme, _path(lib), rid, sha, pdf_file, text, error)


async def set_lists(lib: Library, lists: list[dict]) -> int:
    return await asyncio.to_thread(_set_lists, _path(lib), lists)


async def mark_removed(lib: Library, starred: set[str]) -> int:
    """Mark repositories no longer starred; returns how many."""
    return await asyncio.to_thread(_mark_removed, _path(lib), starred)


async def set_meta(lib: Library, key: str, value: str) -> None:
    await asyncio.to_thread(_set_meta, _path(lib), key, value)


async def meta(lib: Library) -> dict[str, str]:
    return await asyncio.to_thread(_meta, _path(lib))


async def search(
    lib: Library,
    q: str = "",
    list_id: int | None = None,
    language: str | None = None,
    removed: bool = False,
    sort: str = "starred",
    limit: int = 50,
    offset: int = 0,
    direction: str | None = None,
) -> tuple[list[dict], int]:
    return await asyncio.to_thread(
        _search, _path(lib), q, list_id, language, removed, sort, limit, offset, direction
    )


async def get(lib: Library, rid: int) -> dict | None:
    return await asyncio.to_thread(_get, _path(lib), rid)


async def lists(lib: Library) -> list[dict]:
    return await asyncio.to_thread(_all_lists, _path(lib))


async def languages(lib: Library) -> list[str]:
    return await asyncio.to_thread(_languages, _path(lib))


async def delete(lib: Library, rid: int) -> bool:
    """Delete a repository and its README PDF."""
    pdf = await asyncio.to_thread(_delete, _path(lib), rid)
    if pdf is None:
        return False
    if pdf:
        (pdf_dir(lib) / Path(pdf).name).unlink(missing_ok=True)
    return True


async def backup_to(lib: Library, target: Path) -> bool:
    return await asyncio.to_thread(_backup, _path(lib), target)
