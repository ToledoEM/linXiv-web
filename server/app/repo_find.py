"""Find code and data repositories of papers (maintenance operation).

Searches papers for repository links (app/repo_detect.py) and stores what it
finds as candidates to review in the Library ("Links to review" filter) or on
each paper page. Nothing is confirmed here.

Scope (Settings → Server Admin, `web_maint_repos` {scope}): papers never
searched, or also those last searched more than STALE_DAYS ago. At most
MAX_PER_RUN papers per library per run, so a large library is covered over
several nights instead of one long run.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from . import bib_store, repo_detect
from .cli import CLIError
from .maintenance import Op, parse_setting, report_path, write_report

if TYPE_CHECKING:
    from fastapi import FastAPI

    from .jobs import Job
    from .libraries import Library

REPORT = "repo-detect.json"
OPTIONS_SETTING = "web_maint_repos"
SCOPES = ("unchecked", "stale")
DEFAULT_SCOPE = "unchecked"
STALE_DAYS = 180
MAX_PER_RUN = 200
PACE_SECONDS = 1.0


def options_from(stored: dict) -> dict:
    scope = parse_setting(stored.get(OPTIONS_SETTING)).get("scope")
    return {"scope": scope if scope in SCOPES else DEFAULT_SCOPE}


def due(sid: str, checked: dict[str, str], scope: str, now: datetime) -> bool:
    last = checked.get(sid)
    if last is None:
        return True
    if scope != "stale":
        return False
    try:
        when = datetime.fromisoformat(last)
    except ValueError:
        return True
    return when < now - timedelta(days=STALE_DAYS)


async def find(app: FastAPI, lib: Library, job: Job) -> dict:
    out = {"searched": 0, "found": 0, "left": 0}
    scope = options_from(await app.state.maintenance.stored())["scope"]
    s = app.state.settings
    papers = [p for p in await lib.cli(["list"], s.timeout_long) or [] if isinstance(p, dict)]
    checked = await bib_store.repo_checked(lib)
    now = datetime.now(UTC)
    todo = [
        p for p in papers if p.get("source_id") and due(str(p["source_id"]), checked, scope, now)
    ]
    out["left"] = max(0, len(todo) - MAX_PER_RUN)
    if not todo:
        return out
    ctx = await repo_detect.context(app, lib)
    for i, paper in enumerate(todo[:MAX_PER_RUN]):
        if job.cancel_requested:
            break
        if i:
            await asyncio.sleep(PACE_SECONDS)
        sid = str(paper["source_id"])
        job.current = f"{lib.key}: {sid}"
        try:
            added = await repo_detect.search_paper(app, lib, paper, ctx)
        except CLIError as e:
            job.errors.append({"source_id": sid, "error": e.message})
            continue
        out["searched"] += 1
        out["found"] += len(added)
    write_report(
        report_path(lib, REPORT),
        {
            "scope": scope,
            "checked_on": now.date().isoformat(),
            "to_review": await bib_store.count_repos(lib, "candidate"),
        },
    )
    return out


OP = Op(
    "find-repos",
    "Find repositories",
    "Looks for each paper's code and data repositories (links in the PDF, Hugging Face Papers,"
    " Crossref and DataCite relations, Zenodo, GitHub search) and lists what it finds as links"
    f" to review. Nothing is linked until you confirm it. Up to {MAX_PER_RUN} papers per"
    " library per run.",
    find,
)
