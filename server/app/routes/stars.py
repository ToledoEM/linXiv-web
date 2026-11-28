"""GitHub stars section (off by default) and the account's GitHub sign-in.

Sign-in (`/api/github/...`): OAuth device flow per account (app/github_oauth.py).
Stars (`/api/stars/...`): starred repositories of the library in view
(app/repo_store.py), imported by job `gh-stars` (app/gh_stars.py). Every stars
route answers 404 while the section is off in the library's settings.
"""

from __future__ import annotations

import csv
import io
import json
import logging
import re
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field

from .. import bib_store, gh_stars, github_oauth, readme_pdf, repo_store
from ..auth import current_user
from ..cli import CLIError
from ..jobs import JobBusy
from ..repo_url import github_name, normalize
from .common import ident, library, run
from .sources import _owner, jobs

router = APIRouter(prefix="/api", tags=["stars"])
log = logging.getLogger(__name__)


def _account(request: Request) -> str:
    """Whose GitHub sign-in: the account's own library key (`root`, `u<id>`)."""
    return str(current_user(request).get("library") or "root")


async def _stored(request: Request) -> dict:
    try:
        out = await run(request, ["settings", "get"])
    except CLIError:
        return {}
    return out if isinstance(out, dict) else {}


async def _require_on(request: Request) -> dict:
    stored = await _stored(request)
    if stored.get("web_repos_enabled") is not True:
        raise HTTPException(status_code=404, detail="the GitHub stars section is off")
    return stored


# --- GitHub sign-in ------------------------------------------------------------------


class ConnectIn(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    private: bool = False


@router.get("/github/status")
async def github_status(request: Request):
    await github_oauth.load_config(request.app)
    return github_oauth.status(request.app, _account(request))


@router.post("/github/connect")
async def github_connect(request: Request, body: ConnectIn | None = None):
    """Start the device flow; the reply holds the code to type at GitHub."""
    await github_oauth.load_config(request.app)
    try:
        return await github_oauth.start(
            request.app, _account(request), (body or ConnectIn()).private
        )
    except github_oauth.GitHubAuthError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post("/github/connect/poll")
async def github_poll(request: Request):
    await github_oauth.load_config(request.app)
    try:
        out = await github_oauth.poll(request.app, _account(request))
    except github_oauth.GitHubAuthError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {**out, **({"status": github_oauth.status(request.app, _account(request))})}


class TokenIn(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    token: str = Field(min_length=1, max_length=github_oauth.MAX_TOKEN)


@router.post("/github/token")
async def github_token(request: Request, body: TokenIn):
    """Use a personal access token instead of the OAuth sign-in: checked with
    GitHub, stored encrypted, never sent back."""
    try:
        return await github_oauth.save_token(request.app, _account(request), body.token)
    except github_oauth.GitHubAuthError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.get("/github/link")
async def github_link(request: Request, private: bool = False):
    """What "Link GitHub account" does: {device: {user_code, verification_uri,
    expires_in, interval}} for GitHub's access page (the linXiv-web app's device
    flow), or {authorize: url} when the server has its own app with a secret."""
    await github_oauth.load_config(request.app)
    account = _account(request)
    try:
        if github_oauth.flow() == "redirect":
            url = github_oauth.authorize_url(
                account, private, github_oauth.callback_url(str(request.base_url))
            )
            return {"authorize": url}
        return {"device": await github_oauth.start(request.app, account, private)}
    except github_oauth.GitHubAuthError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.get("/github/authorize")
async def github_authorize(request: Request, private: bool = False):
    """Start "Link GitHub account": off to GitHub's Authorize page."""
    await github_oauth.load_config(request.app)
    redirect_uri = github_oauth.callback_url(str(request.base_url))
    try:
        url = github_oauth.authorize_url(_account(request), private, redirect_uri)
    except github_oauth.GitHubAuthError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return RedirectResponse(url, status_code=303)


# No session needed (or sent: the cookie is SameSite=Strict and GitHub's redirect
# is cross-site); the one-time state identifies the account. Included unguarded.
callback = APIRouter(prefix="/api", tags=["stars"])


@callback.get("/github/callback")
async def github_callback(request: Request, code: str = "", state: str = "", error: str = ""):
    """GitHub sends the browser back here after Authorize (or Cancel)."""
    await github_oauth.load_config(request.app)
    done = "/settings?github={}#integrations"
    if error or not code or not state:
        return RedirectResponse(done.format("denied" if error else "error"), status_code=303)
    try:
        await github_oauth.finish(request.app, state, code)
    except github_oauth.GitHubAuthError as e:
        reason = "expired" if str(e) == "expired" else "error"
        log.info("GitHub link failed: %s", e)
        return RedirectResponse(done.format(reason), status_code=303)
    return RedirectResponse(done.format("linked"), status_code=303)


@router.delete("/github/connect")
async def github_disconnect(request: Request):
    """Forget the token here (revoke the grant at github.com/settings/applications)."""
    github_oauth.disconnect(request.app, _account(request))
    return github_oauth.status(request.app, _account(request))


# --- stars ---------------------------------------------------------------------------

Sort = Literal["name", "description", "language", "lists", "stars", "starred", "pushed", "readme"]


@router.get("/stars")
async def list_stars(
    request: Request,
    response: Response,
    q: str = "",
    list_id: int | None = Query(None, alias="list"),
    language: str | None = None,
    removed: bool = False,
    sort: Sort = "starred",
    dir: Literal["asc", "desc"] | None = None,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
):
    """Starred repositories, newest star first unless `sort` (any column) and
    `dir` say otherwise, empty values last; `q` searches name, description,
    topics and README text. `X-Total-Count` holds the number across pages."""
    await _require_on(request)
    rows, total = await repo_store.search(
        library(request), q[:200], list_id, language, removed, sort, limit, offset, dir
    )
    response.headers["X-Total-Count"] = str(total)
    return rows


@router.get("/stars/overview")
async def stars_overview(request: Request):
    """Star lists, languages and the last import's summary."""
    await _require_on(request)
    lib = library(request)
    meta = await repo_store.meta(lib)
    try:
        last = json.loads(meta.get("last_import") or "null")
    except ValueError:
        last = None
    return {
        "lists": await repo_store.lists(lib),
        "languages": await repo_store.languages(lib),
        "last_import": last,
        "running": next(
            (
                j.public()
                for j in jobs(request).list(gh_stars.KIND, lib.key)
                if j.state == "running"
            ),
            None,
        ),
    }


@router.get("/stars/export.csv")
async def export_stars(
    request: Request,
    q: str = "",
    list_id: int | None = Query(None, alias="list"),
    language: str | None = None,
    removed: bool = False,
):
    """The filtered stars as CSV: name, link, description, language, topics,
    stars, starred, lists."""
    await _require_on(request)
    rows, _ = await repo_store.search(
        library(request), q[:200], list_id, language, removed, "starred", 100_000, 0
    )
    buf = io.StringIO()
    out = csv.writer(buf)
    out.writerow(
        ["full_name", "url", "description", "language", "topics", "stars", "starred_at", "lists"]
    )
    for r in rows:
        out.writerow(
            [
                r["full_name"],
                r["url"],
                r.get("description") or "",
                r.get("language") or "",
                " ".join(r.get("topics") or []),
                r.get("stars") if r.get("stars") is not None else "",
                r.get("starred_at") or "",
                "; ".join(x["name"] for x in r.get("lists") or []),
            ]
        )
    return Response(
        buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="github-stars.csv"'},
    )


@router.post("/stars/import")
async def start_import(request: Request):
    """Job `gh-stars`: stars, star lists and READMEs (409 while one runs)."""
    stored = await _require_on(request)
    username = str(stored.get("web_github_username") or "")
    app, lib, account = request.app, library(request), _account(request)
    if not await github_oauth.fresh_token(app, account) and not gh_stars.USERNAME.match(username):
        raise HTTPException(status_code=400, detail="connect GitHub or save a GitHub user name")
    try:
        job = jobs(request).start(
            gh_stars.KIND,
            lambda j: gh_stars.run_import(app, lib, j, account, username),
            *_owner(request),
        )
    except JobBusy as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    return job.public()


class AddRepoIn(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    url: str = Field(min_length=3, max_length=500)


# One part of `owner/name` (GitHub allows up to 100 characters). Checked per part
# with a bounded quantifier, so a long input can't make the match slow.
_PART = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}")


def _full_name(raw: str) -> str | None:
    text = raw.strip()
    owner, sep, name = text.partition("/")
    if sep and "/" not in name and _PART.fullmatch(owner) and _PART.fullmatch(name):
        text = f"https://github.com/{text}"
    canon = normalize(text)
    return github_name(canon.url) if canon else None


@router.post("/stars")
async def add_star(request: Request, body: AddRepoIn):
    """Add one GitHub repository by hand (URL or owner/name): its details and
    README PDF. Imports never mark it unstarred."""
    await _require_on(request)
    name = _full_name(body.url)
    if not name:
        raise HTTPException(status_code=400, detail="not a GitHub repository link")
    lib, token = library(request), await github_oauth.fresh_token(request.app, _account(request))
    try:
        repo = await gh_stars.one_repo(name, token)
    except (gh_stars.GitHubError, gh_stars.RateLimited) as e:
        raise HTTPException(status_code=502, detail=str(e)) from e
    if repo is None:
        raise HTTPException(
            status_code=404, detail="repository not found (a private one needs GitHub connected)"
        )
    rid = await repo_store.upsert(lib, repo, "manual")
    try:
        await gh_stars.save_readme(lib, rid, repo, token)
    except (gh_stars.GitHubError, gh_stars.RateLimited, readme_pdf.ReadmePdfError) as e:
        await repo_store.set_readme(lib, rid, None, None, "", str(e)[:200])
    return await get_star(request, rid)


async def _repo(request: Request, repo_id: int) -> dict:
    await _require_on(request)
    repo = await repo_store.get(library(request), repo_id)
    if repo is None:
        raise HTTPException(status_code=404, detail="no such repository")
    return repo


@router.get("/stars/{repo_id:int}")
async def get_star(request: Request, repo_id: int):
    """One repository, with `papers`: library papers linked to it."""
    repo = await _repo(request, repo_id)
    repo.pop("pdf_file", None)
    canon = normalize(repo["url"])
    repo["papers"] = await bib_store.papers_with_repo(
        library(request), canon.url if canon else repo["url"]
    )
    return repo


@router.get("/stars/{repo_id:int}/pdf")
async def star_pdf(request: Request, repo_id: int):
    repo = await _repo(request, repo_id)
    name = repo.get("pdf_file")
    folder = repo_store.pdf_dir(library(request))
    path = (folder / str(name or "")).resolve() if name else None
    if path is None or not path.is_relative_to(folder.resolve()) or not path.is_file():
        raise HTTPException(status_code=404, detail="no README PDF for this repository")
    return FileResponse(
        path, media_type="application/pdf", filename=path.name, content_disposition_type="inline"
    )


@router.post("/stars/{repo_id:int}/readme")
async def refetch_readme(request: Request, repo_id: int):
    """Fetch and print the README again (also when its version did not change)."""
    repo = await _repo(request, repo_id)
    lib, token = library(request), await github_oauth.fresh_token(request.app, _account(request))
    try:
        await gh_stars.save_readme(lib, repo_id, repo, token, force=True)
    except (gh_stars.GitHubError, gh_stars.RateLimited, readme_pdf.ReadmePdfError) as e:
        raise HTTPException(status_code=502, detail=str(e)) from e
    return await get_star(request, repo_id)


class LinkPaperIn(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    source_id: str = Field(min_length=1, max_length=512)


@router.post("/stars/{repo_id:int}/papers")
async def link_paper(request: Request, repo_id: int, body: LinkPaperIn):
    """Link the repository to a paper (a confirmed code link on that paper)."""
    repo = await _repo(request, repo_id)
    sid = ident(body.source_id)
    paper = await run(request, ["paper", "get", "--", sid])
    if not isinstance(paper, dict) or not paper.get("source_id"):
        raise HTTPException(status_code=404, detail="paper not found")
    canon = normalize(repo["url"])
    if canon is None:
        raise HTTPException(status_code=400, detail="not a repository link")
    lib = library(request)
    link = {
        "url": canon.url,
        "kind": canon.kind,
        "host": canon.host,
        "origin": "manual",
        "evidence": None,
    }
    await bib_store.add_repos(lib, str(paper["source_id"]), [link], "confirmed")
    return {"papers": await bib_store.papers_with_repo(lib, canon.url)}


@router.delete("/stars/{repo_id:int}")
async def delete_star(request: Request, repo_id: int):
    """Drop the repository and its README PDF here (it stays starred on GitHub;
    the next import brings it back)."""
    await _require_on(request)
    if not await repo_store.delete(library(request), repo_id):
        raise HTTPException(status_code=404, detail="no such repository")
    return {"ok": True}
