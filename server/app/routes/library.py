"""Remote search, library listing, paper metadata, tags, stats."""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3
import zlib
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from .. import bib_store
from ..cli import CLIError
from ..pdf_name import pdf_file, title_from_file, title_suspect
from .common import ident, library, run

router = APIRouter(prefix="/api", tags=["library"])

Source = Literal["arxiv", "openalex", "crossref"]


@router.get("/search")
async def search(
    request: Request,
    q: str,
    source: Source = "arxiv",
    max: int = Query(10, ge=1, le=100),
):
    return await run(
        request,
        ["search", "--source", source, "--max", str(max), "--", ident(q, "query")],
        long=True,
    )


# Full-text/notes search kicks in from this many characters (desktop LibraryPage).
DEEP_SEARCH_MIN = 3
DEEP_SEARCH_LIMIT = 200


def _annotate(request: Request, papers):
    """Add `pdf_file` (the PDF's path inside the PDF folder) and `title_suspect`
    (the title looks like junk read from the PDF, or unlike the file name)."""
    lib = library(request)
    bases = [str(lib.data_dir / "pdfs"), str(lib.pdf_dir)]
    for p in papers if isinstance(papers, list) else [papers]:
        if isinstance(p, dict):
            rel = pdf_file(p.get("pdf_path"), bases)
            p["pdf_file"] = rel
            p["title_suspect"] = title_suspect(p.get("title"), title_from_file(rel))
    return papers


_TERM = re.compile(r'"([^"]+)"|(\S+)')


def _terms(q: str) -> list[str]:
    """Lowercased search words; a "quoted part" stays one phrase."""
    terms = (a or b for a, b in _TERM.findall(q.lower()))
    return [t for t in (t.strip() for t in terms) if t]


def _matches(paper: dict, terms: list[str]) -> bool:
    """Every term is in some field (title, abstract, id, DOI, authors, tags)."""
    fields = [paper.get("title"), paper.get("summary"), paper.get("source_id"), paper.get("doi")]
    fields += paper.get("authors") or []
    fields += paper.get("tags") or []
    text = [str(f).lower() for f in fields if f]
    return all(any(t in f for f in text) for t in terms)


def _file_stamp(db: Path) -> tuple:
    """Changes whenever papers.db is written, by the CLI, linxiv-mcp or this server."""
    stamp = []
    for f in (db, db.with_name(db.name + "-wal")):
        try:
            st = f.stat()
            stamp.append((st.st_mtime_ns, st.st_size))
        except OSError:
            stamp.append(None)
    return tuple(stamp)


# Every column `linxiv list` returns (FULL_TEXT is not listed), across all
# versions and root statuses, so an edit, delete, restore or new version changes it.
_CONTENT_SQL = """
SELECT count(*), coalesce(sum(row_crc(
    p.PAPER_ID, p.SOURCE_ID, p.SOURCE_FK, p.VERSION, p.TITLE, p.CATEGORY, p.HAS_PDF,
    p.CREATED_AT, p.UPDATED_AT, r.STATUS, m.URL, m.PUBLISHED, m.UPDATED, m.CATEGORIES,
    m.DOI, m.JOURNAL_REF, m.COMMENT, m.SUMMARY, m.AUTHORS, m.TAGS, m.PROVIDER,
    m.PDF_PATH, m.DOWNLOADED_SOURCE)), 0)
FROM PAPER p
JOIN PAPER_META m USING (PAPER_ID)
JOIN PAPER_ROOTS r ON r.SOURCE_FK = p.SOURCE_FK
"""


def _row_crc(*cols) -> int:
    return zlib.crc32(repr(cols).encode())


def _content_stamp(db: Path) -> tuple | None:
    """Checksum of the rows behind `linxiv list`, or None when papers.db can't be
    read that way. Every `linxiv` run rewrites the views in papers.db, which moves
    its mtime without changing any paper, so the file stamp alone is too eager."""
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
    except sqlite3.Error:
        return None
    try:
        conn.create_function("row_crc", -1, _row_crc, deterministic=True)
        return tuple(conn.execute(_CONTENT_SQL).fetchone())
    except sqlite3.Error:
        return None
    finally:
        conn.close()


async def _db_stamp(request: Request) -> tuple:
    """Same value while the listed papers are unchanged. The content checksum
    runs only after the file stamp moves; if it can't be read the file stamp is
    used, so the cache errs on the side of reloading."""
    lib = library(request)
    db = lib.data_dir / "papers.db"
    memo = getattr(request.app.state, "list_stamp", None)
    if memo is None:
        memo = request.app.state.list_stamp = {}
    files = _file_stamp(db)
    known = memo.get(lib.key)
    if known and known[0] == files:
        return known[1]
    content = await asyncio.to_thread(_content_stamp, db)
    stamp = ("content", content) if content is not None else ("file", files)
    memo[lib.key] = (files, stamp)
    return stamp


async def _full_list(request: Request, args: list[str]):
    """Unpaged `linxiv list`, annotated, reused until the listed papers change.
    Callers must not mutate the returned papers."""
    caches = getattr(request.app.state, "list_cache", None)
    if caches is None:
        caches = request.app.state.list_cache = {}
    # One cache per library, each stamped by its own papers.db.
    cache = caches.setdefault(library(request).key, {})
    stamp = await _db_stamp(request)
    for k in [k for k, (s, _) in cache.items() if s != stamp]:
        del cache[k]
    key = tuple(args)
    if key not in cache:
        papers = await run(request, args)
        cache[key] = (stamp, await asyncio.to_thread(_annotate, request, papers))
    return cache[key][1]


SortKey = Literal["published", "added", "title", "authors", "category", "tags", "pdf"]
CLI_SORTS = ("published", "added", "title")
_DIGITS = re.compile(r"(\d+)")


def _sort_value(p: dict, key: str) -> str:
    if key == "authors":
        value = (p.get("authors") or [""])[0]
    elif key == "tags":
        value = ", ".join(p.get("tags") or [])
    elif key == "pdf":
        value = "1" if p.get("has_pdf") else ""
    else:
        value = p.get(key)
    return str(value or "").strip()


def _natural(value: str) -> list[tuple[int, int | str]]:
    """Case-insensitive, digit runs compared as numbers ("v2" before "v10")."""
    return [
        (0, int(part)) if part.isdigit() else (1, part)
        for part in _DIGITS.split(value.casefold())
        if part
    ]


_NO_PUBLISHED_DATE = "0001-01-01"
_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


def _cli_key(p: dict, key: str, desc: bool) -> tuple:
    """The ORDER BY of `linxiv list --sort <key>` (linXiv `PaperSort::order_by`):
    `paper_id` breaks ties, oldest-first puts undated papers last, and title
    compares like SQLite NOCASE (ASCII letters only)."""
    pid = p.get("paper_id") or 0
    if key == "added":
        return (p.get("source_fk") or 0, pid)
    if key == "title":
        return (str(p.get("title") or "").translate(_ASCII_LOWER), pid)
    published = str(p.get("published") or "")
    if desc:
        return (published, pid)
    return (published <= _NO_PUBLISHED_DATE, published, pid)


def cli_sort_papers(papers: list, key: str, dir: str | None) -> list:
    """Sort like the CLI would, so every published/added/title order and direction
    comes from one cached `linxiv list`. No `dir`: newest first for dates, A–Z for titles."""
    desc = dir == "desc" if dir else key != "title"
    return sorted(papers, key=lambda p: _cli_key(p, key, desc), reverse=desc)


def sort_papers(papers: list, key: str, dir: str) -> list:
    """Stable sort by one column (web `paperSort.ts`); empty values last either way."""
    keyed = [(_sort_value(p, key), p) for p in papers]
    full = [x for x in keyed if x[0]]
    full.sort(key=lambda x: _natural(x[0]), reverse=dir == "desc")
    return [p for _, p in full] + [p for v, p in keyed if not v]


@router.get("/papers")
async def list_papers(
    request: Request,
    response: Response,
    q: str | None = None,
    fulltext: bool = False,
    tag: str | None = None,
    untagged: bool = False,
    limit: int = Query(50, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    category: str | None = None,
    sort: SortKey = "published",
    dir: Literal["asc", "desc"] | None = None,
    pdf: Literal["has", "none"] | None = None,
    repo: Literal["has", "none", "candidate"] | None = None,
):
    """Library listing. `q`/`tag`/`untagged`/`pdf` filter `linxiv list` by title,
    abstract, id, DOI, authors, tags (or none) and whether a PDF is saved; every word
    of `q` must match, a "quoted phrase" as a whole. A `q` of 3+ characters also
    takes `paper search` hits (indexed TeX full text and note titles/bodies);
    papers found only that way carry `deep_match: true`. If that search fails the
    plain matches still return, with an `X-Deep-Search-Error` header.
    `repo` keeps papers with a confirmed code/data link, none, or links to review.
    `sort` authors/category/tags/pdf orders the whole result before paging.
    `X-Total-Count` carries the number of papers across all pages.
    `fulltext` alone returns the `paper search` hits only."""
    if q and fulltext:
        return await run(
            request, ["paper", "search", "--limit", str(limit), "--", ident(q, "query")]
        )
    if tag is not None and untagged:
        raise HTTPException(status_code=400, detail="Use either tag or untagged, not both")
    # One cached full list serves every sort, direction and filter: it is filtered,
    # sorted and paged here (and the total is known), so changing the order never
    # waits for another `linxiv list`.
    papers = await _full_list(request, ["list", "--sort", "published"])
    if not isinstance(papers, list):
        return papers
    if category:
        category = ident(category, "category")
        papers = [p for p in papers if p.get("category") == category]
    terms = _terms(ident(q, "query")) if q else None
    deep: set[str] = set()
    if terms and len(q.strip()) >= DEEP_SEARCH_MIN:
        try:
            found = await run(
                request,
                ["paper", "search", "--limit", str(DEEP_SEARCH_LIMIT), "--", ident(q, "query")],
            )
            deep = {str(p.get("source_id")) for p in found or [] if isinstance(p, dict)}
        except CLIError as e:
            response.headers["X-Deep-Search-Error"] = (
                e.message[:200].encode("ascii", "replace").decode()
            )
    with_repo: set[str] | None = None
    if repo is not None:
        statuses = ("candidate",) if repo == "candidate" else ("confirmed",)
        rows = await bib_store.repos_many(
            library(request), [str(p.get("source_id")) for p in papers], statuses
        )
        with_repo = set(rows)
    hits = []
    for p in papers:
        if with_repo is not None and (str(p.get("source_id")) in with_repo) != (repo != "none"):
            continue
        if tag is not None and tag not in (p.get("tags") or []):
            continue
        if untagged and p.get("tags"):
            continue
        if pdf is not None and bool(p.get("has_pdf")) != (pdf == "has"):
            continue
        if not terms or _matches(p, terms):
            hits.append(p)
        elif p.get("source_id") in deep:
            hits.append({**p, "deep_match": True})
    if sort not in CLI_SORTS:
        hits = sort_papers(hits, sort, dir or "asc")
    elif sort != "published" or dir == "asc":
        hits = cli_sort_papers(hits, sort, dir)
    response.headers["X-Total-Count"] = str(len(hits))
    return hits[offset : offset + limit]


@router.get("/categories")
async def categories(request: Request):
    return await run(request, ["categories"])


@router.get("/tags")
async def all_tags(request: Request):
    return await run(request, ["tag", "list-all"])


@router.get("/tags/counts")
async def tag_counts(request: Request):
    """Papers per tag (count desc, then name), plus untagged and total paper counts.
    Tags no paper carries are listed with 0."""
    papers = [p for p in (await run(request, ["list"]) or []) if isinstance(p, dict)]
    counts: dict[str, int] = {t: 0 for t in await run(request, ["tag", "list-all"]) or []}
    untagged = 0
    for p in papers:
        tags = p.get("tags") or []
        if not tags:
            untagged += 1
        for t in set(tags):
            counts[t] = counts.get(t, 0) + 1
    rows = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return {
        "tags": [{"tag": t, "count": n} for t, n in rows],
        "untagged": untagged,
        "total": len(papers),
    }


@router.get("/stats")
async def stats(request: Request):
    return await run(request, ["stats"])


# Paper routes take `{source_id:path}` because old-style arXiv ids carry a slash
# (hep-th/9901001). Suffixed routes must be declared before the bare one.


@router.post("/papers/{source_id:path}/fetch")
async def fetch(request: Request, source_id: str, source: Source = "arxiv"):
    sid = ident(source_id)
    out = await run(request, ["fetch", "--source", source, "--", sid], long=True, raw=True)
    # arXiv papers print a Markdown summary, other sources print metadata JSON.
    try:
        meta = json.loads(out)
        sid = meta.get("source_id", sid) if isinstance(meta, dict) else sid
    except ValueError:
        pass
    try:
        return await run(request, ["paper", "get", "--", sid])
    except CLIError:
        return {"source_id": sid}


@router.get("/papers/{source_id:path}/versions")
async def versions(request: Request, source_id: str):
    return await run(request, ["paper", "versions", "--", ident(source_id)])


class TagsBody(BaseModel):
    tags: list[str] = Field(min_length=1, max_length=50)


@router.get("/papers/{source_id:path}/tags")
async def list_tags(request: Request, source_id: str):
    return await run(request, ["tag", "list", "--", ident(source_id)])


@router.post("/papers/{source_id:path}/tags")
async def add_tags(request: Request, source_id: str, body: TagsBody):
    tags = [ident(t, "tag") for t in body.tags]
    return await run(request, ["tag", "add", "--", ident(source_id), *tags])


@router.delete("/papers/{source_id:path}/tags")
async def remove_tags(
    request: Request, source_id: str, tag: Annotated[list[str], Query(min_length=1)]
):
    tags = [ident(t, "tag") for t in tag]
    return await run(request, ["tag", "remove", "--", ident(source_id), *tags])


@router.get("/papers/{source_id:path}")
async def get_paper(request: Request, source_id: str):
    """The CLI record, plus `bib` (BibTeX fields linXiv does not store),
    `metadata_source` ({source, ref} or null) and `repos` (confirmed code and
    data links; app/bib_store.py)."""
    paper = _annotate(request, await run(request, ["paper", "get", "--", ident(source_id)]))
    if isinstance(paper, dict) and paper.get("source_id"):
        lib = library(request)
        sid = str(paper["source_id"])
        extra = await bib_store.get(lib, sid)
        paper = {
            **paper,
            "bib": extra["bib"],
            "metadata_source": extra["metadata_source"],
            "repos": await bib_store.repos(lib, sid, ("confirmed",)),
        }
    return paper


@router.delete("/papers/{source_id:path}")
async def delete_paper(request: Request, source_id: str):
    return await run(request, ["paper", "delete", "--", ident(source_id)])
