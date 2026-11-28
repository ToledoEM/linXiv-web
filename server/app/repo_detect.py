"""Find a paper's code and data repositories.

Each source returns candidate links; nothing here is saved as confirmed. A
person confirms or rejects every candidate (paper page, Library review).

Sources, in the order they run:

- `pdf`: links and data DOIs in the saved PDF's text; a link inside a "Code /
  Data availability" section says so in its evidence.
- `huggingface`: Hugging Face Papers (`/api/papers/{arxiv id}`, arXiv papers
  only): its `githubRepo` and linked datasets.
- `crossref`: the DOI's Crossref relations (`is-supplemented-by`,
  `has-related-material`); `datacite` asks DataCite when Crossref has no record.
- `zenodo`: Zenodo records that name the paper's DOI as what they supplement,
  document or are cited by.
- `github`: GitHub repository search by DOI, arXiv id and title. Noisy, so a
  hit is kept only when its README carries the DOI, the arXiv id or the title.
  A kept GitHub link (from any source) is also read for a Zenodo DOI in its
  `CITATION.cff` (`citation_cff`).

Every source can be switched off (`web_repo_disabled`). Requests go only to
the fixed API hosts below, never to a link read from a PDF.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Coroutine
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

import httpx
from rapidfuzz import fuzz

from . import bib_store
from .cli import CLIError
from .doi import doi_or_none
from .pdf_text import PdfTextError, extract_text_async
from .repo_url import github_name, normalize

if TYPE_CHECKING:
    from fastapi import FastAPI

    from .libraries import Library

log = logging.getLogger(__name__)

SOURCES = ("pdf", "huggingface", "crossref", "datacite", "zenodo", "github")
DISABLED_SETTING = "web_repo_disabled"
TOKEN_KEY = "GITHUB_TOKEN"  # noqa: S105 - setting name, not a secret

CROSSREF = "https://api.crossref.org"
DATACITE = "https://api.datacite.org"
HUGGINGFACE = "https://huggingface.co"
ZENODO = "https://zenodo.org"
GITHUB_API = "https://api.github.com"

PDF_PAGES = 60
PDF_CHARS = 400_000
MAX_BYTES = 2 * 1024 * 1024
MAX_PER_SOURCE = 10
SNIPPET = 90
GITHUB_HITS = 5  # per search query
GITHUB_README_CHECKS = 6
# A paper's own repository names it near the top (title, badges, "Official
# code for"); a reading list or course that cites it does so further down.
README_HEAD = 3000
TITLE_MATCH = 90  # rapidfuzz partial_ratio for a title in a README
ZENODO_TITLE_MATCH = 95
MIN_TITLE = 20  # shorter titles match too much to search by
# Seconds between GitHub search calls: 30/min with a token, 10/min without.
GITHUB_PACE = (2.0, 6.5)

CROSSREF_RELATIONS = ("is-supplemented-by", "has-related-material")
DATACITE_RELATIONS = ("IsSupplementedBy", "References", "IsDocumentedBy", "HasPart")
ZENODO_RELATIONS = ("isSupplementTo", "isDocumentedBy", "isCitedBy", "isPartOf")

_HOSTS = r"github\.com|gitlab\.com|bitbucket\.org|codeberg\.org|huggingface\.co|zenodo\.org|figshare\.com|datadryad\.org|osf\.io"  # noqa: E501
_LINK = re.compile(rf"(?:https?://)?(?:www\.)?(?:{_HOSTS})/[^\s<>\"'()\[\]{{}},;]+", re.IGNORECASE)
_DATA_DOI = re.compile(
    r"\b10\.(?:5281/zenodo\.\d+|6084/m9\.figshare\.[\d.]+(?:v\d+)?|5061/dryad\.[\w.]+"
    r"|17605/osf\.io/\w+|7910/dvn/\w+)",
    re.IGNORECASE,
)
# A URL broken over lines by the PDF layout: "github.com/owner/\nname".
_WRAP = re.compile(r"(?<=[/\-_.])[ \t]*\r?\n[ \t]*(?=\w)")
_SECTION = re.compile(
    r"(code|data|software|materials?|resource)s?\s+(and\s+\w+\s+)?availability"
    r"|availability\s+of\s+(data|code|software|materials?)",
    re.IGNORECASE,
)
_ARXIV_ID = re.compile(r"^(\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?$", re.I)
_ZENODO_DOI = re.compile(r"10\.5281/zenodo\.\d+", re.IGNORECASE)
_ZENODO_RECORD = re.compile(r"^https://zenodo\.org/records/(\d+)$")
_ZENODO_API_RECORD = re.compile(r"^https://zenodo\.org/api/records/(\d+)$")
# Line-end hyphen marks PDFium leaves inside words (U+FFFE, soft hyphen).
_SOFT_BREAK = re.compile("[\ufffe\u00ad][ \t]*(?:\r?\n)?")


@dataclass
class Context:
    """What a search needs from settings."""

    token: str = ""
    mailto: str = ""
    disabled: frozenset[str] = field(default_factory=frozenset)


def _http() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=20, follow_redirects=False, headers={"User-Agent": "linxiv-web"}
    )


async def _fetch_http(
    url: str, params: dict | None = None, headers: dict | None = None
) -> httpx.Response | None:
    """GET one of the fixed API hosts; None on network error or a body over
    MAX_BYTES. Errors are logged by type only (URLs may carry a token)."""
    try:
        async with (
            _http() as client,
            client.stream("GET", url, params=params or None, headers=headers or None) as resp,
        ):
            body = b""
            async for chunk in resp.aiter_bytes():
                body += chunk
                if len(body) > MAX_BYTES:
                    return None
            # aiter_bytes already decoded gzip/br: drop the headers that describe
            # the wire encoding, or the rebuilt response would decode it again.
            headers = {
                k: v
                for k, v in resp.headers.items()
                if k.lower() not in ("content-encoding", "content-length", "transfer-encoding")
            }
            return httpx.Response(resp.status_code, headers=headers, content=body)
    except httpx.HTTPError as e:
        log.info("repository search: %s failed (%s)", url.split("?")[0], type(e).__name__)
        return None


# Indirection so tests can swap the network out (tests/conftest.py).
fetch = _fetch_http


async def _json(url: str, params: dict | None = None, headers: dict | None = None):
    resp = await fetch(url, params, headers)
    if resp is None or resp.status_code != 200:
        return None
    try:
        return resp.json()
    except ValueError:
        return None


def _link(raw: str | None, origin: str, evidence: str, kind: str | None = None) -> dict | None:
    found = normalize(raw)
    if not found:
        return None
    return {
        "url": found.url,
        "kind": kind or found.kind,
        "host": found.host,
        "origin": origin,
        "evidence": re.sub(r"\s+", " ", evidence).strip()[: bib_store.MAX_EVIDENCE],
    }


# --- PDF text ---------------------------------------------------------------


def pdf_links(text: str) -> list[dict]:
    """Repository links and data DOIs in a PDF's text, first mention first."""
    text = _WRAP.sub("", _SOFT_BREAK.sub("", text or ""))
    hits: list[tuple[int, str]] = [(m.start(), m.group(0)) for m in _LINK.finditer(text)]
    hits += [(m.start(), m.group(0)) for m in _DATA_DOI.finditer(text)]
    out: list[dict] = []
    seen: set[str] = set()
    for start, raw in sorted(hits):
        before = text[max(0, start - 1500) : start]
        heads = list(_SECTION.finditer(before))
        snippet = text[max(0, start - SNIPPET) : start + len(raw) + SNIPPET]
        label = f"[{heads[-1].group(0).strip()}] " if heads else ""
        link = _link(raw, "pdf", f"{label}…{snippet}…")
        if link and link["url"] not in seen:
            seen.add(link["url"])
            out.append(link)
        if len(out) >= MAX_PER_SOURCE:
            break
    return out


async def pdf_path(app: FastAPI, lib: Library, sid: str) -> Path | None:
    """The paper's saved PDF inside managed storage, or None."""
    from .routes.pdfs import _inside

    try:
        loc = await lib.cli(["pdf", "path", "--", sid], app.state.settings.timeout_short)
    except CLIError:
        return None
    raw = loc.get("path") if isinstance(loc, dict) else None
    if not raw:
        return None
    path = Path(raw)
    if not _inside(path, [lib.data_dir, lib.pdf_dir]) or not path.is_file():
        return None
    return path


async def from_pdf(path: Path | None) -> list[dict]:
    if path is None:
        return []
    try:
        text, _ = await extract_text_async(path, PDF_PAGES, PDF_CHARS)
    except PdfTextError:
        return []
    return pdf_links(text)


# --- ids --------------------------------------------------------------------


def arxiv_id(paper: dict) -> str | None:
    """Bare arXiv id (no version) of an arXiv paper or an arXiv DOI."""
    sid = str(paper.get("source_id") or "")
    doi = str(paper.get("doi") or "")
    raw = None
    if sid.startswith("arxiv:"):
        raw = sid.removeprefix("arxiv:")
    elif doi.lower().startswith("10.48550/arxiv."):
        raw = doi[len("10.48550/arxiv.") :]
    m = _ARXIV_ID.match(raw or "")
    return m.group(1) if m else None


# --- Hugging Face -------------------------------------------------------------


async def from_huggingface(paper: dict) -> list[dict]:
    aid = arxiv_id(paper)
    if not aid:
        return []
    data = await _json(f"{HUGGINGFACE}/api/papers/{quote(aid, safe='/')}")
    if not isinstance(data, dict):
        return []
    # Only the paper's own repository: its `linkedDatasets` are datasets that
    # cite the paper, mostly other people's.
    link = _link(data.get("githubRepo"), "huggingface", f"Hugging Face Papers {aid}")
    return [link] if link else []


# --- Crossref / DataCite --------------------------------------------------------


async def from_crossref(doi: str | None, mailto: str = "") -> list[dict] | None:
    """Links among the DOI's Crossref relations; None when Crossref has no record."""
    if not doi:
        return []
    params = {"mailto": mailto} if mailto else None
    data = await _json(f"{CROSSREF}/works/{quote(doi, safe='/')}", params)
    msg = data.get("message") if isinstance(data, dict) else None
    if not isinstance(msg, dict):
        return None
    relation = msg.get("relation") if isinstance(msg.get("relation"), dict) else {}
    out = []
    for rel in CROSSREF_RELATIONS:
        for item in relation.get(rel) or []:
            if isinstance(item, dict) and (
                link := _link(str(item.get("id") or ""), "crossref", f"Crossref: {rel}")
            ):
                out.append(link)
    return out[:MAX_PER_SOURCE]


async def from_datacite(doi: str | None) -> list[dict]:
    if not doi:
        return []
    data = await _json(f"{DATACITE}/dois/{quote(doi, safe='/')}")
    attrs = (data.get("data") or {}).get("attributes") if isinstance(data, dict) else None
    if not isinstance(attrs, dict):
        return []
    out = []
    for item in attrs.get("relatedIdentifiers") or []:
        if not isinstance(item, dict) or item.get("relationType") not in DATACITE_RELATIONS:
            continue
        if link := _link(
            str(item.get("relatedIdentifier") or ""),
            "datacite",
            f"DataCite: {item.get('relationType')}",
        ):
            out.append(link)
    return out[:MAX_PER_SOURCE]


# --- Zenodo -----------------------------------------------------------------------


async def from_zenodo(paper: dict) -> list[dict]:
    """Zenodo records related to the paper's DOI (supplement, documentation,
    cited by), or, with no DOI, a record with the same title."""
    doi = doi_or_none(paper.get("doi"))
    title = str(paper.get("title") or "").strip()
    if doi:
        query = f'related.identifier:"{doi}"'
    elif len(title) >= MIN_TITLE:
        query = 'title:"{}"'.format(title.replace('"', " "))
    else:
        return []
    data = await _json(f"{ZENODO}/api/records", {"q": query, "size": 25})
    hits = ((data or {}).get("hits") or {}).get("hits") if isinstance(data, dict) else None
    out = []
    for rec in hits or []:
        if not isinstance(rec, dict) or not str(rec.get("id") or "").isdigit():
            continue
        meta = rec.get("metadata") if isinstance(rec.get("metadata"), dict) else {}
        kind = "code" if (meta.get("resource_type") or {}).get("type") == "software" else "data"
        rec_title = str(meta.get("title") or "")
        if doi:
            rels = [
                r.get("relation")
                for r in meta.get("related_identifiers") or []
                if isinstance(r, dict) and str(r.get("identifier") or "").lower() == doi.lower()
            ]
            rel = next((r for r in rels if r in ZENODO_RELATIONS), None)
            if not rel:
                continue
            evidence = f"Zenodo record {rel} {doi}: {rec_title}"
        else:
            score = fuzz.ratio(title.lower(), rec_title.lower())
            if score < ZENODO_TITLE_MATCH:
                continue
            evidence = f"Zenodo record with the same title ({score:.0f}%): {rec_title}"
        if link := _link(f"{ZENODO}/records/{rec['id']}", "zenodo", evidence, kind):
            out.append(link)
    return out[:MAX_PER_SOURCE]


# --- GitHub -------------------------------------------------------------------------


def _gh_headers(token: str, accept: str = "application/vnd.github+json") -> dict:
    headers = {"Accept": accept, "X-GitHub-Api-Version": "2022-11-28"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


async def github_readme(name: str, token: str) -> str:
    resp = await fetch(
        f"{GITHUB_API}/repos/{name}/readme",
        headers=_gh_headers(token, "application/vnd.github.raw"),
    )
    return resp.text if resp is not None and resp.status_code == 200 else ""


def readme_cites(readme: str, paper: dict) -> str | None:
    """Why this README is about the paper (its DOI, arXiv id or title near the
    top), or None."""
    low = readme[:README_HEAD].lower()
    doi = doi_or_none(paper.get("doi"))
    if doi and doi.lower() in low:
        return f"README cites DOI {doi}"
    aid = arxiv_id(paper)
    if aid and aid.lower() in low:
        return f"README cites arXiv {aid}"
    title = str(paper.get("title") or "").strip().lower()
    if len(title) >= MIN_TITLE and fuzz.partial_ratio(title, low) >= TITLE_MATCH:
        return "README carries the paper title"
    return None


async def _sleep(seconds: float) -> None:
    await asyncio.sleep(seconds)


async def from_github(paper: dict, token: str) -> list[dict]:
    queries = []
    if doi := doi_or_none(paper.get("doi")):
        queries.append(f'"{doi}" in:readme')
    if aid := arxiv_id(paper):
        queries.append(f'"{aid}" in:readme')
    title = re.sub(r'["\s]+', " ", str(paper.get("title") or "")).strip()
    if len(title) >= MIN_TITLE:
        queries.append(f'"{title[:200]}" in:readme,description')
    if not token:
        queries = queries[:2]
    pace = GITHUB_PACE[0] if token else GITHUB_PACE[1]
    names: list[str] = []
    for i, q in enumerate(queries):
        if i:
            await _sleep(pace)
        data = await _json(
            f"{GITHUB_API}/search/repositories",
            {"q": q, "per_page": GITHUB_HITS},
            _gh_headers(token),
        )
        items = data.get("items") if isinstance(data, dict) else None
        for item in items if isinstance(items, list) else []:
            name = item.get("full_name") if isinstance(item, dict) else None
            if isinstance(name, str) and name not in names:
                names.append(name)
    out = []
    for name in names[:GITHUB_README_CHECKS]:
        why = readme_cites(await github_readme(name, token), paper)
        if why and (link := _link(f"https://github.com/{name}", "github", f"GitHub search: {why}")):
            out.append(link)
    return out


async def from_citation_cff(name: str, token: str) -> list[dict]:
    """Zenodo DOIs in a repository's CITATION.cff (its archived releases)."""
    resp = await fetch(
        f"{GITHUB_API}/repos/{name}/contents/CITATION.cff",
        headers=_gh_headers(token, "application/vnd.github.raw"),
    )
    if resp is None or resp.status_code != 200:
        return []
    out = []
    for doi in dict.fromkeys(m.group(0) for m in _ZENODO_DOI.finditer(resp.text)):
        if link := _link(doi, "citation_cff", f"CITATION.cff of {name}", "code"):
            out.append(link)
    return out[:3]


# --- Zenodo versions ----------------------------------------------------------------


async def zenodo_latest(record_id: str) -> str | None:
    """Id of the latest version of a Zenodo record. A paper usually cites the
    concept id (all versions) or the version it was written with; Zenodo
    redirects both to the newest one. None when Zenodo does not say."""
    resp = await fetch(f"{ZENODO}/api/records/{record_id}/versions/latest")
    if resp is None:
        return None
    if resp.status_code in (301, 302, 303, 307, 308):
        m = _ZENODO_API_RECORD.match(resp.headers.get("location", ""))
        return m.group(1) if m else None
    if resp.status_code == 200:
        try:
            rid = resp.json().get("id")
        except (ValueError, AttributeError):
            return None
        return str(rid) if str(rid).isdigit() else None
    return None


async def _latest_versions(found: list[dict]) -> None:
    """Point each Zenodo link at the record's latest version, in place; the
    cited id stays in the evidence."""
    cache: dict[str, str | None] = {}
    for link in found:
        m = _ZENODO_RECORD.match(link["url"])
        if not m:
            continue
        cited = m.group(1)
        if cited not in cache:
            cache[cited] = await zenodo_latest(cited)
        latest = cache[cited]
        if latest and latest != cited:
            link["url"] = f"{ZENODO}/records/{latest}"
            note = f" (cited zenodo.{cited}, latest version {latest})"
            link["evidence"] = (link.get("evidence") or "")[
                : bib_store.MAX_EVIDENCE - len(note)
            ] + note


# --- the whole search ----------------------------------------------------------------


def _authoritative(link: dict) -> bool:
    if link["kind"] != "code":
        return False
    if link["origin"] in ("huggingface", "crossref", "datacite"):
        return True
    return link["origin"] == "pdf" and str(link.get("evidence") or "").startswith("[")


async def detect(paper: dict, ctx: Context, pdf: Path | None, known: set[str]) -> list[dict]:
    """Candidate links for one paper from every source switched on, minus the
    URLs the paper already has (`known`, any status). One failing source never
    stops the others."""
    found: list[dict] = []
    doi = doi_or_none(paper.get("doi"))

    async def run(name: str, work: Coroutine[Any, Any, list[dict] | None]) -> list[dict] | None:
        if name in ctx.disabled:
            work.close()  # never awaited
            return []
        try:
            return await work
        except Exception as e:  # noqa: BLE001 - a broken reply must not stop the search
            log.info("repository search: %s failed (%s)", name, type(e).__name__)
            return []

    found += await run("pdf", from_pdf(pdf)) or []
    found += await run("huggingface", from_huggingface(paper)) or []
    crossref = await run("crossref", from_crossref(doi, ctx.mailto))
    found += crossref or []
    if crossref is None:  # no Crossref record: maybe a DataCite DOI
        found += await run("datacite", from_datacite(doi)) or []
    found += await run("zenodo", from_zenodo(paper)) or []
    # GitHub search is the noisiest source: only when no other source named the
    # paper's code (Hugging Face, Crossref/DataCite, a code availability section).
    if not any(_authoritative(f) for f in found):
        found += await run("github", from_github(paper, ctx.token)) or []
    if "github" not in ctx.disabled:
        gh = [n for n in dict.fromkeys(github_name(f["url"]) for f in found) if n]
        gh += [n for n in (github_name(u) for u in known) if n and n not in gh]
        for name in gh[:3]:
            found += await run("github", from_citation_cff(name, ctx.token)) or []
    if "zenodo" not in ctx.disabled:
        await _latest_versions(found)
    out, seen = [], set(known)
    for link in found:
        if link["url"] not in seen:
            seen.add(link["url"])
            out.append(link)
    return out


async def context(app: FastAPI, lib: Library) -> Context:
    """Token (the account's GitHub sign-in, else the server-wide one from the
    root library or env), contact address and switched-off sources (the
    library's own settings)."""
    from .routes.metadata import mailto_from
    from .routes.user_settings import secret

    timeout = app.state.settings.timeout_short
    try:
        stored = await lib.cli(["settings", "get"], timeout)
    except CLIError:
        stored = {}
    try:
        root = await app.state.cli(["settings", "get"], timeout)
    except CLIError:
        root = {}
    stored = stored if isinstance(stored, dict) else {}
    root = root if isinstance(root, dict) else {}
    from . import github_oauth

    # The account's own GitHub sign-in first (its library key), then the server's token.
    return Context(
        token=await github_oauth.fresh_token(app, lib.key) or secret(root, TOKEN_KEY)[0],
        mailto=mailto_from(stored, "CROSSREF_MAILTO"),
        disabled=frozenset(disabled(stored)),
    )


def disabled(stored: dict) -> set[str]:
    raw = stored.get(DISABLED_SETTING) if isinstance(stored, dict) else None
    return {s for s in raw.split(",") if s in SOURCES} if isinstance(raw, str) else set()


async def search_paper(app: FastAPI, lib: Library, paper: dict, ctx: Context) -> list[dict]:
    """Search one paper, store new links as candidates, record the check.
    Returns the new candidates."""
    sid = str(paper["source_id"])
    known = {r["url"] for r in await bib_store.repos(lib, sid)}
    links = await detect(paper, ctx, await pdf_path(app, lib, sid), known)
    added = await bib_store.add_repos(lib, sid, links, "candidate")
    await bib_store.mark_repo_checked(lib, sid)
    return added
