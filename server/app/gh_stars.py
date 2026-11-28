"""Import a GitHub account's starred repositories into the library (job `gh-stars`).

Signed in (app/github_oauth.py): the account's own stars, including stars of
private repositories when that scope was granted, and its star lists, private
ones included (GraphQL `viewer.lists`). Not signed in: the public stars of the
GitHub user name saved in Settings, and no lists (GitHub's GraphQL API needs a
token).

For each repository the README is fetched as GitHub renders it and printed to
a PDF (app/readme_pdf.py) whose text is indexed for search; a README that did
not change since the last import (same blob sha) is not printed again. A
repository no longer starred is marked `removed_upstream`, nothing is deleted.
Stops cleanly when GitHub's rate limit runs out (the rest comes next import).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import httpx

from . import github_oauth, readme_pdf, repo_store

if TYPE_CHECKING:
    from fastapi import FastAPI

    from .jobs import Job
    from .libraries import Library

log = logging.getLogger(__name__)

KIND = "gh-stars"
API = "https://api.github.com"
GRAPHQL = "https://api.github.com/graphql"
MAX_BYTES = 8 * 1024 * 1024
MAX_PAGES = 50  # 100 stars per page: 5,000 stars per import
MAX_LISTS = 100
README_PACE = 0.2
USERNAME = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
_render_slot = asyncio.Semaphore(1)  # WeasyPrint is CPU and memory heavy

LISTS_QUERY = """
query($after: String) {
  viewer {
    lists(first: 50, after: $after) {
      pageInfo { hasNextPage endCursor }
      nodes {
        id name slug description isPrivate
        items(first: 100) {
          pageInfo { hasNextPage endCursor }
          nodes { ... on Repository { nameWithOwner } }
        }
      }
    }
  }
}
"""
LIST_ITEMS_QUERY = """
query($id: ID!, $after: String) {
  node(id: $id) {
    ... on UserList {
      items(first: 100, after: $after) {
        pageInfo { hasNextPage endCursor }
        nodes { ... on Repository { nameWithOwner } }
      }
    }
  }
}
"""


class RateLimited(Exception):
    pass


class GitHubError(Exception):
    pass


def _headers(token: str, accept: str = "application/vnd.github+json") -> dict:
    out = {
        "Accept": accept,
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "linxiv-web",
    }
    if token:
        out["Authorization"] = f"Bearer {token}"
    return out


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=30, follow_redirects=False)


async def request(
    method: str, url: str, token: str, accept: str = "application/vnd.github+json", **kw: Any
) -> httpx.Response:
    """One GitHub API call; raises RateLimited / GitHubError. Body capped."""
    try:
        async with (
            _client() as client,
            client.stream(method, url, headers=_headers(token, accept), **kw) as resp,
        ):
            body = b""
            async for chunk in resp.aiter_bytes():
                body += chunk
                if len(body) > MAX_BYTES:
                    raise GitHubError("GitHub reply too large")
            headers = {
                k: v
                for k, v in resp.headers.items()
                if k.lower() not in ("content-encoding", "content-length", "transfer-encoding")
            }
    except httpx.HTTPError as e:
        raise GitHubError(f"GitHub did not answer ({type(e).__name__})") from e
    out = httpx.Response(resp.status_code, headers=headers, content=body)
    if out.status_code in (403, 429) and out.headers.get("x-ratelimit-remaining") == "0":
        raise RateLimited("GitHub's rate limit is used up; import again later")
    return out


def repo_fields(item: dict) -> dict | None:
    """Our row from a `star+json` item ({starred_at, repo}) or a plain repo."""
    repo = item.get("repo") if isinstance(item.get("repo"), dict) else item
    name = repo.get("full_name")
    if not isinstance(name, str) or "/" not in name:
        return None
    lic = repo.get("license") if isinstance(repo.get("license"), dict) else {}
    return {
        "gh_id": repo.get("id"),
        "full_name": name,
        "url": repo.get("html_url") or f"https://github.com/{name}",
        "description": (repo.get("description") or None),
        "language": repo.get("language") or None,
        "topics": [t for t in repo.get("topics") or [] if isinstance(t, str)][:30],
        "stars": repo.get("stargazers_count"),
        "private": bool(repo.get("private")),
        "starred_at": item.get("starred_at"),
        "pushed_at": repo.get("pushed_at"),
        "license": lic.get("spdx_id") or lic.get("name"),
        "homepage": repo.get("homepage") or None,
        "default_branch": repo.get("default_branch") or "HEAD",
    }


async def starred(token: str, username: str) -> list[dict]:
    url = f"{API}/user/starred" if token else f"{API}/users/{username}/starred"
    out: list[dict] = []
    for page in range(1, MAX_PAGES + 1):
        resp = await request(
            "GET",
            url,
            token,
            "application/vnd.github.star+json",
            params={"per_page": 100, "page": page},
        )
        if resp.status_code == 401:
            raise GitHubError("GitHub refused the sign-in; connect GitHub again")
        if resp.status_code == 404:
            raise GitHubError(f"GitHub user {username} not found")
        if resp.status_code != 200:
            raise GitHubError(f"GitHub answered HTTP {resp.status_code}")
        items = resp.json()
        if not isinstance(items, list) or not items:
            break
        out += [r for r in (repo_fields(i) for i in items if isinstance(i, dict)) if r]
        if len(items) < 100:
            break
    return out


async def _graphql(token: str, query: str, variables: dict) -> dict:
    resp = await request("POST", GRAPHQL, token, json={"query": query, "variables": variables})
    if resp.status_code != 200:
        raise GitHubError(f"GitHub GraphQL answered HTTP {resp.status_code}")
    data = resp.json()
    if not isinstance(data, dict) or data.get("errors") or not isinstance(data.get("data"), dict):
        msg = (data.get("errors") or [{}])[0].get("message") if isinstance(data, dict) else None
        raise GitHubError(f"GitHub GraphQL error: {msg or 'no data'}")
    return data["data"]


def _names(conn: dict | None) -> list[str]:
    return [
        n["nameWithOwner"]
        for n in (conn or {}).get("nodes") or []
        if isinstance(n, dict) and isinstance(n.get("nameWithOwner"), str)
    ]


async def star_lists(token: str) -> list[dict]:
    """The signed-in user's star lists with their repositories (full names)."""
    out: list[dict] = []
    after = None
    while len(out) < MAX_LISTS:
        data = await _graphql(token, LISTS_QUERY, {"after": after})
        conn = ((data.get("viewer") or {}).get("lists")) or {}
        for node in conn.get("nodes") or []:
            if not isinstance(node, dict) or not node.get("id"):
                continue
            items = node.get("items") or {}
            names = _names(items)
            info = items.get("pageInfo") or {}
            cursor = info.get("endCursor")
            while info.get("hasNextPage") and cursor:
                more = await _graphql(token, LIST_ITEMS_QUERY, {"id": node["id"], "after": cursor})
                page = ((more.get("node") or {}).get("items")) or {}
                names += _names(page)
                info = page.get("pageInfo") or {}
                cursor = info.get("endCursor")
            out.append(
                {
                    "gh_id": str(node["id"]),
                    "name": str(node.get("name") or node.get("slug") or "list"),
                    "slug": node.get("slug"),
                    "description": node.get("description"),
                    "is_private": bool(node.get("isPrivate")),
                    "repos": names,
                }
            )
        page_info = conn.get("pageInfo") or {}
        if not page_info.get("hasNextPage"):
            break
        after = page_info.get("endCursor")
    return out


async def one_repo(full_name: str, token: str) -> dict | None:
    """One repository's row (`GET /repos/{owner}/{name}`); None when GitHub has
    no such repository visible to this token."""
    resp = await request("GET", f"{API}/repos/{full_name}", token)
    if resp.status_code in (404, 451):
        return None
    if resp.status_code == 401:
        raise GitHubError("GitHub refused the sign-in; connect GitHub again")
    if resp.status_code != 200:
        raise GitHubError(f"GitHub answered HTTP {resp.status_code}")
    data = resp.json()
    return repo_fields(data) if isinstance(data, dict) else None


def _pdf_name(full_name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", full_name.replace("/", "__")) + ".pdf"


async def save_readme(lib: Library, rid: int, repo: dict, token: str, force: bool = False) -> str:
    """Fetch, print and index one README. Returns new | unchanged | none.
    `force` prints it again even when its version did not change."""
    meta = await request("GET", f"{API}/repos/{repo['full_name']}/readme", token)
    if meta.status_code == 404:
        await repo_store.set_readme(lib, rid, None, None, "", "no README")
        return "none"
    if meta.status_code != 200:
        raise GitHubError(f"README: HTTP {meta.status_code}")
    info = meta.json() if meta.content else {}
    sha = info.get("sha") if isinstance(info, dict) else None
    version = f"{sha}:{readme_pdf.RENDER_VERSION}" if sha else None
    if not force and version and version == await repo_store.readme_sha(lib, rid):
        return "unchanged"
    rendered = await request(
        "GET", f"{API}/repos/{repo['full_name']}/readme", token, "application/vnd.github.html"
    )
    if rendered.status_code != 200:
        raise GitHubError(f"README HTML: HTTP {rendered.status_code}")
    folder = os.path.dirname(str(info.get("path") or ""))
    base = f"https://raw.githubusercontent.com/{repo['full_name']}/{repo['default_branch']}/"
    base += f"{folder}/" if folder else ""
    full = await repo_store.get(lib, rid) or repo
    async with _render_slot:
        pdf, text = await asyncio.to_thread(readme_pdf.render, full, rendered.text, base, token)
    target = repo_store.pdf_dir(lib)
    target.mkdir(mode=0o700, exist_ok=True)
    name = _pdf_name(repo["full_name"])
    tmp = target / (name + ".tmp")
    tmp.write_bytes(pdf)
    os.replace(tmp, target / name)
    await repo_store.set_readme(lib, rid, version, name, text, None)
    return "new"


async def run_import(app: FastAPI, lib: Library, job: Job, account: str, username: str) -> None:
    token = await github_oauth.fresh_token(app, account)
    if not token and not USERNAME.match(username or ""):
        raise GitHubError("connect GitHub or save a GitHub user name first")
    job.result = {
        "starred": 0,
        "lists": 0,
        "readmes_new": 0,
        "readmes_unchanged": 0,
        "no_readme": 0,
        "removed": 0,
        "failed": 0,
    }
    job.current = "stars"
    try:
        repos = await starred(token, username)
    except GitHubError as e:
        if token and "refused the sign-in" in str(e):
            github_oauth.disconnect(app, account)
        raise
    job.total = len(repos)
    ids = []
    for repo in repos:
        ids.append(await repo_store.upsert(lib, repo))
    job.result["starred"] = len(repos)
    job.result["removed"] = await repo_store.mark_removed(lib, {r["full_name"] for r in repos})
    if token:
        job.current = "star lists"
        try:
            job.result["lists"] = await repo_store.set_lists(lib, await star_lists(token))
        except GitHubError as e:
            job.errors.append({"source_id": "star lists", "error": str(e)})
    stopped = None
    for i, (rid, repo) in enumerate(zip(ids, repos, strict=True)):
        if job.cancel_requested:
            break
        job.current = repo["full_name"]
        try:
            outcome = await save_readme(lib, rid, repo, token)
            key = {"new": "readmes_new", "unchanged": "readmes_unchanged"}.get(outcome, "no_readme")
            job.result[key] += 1
        except RateLimited as e:
            stopped = str(e)
            break
        except (GitHubError, readme_pdf.ReadmePdfError) as e:
            job.result["failed"] += 1
            job.errors.append({"source_id": repo["full_name"], "error": str(e)})
            await repo_store.set_readme(lib, rid, None, None, "", str(e)[:200])
        job.done = i + 1
        await asyncio.sleep(README_PACE)
    if stopped:
        job.errors.append({"source_id": "rate limit", "error": stopped})
    summary = {
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "signed_in": bool(token),
        "username": username if not token else None,
        **job.result,
        "rate_limited": bool(stopped),
    }
    await repo_store.set_meta(lib, "last_import", json.dumps(summary))
