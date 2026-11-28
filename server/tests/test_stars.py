"""GitHub stars section: store, import job, routes, README PDF."""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app import bib_store, gh_stars, github_oauth, readme_pdf, repo_store
from app.main import create_app


def _weasy_ok() -> bool:
    try:
        import weasyprint  # noqa: F401
    except OSError:
        return False
    return True


HAS_WEASY = _weasy_ok()


@dataclass
class Lib:
    data_dir: Path
    key: str = "root"


def _repo(name, **kw):
    return {
        "full_name": name,
        "url": f"https://github.com/{name}",
        "description": kw.get("description", f"about {name}"),
        "language": kw.get("language", "Python"),
        "topics": kw.get("topics", ["single-cell"]),
        "stars": kw.get("stars", 10),
        "private": kw.get("private", False),
        "starred_at": kw.get("starred_at", "2026-01-01T00:00:00Z"),
        "default_branch": "main",
    }


# --- store ---------------------------------------------------------------------------


def test_store_search_lists_and_removed(tmp_path):
    lib = Lib(tmp_path)
    run = asyncio.run
    a = run(repo_store.upsert(lib, _repo("lab/scanpy-tools", starred_at="2026-03-01")))
    b = run(repo_store.upsert(lib, _repo("me/private-notes", private=True, language="R")))
    run(
        repo_store.set_readme(
            lib, a, "sha1", "lab__scanpy-tools.pdf", "Leiden clustering guide", None
        )
    )
    rows, total = run(repo_store.search(lib))
    assert total == 2 and [r["full_name"] for r in rows] == ["lab/scanpy-tools", "me/private-notes"]
    assert rows[0]["has_pdf"] is True and rows[1]["private"] is True
    # README text is searchable, prefix match, FTS operators in input are harmless
    assert [r["id"] for r in run(repo_store.search(lib, q="leid"))[0]] == [a]
    assert run(repo_store.search(lib, q='"clust'))[1] == 1
    assert run(repo_store.search(lib, q='clust" OR NEAR('))[1] == 0  # every word must match
    assert [r["id"] for r in run(repo_store.search(lib, language="R"))[0]] == [b]
    # lists, including members unknown to the library
    n = run(
        repo_store.set_lists(
            lib,
            [
                {
                    "gh_id": "L1",
                    "name": "Single cell",
                    "is_private": True,
                    "repos": ["lab/scanpy-tools", "x/unknown"],
                },
                {"gh_id": "L2", "name": "Empty"},
            ],
        )
    )
    assert n == 2
    lists = {x["name"]: x for x in run(repo_store.lists(lib))}
    assert lists["Single cell"]["count"] == 1 and lists["Single cell"]["is_private"] is True
    lid = lists["Single cell"]["id"]
    assert [r["id"] for r in run(repo_store.search(lib, list_id=lid))[0]] == [a]
    assert run(repo_store.get(lib, a))["lists"][0]["name"] == "Single cell"
    # a re-import without L2 drops it; an unstarred repo is marked, not deleted
    run(repo_store.set_lists(lib, [{"gh_id": "L1", "name": "Single-cell", "repos": []}]))
    assert [x["name"] for x in run(repo_store.lists(lib))] == ["Single-cell"]
    assert run(repo_store.mark_removed(lib, {"lab/scanpy-tools"})) == 1
    assert run(repo_store.search(lib))[1] == 1
    assert run(repo_store.search(lib, removed=True))[1] == 2
    # starring it again clears the mark; the README stays indexed
    run(repo_store.upsert(lib, _repo("me/private-notes")))
    assert run(repo_store.search(lib))[1] == 2
    assert run(repo_store.search(lib, q="leiden"))[1] == 1
    assert run(repo_store.readme_sha(lib, a)) == "sha1"
    # delete removes the PDF file too
    folder = repo_store.pdf_dir(lib)
    folder.mkdir()
    (folder / "lab__scanpy-tools.pdf").write_bytes(b"%PDF-")
    assert run(repo_store.delete(lib, a)) is True
    assert not (folder / "lab__scanpy-tools.pdf").exists()
    assert run(repo_store.delete(lib, a)) is False
    assert run(repo_store.backup_to(lib, tmp_path / "copy.db")) is True


# --- README PDF ----------------------------------------------------------------------


def test_readme_text_and_page():
    text = readme_pdf.html_text(
        "<h1>Tool</h1><p>Run <code>x</code></p><script>bad()</script><ul><li>a</li></ul>"
    )
    assert "Tool" in text and "Run x" in text and "bad()" not in text
    doc = readme_pdf.page(
        {**_repo("a/b", description="<script>x</script>"), "lists": [{"name": "L&1"}]}, "<p>hi</p>"
    )
    assert "&lt;script&gt;" in doc and "L&amp;1" in doc


def test_fetcher_refuses_private_hosts_and_schemes(monkeypatch):
    if not HAS_WEASY:
        pytest.skip("WeasyPrint libraries missing (server-test image has them)")
    f = readme_pdf.make_fetcher("tok")
    for url in (
        "file:///etc/passwd",
        "ftp://x.org/a.png",
        "http://127.0.0.1/a.png",
        "http://10.0.0.5/x",
    ):
        with pytest.raises(ValueError):
            f.fetch(url)
    assert f.fetch("data:image/png;base64,iVBORw0KGgo=") is not None


def test_fetcher_sends_token_only_to_github(monkeypatch):
    if not HAS_WEASY:
        pytest.skip("WeasyPrint libraries missing (server-test image has them)")
    seen: list[httpx.Request] = []

    def handler(request):
        seen.append(request)
        if request.headers["host"] == "redirect.example":
            return httpx.Response(
                302, headers={"Location": "https://raw.githubusercontent.com/a/b/x.png"}
            )
        return httpx.Response(200, content=b"\x89PNG", headers={"Content-Type": "image/png"})

    real = httpx.Client
    monkeypatch.setattr(readme_pdf, "_public_ip", lambda host: "93.184.216.34")
    monkeypatch.setattr(
        readme_pdf.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **kw)
    )
    f = readme_pdf.make_fetcher("gho_tok")
    f.fetch("https://img.shields.io/badge.svg")
    f.fetch("https://redirect.example/a")
    hosts = [(r.headers["host"], r.headers.get("authorization")) for r in seen]
    assert hosts == [
        ("img.shields.io", None),
        ("redirect.example", None),
        ("raw.githubusercontent.com", "Bearer gho_tok"),
    ]


def test_fetcher_size_cap(monkeypatch):
    if not HAS_WEASY:
        pytest.skip("WeasyPrint libraries missing (server-test image has them)")
    real = httpx.Client
    big = b"x" * (readme_pdf.MAX_FILE + 1)
    monkeypatch.setattr(readme_pdf, "_public_ip", lambda host: "93.184.216.34")
    monkeypatch.setattr(
        readme_pdf.httpx,
        "Client",
        lambda **kw: real(
            transport=httpx.MockTransport(lambda r: httpx.Response(200, content=big)), **kw
        ),
    )
    with pytest.raises(ValueError, match="too large"):
        readme_pdf.make_fetcher().fetch("https://example.org/huge.png")


@pytest.mark.skipif(
    not HAS_WEASY, reason="WeasyPrint libraries missing (server-test image has them)"
)
def test_render_real_pdf(monkeypatch):
    monkeypatch.setattr(
        readme_pdf, "_public_ip", lambda host: (_ for _ in ()).throw(ValueError("offline"))
    )
    pdf, text = readme_pdf.render(
        _repo("lab/tool"),
        '<h1>Tool</h1><p>Leiden clustering <img src="https://example.org/broken.png"></p>',
        "https://raw.githubusercontent.com/lab/tool/main/",
    )
    assert pdf.startswith(b"%PDF-") and "Leiden clustering" in text
    import io

    from pypdf import PdfReader

    pages = PdfReader(io.BytesIO(pdf)).pages
    # one web-width page as tall as the README, not A4
    assert len(pages) == 1
    width, height = float(pages[0].mediabox.width), float(pages[0].mediabox.height)
    assert round(width) == round(readme_pdf.WIDTH_PX * 0.75) and height < 600
    assert "Leiden clustering" in pages[0].extract_text()


# --- import job + routes -------------------------------------------------------------


@pytest.fixture
def gh(monkeypatch):
    """Fake GitHub API for the import: stars pages, lists, READMEs."""
    state: dict = {
        "stars": [
            {
                "starred_at": "2026-05-01T00:00:00Z",
                "repo": {
                    "id": 1,
                    "full_name": "lab/tool",
                    "html_url": "https://github.com/lab/tool",
                    "description": "A tool",
                    "language": "Python",
                    "topics": ["rna"],
                    "stargazers_count": 5,
                    "private": False,
                    "default_branch": "main",
                    "license": {"spdx_id": "MIT"},
                },
            },
            {
                "starred_at": "2026-04-01T00:00:00Z",
                "repo": {
                    "id": 2,
                    "full_name": "me/secret",
                    "private": True,
                    "default_branch": "dev",
                },
            },
        ],
        "calls": [],
        "readme_sha": "s1",
        "rate_limited": False,
    }

    async def request(method, url, token, accept="application/vnd.github+json", **kw):
        state["calls"].append((method, url, token, accept, kw))
        if state["rate_limited"] and url.endswith("/readme"):
            raise gh_stars.RateLimited("GitHub's rate limit is used up; import again later")
        if url.endswith("/starred"):
            page = kw["params"]["page"]
            return httpx.Response(200, json=state["stars"] if page == 1 else [])
        if url == gh_stars.GRAPHQL:
            q = kw["json"]["query"]
            if "viewer" in q:
                return httpx.Response(
                    200,
                    json={
                        "data": {
                            "viewer": {
                                "lists": {
                                    "pageInfo": {"hasNextPage": False},
                                    "nodes": [
                                        {
                                            "id": "UL_1",
                                            "name": "Tools",
                                            "slug": "tools",
                                            "description": None,
                                            "isPrivate": True,
                                            "items": {
                                                "pageInfo": {
                                                    "hasNextPage": True,
                                                    "endCursor": "c1",
                                                },
                                                "nodes": [{"nameWithOwner": "lab/tool"}],
                                            },
                                        }
                                    ],
                                }
                            }
                        }
                    },
                )
            return httpx.Response(
                200,
                json={
                    "data": {
                        "node": {
                            "items": {
                                "pageInfo": {"hasNextPage": False},
                                "nodes": [{"nameWithOwner": "me/secret"}],
                            }
                        }
                    }
                },
            )
        if url.endswith("/me/secret/readme"):
            return httpx.Response(404)
        if url.endswith("/readme"):
            if accept == "application/vnd.github.html":
                return httpx.Response(200, text="<h1>Tool</h1><p>Leiden clustering guide</p>")
            return httpx.Response(200, json={"sha": state["readme_sha"], "path": "docs/README.md"})
        return httpx.Response(404)

    def render(repo, html, base, token=""):
        state["render_base"] = base
        return b"%PDF-1.4 fake", readme_pdf.html_text(html)

    monkeypatch.setattr(gh_stars, "request", request)
    monkeypatch.setattr(gh_stars.readme_pdf, "render", render)
    monkeypatch.setattr(gh_stars, "README_PACE", 0)
    return state


@pytest.fixture
def stored(fake):
    s: dict = {"web_repos_enabled": True}

    def update(argv):
        s[argv[-2]] = json.loads(argv[-1])
        return {}

    fake.on("settings", "get", result=lambda _: s)
    fake.on("settings", "update", result=update)
    fake.on(
        "paper",
        "get",
        result=lambda argv: {"source_id": argv[-1], "title": "P", "authors": [], "tags": []},
    )
    return s


def _wait(c, job):
    for _ in range(300):
        job = c.get(f"/api/jobs/{job['id']}").json()
        if job["state"] != "running":
            return job
        time.sleep(0.02)
    raise AssertionError("job did not finish")


def _sign_in(app, token="gho_tok"):
    from cryptography.fernet import Fernet  # noqa: F401

    enc = github_oauth._fernet(app.state.settings.data_dir).encrypt(token.encode()).decode()
    app.state.auth.state.set_github_auth("root", "octo", "read:user,repo", enc)


def test_section_off_by_default(client, fake):
    fake.on("settings", "get", result={})
    assert client.get("/api/stars").status_code == 404
    assert client.post("/api/stars/import").status_code == 404


def test_import_signed_in(settings, fake, stored, gh):
    with TestClient(create_app(settings, fake)) as c:
        _sign_in(c.app)
        job = _wait(c, c.post("/api/stars/import").json())
        assert job["state"] == "done", job
        assert job["result"] == {
            "starred": 2,
            "lists": 1,
            "readmes_new": 1,
            "readmes_unchanged": 0,
            "no_readme": 1,
            "removed": 0,
            "failed": 0,
        }
        # signed in: own stars, token on every call, README base is its folder
        assert gh["calls"][0][1].endswith("/user/starred") and gh["calls"][0][2] == "gho_tok"
        assert gh["render_base"] == "https://raw.githubusercontent.com/lab/tool/main/docs/"
        r = c.get("/api/stars", params={"q": "leiden"})
        assert r.headers["X-Total-Count"] == "1"
        tool = r.json()[0]
        assert tool["full_name"] == "lab/tool" and tool["license"] == "MIT" and tool["has_pdf"]
        assert [x["name"] for x in tool["lists"]] == ["Tools"]
        ov = c.get("/api/stars/overview").json()
        assert ov["lists"][0]["count"] == 2  # second page of list items fetched
        assert ov["last_import"]["signed_in"] is True and ov["languages"] == ["Python"]
        pdf = c.get(f"/api/stars/{tool['id']}/pdf")
        assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF-")
        secret = next(x for x in c.get("/api/stars").json() if x["full_name"] == "me/secret")
        assert secret["private"] is True
        assert c.get(f"/api/stars/{secret['id']}/pdf").status_code == 404

        # second import: unchanged README is not printed again
        gh["calls"].clear()
        job = _wait(c, c.post("/api/stars/import").json())
        assert job["result"]["readmes_unchanged"] == 1 and job["result"]["readmes_new"] == 0
        assert not [x for x in gh["calls"] if x[3] == "application/vnd.github.html"]

        # unstarred upstream: marked, kept
        gh["stars"] = gh["stars"][:1]
        job = _wait(c, c.post("/api/stars/import").json())
        assert job["result"]["removed"] == 1
        assert c.get("/api/stars").headers["X-Total-Count"] == "1"
        assert c.get("/api/stars", params={"removed": "true"}).headers["X-Total-Count"] == "2"

        csv = c.get("/api/stars/export.csv")
        assert csv.headers["content-type"].startswith("text/csv")
        assert "lab/tool,https://github.com/lab/tool,A tool,Python,rna,5" in csv.text


def test_import_by_username_and_rate_limit(settings, fake, stored, gh):
    stored["web_github_username"] = "octo"
    gh["rate_limited"] = True
    with TestClient(create_app(settings, fake)) as c:
        job = _wait(c, c.post("/api/stars/import").json())
    assert job["state"] == "done", job
    assert gh["calls"][0][1].endswith("/users/octo/starred") and gh["calls"][0][2] == ""
    assert job["result"]["lists"] == 0  # GraphQL needs a token
    assert job["errors"][-1]["source_id"] == "rate limit"
    assert not [x for x in gh["calls"] if x[1] == gh_stars.GRAPHQL]


def test_import_needs_sign_in_or_username(client, stored):
    r = client.post("/api/stars/import")
    assert r.status_code == 400 and "user name" in r.json()["detail"]


def test_link_star_to_paper(settings, fake, stored, gh):
    with TestClient(create_app(settings, fake)) as c:
        _sign_in(c.app)
        _wait(c, c.post("/api/stars/import").json())
        tool = c.get("/api/stars", params={"q": "tool"}).json()[0]
        r = c.post(f"/api/stars/{tool['id']}/papers", json={"source_id": "doi:10.1/p"})
        assert r.json() == {"papers": ["doi:10.1/p"]}
        assert c.get(f"/api/stars/{tool['id']}").json()["papers"] == ["doi:10.1/p"]
        lib = c.app.state.libraries.get("root")
        links = asyncio.run(bib_store.repos(lib, "doi:10.1/p"))
        assert [(x["url"], x["status"], x["origin"]) for x in links] == [
            ("https://github.com/lab/tool", "confirmed", "manual")
        ]
        assert c.delete(f"/api/stars/{tool['id']}").json() == {"ok": True}
        assert c.get(f"/api/stars/{tool['id']}").status_code == 404


def test_expired_sign_in_disconnects(settings, fake, stored, monkeypatch):
    async def request(method, url, token, accept="", **kw):
        return httpx.Response(401)

    monkeypatch.setattr(gh_stars, "request", request)
    with TestClient(create_app(settings, fake)) as c:
        _sign_in(c.app)
        job = _wait(c, c.post("/api/stars/import").json())
        assert job["state"] == "failed" and "connect GitHub again" in job["error"]
        assert c.get("/api/github/status").json()["connected"] is False


def test_repo_fields():
    assert gh_stars.repo_fields({"repo": {"full_name": "nope"}}) is None
    got = gh_stars.repo_fields({"full_name": "a/b", "topics": ["x", 3]})
    assert got["url"] == "https://github.com/a/b" and got["topics"] == ["x"]
    assert gh_stars._pdf_name("a/b c") == "a__b_c.pdf"


def test_add_repository_by_hand_and_refetch(settings, fake, stored, gh):
    gh_calls = gh["calls"]

    async def request(method, url, token, accept="application/vnd.github+json", **kw):
        if url.endswith("/repos/lab/added"):
            gh_calls.append((method, url, token, accept, kw))
            return httpx.Response(
                200,
                json={
                    "id": 9,
                    "full_name": "lab/added",
                    "html_url": "https://github.com/lab/added",
                    "default_branch": "main",
                },
            )
        if url.endswith("/repos/lab/missing"):
            return httpx.Response(404)
        return await original(method, url, token, accept, **kw)

    original = gh_stars.request
    gh_stars.request = request
    try:
        with TestClient(create_app(settings, fake)) as c:
            assert c.post("/api/stars", json={"url": "not a repo"}).status_code == 400
            assert c.post("/api/stars", json={"url": "lab/missing"}).status_code == 404
            r = c.post("/api/stars", json={"url": "https://github.com/lab/added.git"})
            assert r.status_code == 200, r.text
            added = r.json()
            assert added["full_name"] == "lab/added" and added["has_pdf"] is True
            # an import of stars that do not include it never marks it unstarred
            _sign_in(c.app)
            _wait(c, c.post("/api/stars/import").json())
            row = next(x for x in c.get("/api/stars").json() if x["full_name"] == "lab/added")
            assert row["removed_upstream"] is False
            # fetch the README again even though its version did not change
            gh_calls.clear()
            r = c.post(f"/api/stars/{added['id']}/readme")
            assert r.status_code == 200
            assert [x for x in gh_calls if x[3] == "application/vnd.github.html"]
    finally:
        gh_stars.request = original


def test_every_column_sorts_both_ways_empty_last(tmp_path):
    lib = Lib(tmp_path)
    run = asyncio.run
    a = run(
        repo_store.upsert(
            lib,
            _repo("a/alpha", stars=5, language="Rust", description="zeta", starred_at="2026-01-03"),
        )
    )
    b = run(
        repo_store.upsert(
            lib, _repo("b/beta", stars=50, language=None, description="", starred_at="2026-01-01")
        )
    )
    c = run(
        repo_store.upsert(
            lib,
            _repo(
                "c/gamma", stars=None, language="Go", description="alpha", starred_at="2026-01-02"
            ),
        )
    )
    run(repo_store.set_lists(lib, [{"gh_id": "L1", "name": "Tools", "repos": ["c/gamma"]}]))
    run(repo_store.set_readme(lib, a, "s", "a.pdf", "", None))

    def order(sort, direction=None):
        rows, _ = run(repo_store.search(lib, sort=sort, direction=direction))
        return [r["id"] for r in rows]

    assert order("name") == [a, b, c]
    assert order("name", "desc") == [c, b, a]
    assert order("stars") == [b, a, c]  # high first; no stars last
    assert order("stars", "asc") == [a, b, c]
    assert order("language") == [c, a, b]  # Go, Rust, none last
    assert order("language", "desc") == [a, c, b]
    assert order("description") == [c, a, b]  # blank counts as empty
    assert order("lists") == [c, a, b][:1] + order("lists")[1:]
    assert order("lists")[0] == c
    assert order("starred") == [a, c, b]
    assert order("readme")[0] == a


def test_owner_name_check():
    from app.routes.stars import _full_name

    assert _full_name("lab/tool") == "lab/tool"
    assert _full_name(" https://github.com/lab/tool.git ") == "lab/tool"
    assert _full_name("lab/tool/extra") is None
    assert _full_name("0" * 499 + "/") is None
    assert _full_name("a" * 101 + "/x") is None
