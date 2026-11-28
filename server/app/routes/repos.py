"""Code and data repository links of papers (app/bib_store.py `paper_repo`).

A link typed in by hand is confirmed at once. A search (one paper, a batch
job, or the "Find repositories" maintenance operation) only adds candidates;
each is confirmed or rejected here. Rejected links are kept so no search
offers them again, until restored (PATCH back to candidate) or reset for the
whole library.
"""

from __future__ import annotations

import asyncio
from typing import Literal

from fastapi import APIRouter, FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from .. import bib_store, repo_detect
from ..cli import CLIError
from ..jobs import Job, JobBusy
from ..libraries import Library
from ..repo_url import MAX_URL, normalize
from .common import ident, library, run
from .sources import _owner, jobs

router = APIRouter(prefix="/api", tags=["repositories"])

KIND = "repo-detect"
MAX_BATCH = 1000
PACE_SECONDS = 1.0  # between papers in a batch: the sources are shared services

Kind = Literal["code", "data"]


async def _paper(request: Request, source_id: str) -> dict:
    paper = await run(request, ["paper", "get", "--", ident(source_id)])
    if not isinstance(paper, dict) or not paper.get("source_id"):
        raise HTTPException(status_code=404, detail="paper not found")
    return paper


async def _listing(lib: Library, sid: str) -> dict:
    return {"source_id": sid, "links": await bib_store.repos(lib, sid)}


class LinkIn(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    url: str = Field(min_length=1, max_length=MAX_URL)
    kind: Kind | None = None


class LinkPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    status: Literal["confirmed", "candidate", "rejected"] | None = None
    kind: Kind | None = None


class DetectBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    ids: list[str] = Field(min_length=1, max_length=MAX_BATCH)


# Library-wide routes first: /papers/{id:path}/... below would not catch them,
# but keep them apart from the paper routes all the same.


@router.get("/repo-links/rejected")
async def rejected_count(request: Request):
    """How many rejected links the library keeps hidden."""
    return {"count": await bib_store.count_repos(library(request), "rejected")}


@router.post("/repo-links/rejected/reset")
async def reset_rejected(request: Request):
    """Forget every rejected link, so the next search can offer it again."""
    return {"reset": await bib_store.reset_rejected(library(request))}


@router.get("/repo-links/candidates")
async def candidates(request: Request):
    """Papers with links waiting for review, each with those links."""
    lib = library(request)
    ids = await bib_store.candidate_ids(lib)
    rows = await bib_store.repos_many(lib, ids, ("candidate",))
    return {"papers": [{"source_id": sid, "links": rows.get(sid, [])} for sid in ids]}


async def _batch(app: FastAPI, lib: Library, job: Job, ids: list[str]) -> None:
    job.total = len(ids)
    job.result = {"searched": 0, "found": 0, "missing": 0}
    ctx = await repo_detect.context(app, lib)
    timeout = app.state.settings.timeout_short
    for i, sid in enumerate(ids):
        if job.cancel_requested:
            break
        if i:
            await asyncio.sleep(PACE_SECONDS)
        job.current = sid
        try:
            paper = await lib.cli(["paper", "get", "--", sid], timeout)
            if not isinstance(paper, dict) or not paper.get("source_id"):
                job.result["missing"] += 1
            else:
                added = await repo_detect.search_paper(app, lib, paper, ctx)
                job.result["searched"] += 1
                job.result["found"] += len(added)
        except CLIError as e:
            job.errors.append({"source_id": sid, "error": e.message})
        job.done = i + 1


@router.post("/repo-links/detect")
async def start_batch(request: Request, body: DetectBody):
    """Search many papers in the background (job kind `repo-detect`)."""
    ids = list(dict.fromkeys(ident(i) for i in body.ids))
    app, lib = request.app, library(request)
    try:
        job = jobs(request).start(KIND, lambda j: _batch(app, lib, j, ids), *_owner(request))
    except JobBusy as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    return job.public()


@router.get("/papers/{source_id:path}/repos")
async def list_links(request: Request, source_id: str):
    """Every link of the paper: confirmed, candidates and rejected."""
    return await _listing(library(request), ident(source_id))


@router.post("/papers/{source_id:path}/repos")
async def add_link(request: Request, source_id: str, body: LinkIn):
    """Add a link by hand (confirmed). A repository host link or data DOI is
    stored in its canonical form; any other http(s) link as typed."""
    paper = await _paper(request, source_id)
    found = normalize(body.url, allow_other=True)
    if not found:
        raise HTTPException(status_code=400, detail="not an http(s) link or data DOI")
    link = {
        "url": found.url,
        "kind": body.kind or found.kind,
        "host": found.host,
        "origin": "manual",
        "evidence": None,
    }
    sid = str(paper["source_id"])
    lib = library(request)
    await bib_store.add_repos(lib, sid, [link], "confirmed")
    return await _listing(lib, sid)


@router.post("/papers/{source_id:path}/repos/detect")
async def detect_one(request: Request, source_id: str):
    """Search every source switched on for this paper now. New links are
    candidates; returns the paper's links and how many are new."""
    paper = await _paper(request, source_id)
    lib = library(request)
    ctx = await repo_detect.context(request.app, lib)
    added = await repo_detect.search_paper(request.app, lib, paper, ctx)
    return {**await _listing(lib, str(paper["source_id"])), "new": len(added)}


@router.patch("/papers/{source_id:path}/repos/{repo_id:int}")
async def update_link(request: Request, source_id: str, repo_id: int, body: LinkPatch):
    """Confirm, reject or restore (back to candidate) a link, or change its kind."""
    if body.status is None and body.kind is None:
        raise HTTPException(status_code=400, detail="nothing to change")
    lib = library(request)
    sid = ident(source_id)
    if await bib_store.set_repo(lib, sid, repo_id, body.status, body.kind) is None:
        raise HTTPException(status_code=404, detail="no such link")
    return await _listing(lib, sid)


@router.delete("/papers/{source_id:path}/repos/{repo_id:int}")
async def delete_link(request: Request, source_id: str, repo_id: int):
    lib = library(request)
    sid = ident(source_id)
    if not await bib_store.delete_repo(lib, sid, repo_id):
        raise HTTPException(status_code=404, detail="no such link")
    return await _listing(lib, sid)
