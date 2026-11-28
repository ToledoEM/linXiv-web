"""Repository links: storage (app/bib_store.py), routes, batch job, maintenance op."""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import bib_store, repo_detect, repo_find
from app.main import create_app

SID = "doi:10.1/paper"
PAPER = {"source_id": SID, "title": "A paper", "doi": "10.1/paper", "tags": []}


@dataclass
class Lib:
    data_dir: Path


def _link(url, origin="pdf", kind="code", host="github"):
    return {"url": url, "kind": kind, "host": host, "origin": origin, "evidence": "e"}


@pytest.fixture
def found(monkeypatch):
    """What every search finds: a list the test can change."""
    links = [_link("https://github.com/a/one"), _link("https://zenodo.org/records/7", kind="data")]

    async def detect(paper, ctx, pdf, known):
        return [link for link in links if link["url"] not in known]

    monkeypatch.setattr(repo_detect, "detect", detect)
    monkeypatch.setattr("app.routes.repos.PACE_SECONDS", 0)
    monkeypatch.setattr(repo_find, "PACE_SECONDS", 0)
    return links


@pytest.fixture
def lib_fake(fake):
    stored: dict = {}

    def update(argv):
        stored[argv[-2]] = json.loads(argv[-1])
        return {}

    fake.on("settings", "get", result=lambda _: stored)
    fake.on("settings", "update", result=update)
    fake.on("paper", "get", result=lambda argv: {**PAPER, "source_id": argv[-1]})
    fake.on("pdf", "path", result={"path": None})
    fake.on("list", result=[PAPER, {**PAPER, "source_id": "doi:10.1/other"}])
    return stored


def _wait(c: TestClient, job: dict) -> dict:
    for _ in range(300):
        job = c.get(f"/api/jobs/{job['id']}").json()
        if job["state"] != "running":
            return job
        time.sleep(0.02)
    raise AssertionError("job did not finish")


# --- storage -------------------------------------------------------------------


def test_store_add_status_move_delete_prune(tmp_path):
    lib = Lib(tmp_path)
    run = asyncio.run
    assert run(bib_store.repos(lib, SID)) == []
    added = run(bib_store.add_repos(lib, SID, [_link("https://github.com/a/b")], "candidate"))
    assert added[0]["status"] == "candidate"
    # the same URL again changes nothing; a manual add confirms it
    assert run(bib_store.add_repos(lib, SID, [_link("https://github.com/a/b")], "candidate")) == []
    manual = _link("https://github.com/a/b", origin="manual", kind="data")
    confirmed = run(bib_store.add_repos(lib, SID, [manual], "confirmed"))
    assert confirmed[0]["status"] == "confirmed" and confirmed[0]["kind"] == "data"
    rid = confirmed[0]["id"]
    assert run(bib_store.set_repo(lib, SID, rid, "rejected"))["status"] == "rejected"
    assert run(bib_store.set_repo(lib, "doi:other", rid, "confirmed")) is None
    assert run(bib_store.count_repos(lib, "rejected")) == 1

    run(bib_store.add_repos(lib, "doi:loser", [_link("https://github.com/c/d")], "candidate"))
    run(bib_store.add_repos(lib, "doi:loser", [_link("https://github.com/a/b")], "confirmed"))
    run(bib_store.mark_repo_checked(lib, "doi:loser"))
    run(bib_store.move(lib, "doi:loser", SID))
    rows = run(bib_store.repos(lib, SID))
    # the winner keeps its own (rejected) a/b; the loser's c/d moves over
    assert {r["url"]: r["status"] for r in rows} == {
        "https://github.com/a/b": "rejected",
        "https://github.com/c/d": "candidate",
    }
    assert run(bib_store.repos(lib, "doi:loser")) == []
    assert "doi:loser" not in run(bib_store.repo_checked(lib))
    assert run(bib_store.candidate_ids(lib)) == [SID]

    run(bib_store.add_repos(lib, "doi:gone", [_link("https://github.com/e/f")], "candidate"))
    run(bib_store.prune(lib, {SID}))
    assert run(bib_store.repos(lib, "doi:gone")) == []
    run(bib_store.delete(lib, [SID]))
    assert run(bib_store.repos(lib, SID)) == []


def test_reset_rejected_only_touches_rejected(tmp_path):
    lib = Lib(tmp_path)
    run = asyncio.run
    rows = run(
        bib_store.add_repos(
            lib,
            SID,
            [_link("https://github.com/a/1"), _link("https://github.com/a/2")],
            "candidate",
        )
    )
    run(bib_store.set_repo(lib, SID, rows[0]["id"], "rejected"))
    assert run(bib_store.reset_rejected(lib)) == 1
    assert [r["url"] for r in run(bib_store.repos(lib, SID))] == ["https://github.com/a/2"]


# --- routes --------------------------------------------------------------------


def test_manual_link_and_paper_record(client, lib_fake):
    r = client.post(f"/api/papers/{SID}/repos", json={"url": "github.com/Lab/Tool.git"})
    assert r.status_code == 200, r.text
    link = r.json()["links"][0]
    assert link["url"] == "https://github.com/Lab/Tool"
    assert (link["status"], link["origin"], link["kind"]) == ("confirmed", "manual", "code")
    r = client.post(f"/api/papers/{SID}/repos", json={"url": "10.5281/zenodo.5", "kind": "data"})
    assert r.json()["links"][1]["url"] == "https://zenodo.org/records/5"
    assert client.post(f"/api/papers/{SID}/repos", json={"url": "not a link"}).status_code == 400
    paper = client.get(f"/api/papers/{SID}").json()
    assert [x["url"] for x in paper["repos"]] == [
        "https://github.com/Lab/Tool",
        "https://zenodo.org/records/5",
    ]


def test_detect_confirm_reject_restore_reset(client, lib_fake, found):
    r = client.post(f"/api/papers/{SID}/repos/detect")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["new"] == 2
    links = {x["url"]: x for x in body["links"]}
    assert all(x["status"] == "candidate" for x in links.values())
    # candidates are not part of the paper record
    assert client.get(f"/api/papers/{SID}").json()["repos"] == []

    one = links["https://github.com/a/one"]["id"]
    seven = links["https://zenodo.org/records/7"]["id"]
    assert client.patch(f"/api/papers/{SID}/repos/{one}", json={"status": "confirmed"}).is_success
    assert client.patch(f"/api/papers/{SID}/repos/{seven}", json={"status": "rejected"}).is_success
    assert client.get("/api/repo-links/rejected").json() == {"count": 1}

    # a new search never offers the rejected link again
    assert client.post(f"/api/papers/{SID}/repos/detect").json()["new"] == 0

    # restore one link: back to candidate
    r = client.patch(f"/api/papers/{SID}/repos/{seven}", json={"status": "candidate"})
    assert {x["id"]: x["status"] for x in r.json()["links"]}[seven] == "candidate"
    client.patch(f"/api/papers/{SID}/repos/{seven}", json={"status": "rejected"})

    # reset: the rejected link can be found again
    assert client.post("/api/repo-links/rejected/reset").json() == {"reset": 1}
    assert client.get("/api/repo-links/rejected").json() == {"count": 0}
    again = client.post(f"/api/papers/{SID}/repos/detect").json()
    assert again["new"] == 1
    assert client.get("/api/repo-links/candidates").json()["papers"][0]["source_id"] == SID

    assert (
        client.patch(f"/api/papers/{SID}/repos/9999", json={"status": "confirmed"}).status_code
        == 404
    )
    assert client.patch(f"/api/papers/{SID}/repos/{one}", json={}).status_code == 400
    assert client.delete(f"/api/papers/{SID}/repos/{one}").is_success
    assert client.delete(f"/api/papers/{SID}/repos/{one}").status_code == 404


def test_library_repo_filter(client, lib_fake, found):
    client.post(f"/api/papers/{SID}/repos", json={"url": "https://github.com/x/y"})
    client.post("/api/papers/doi:10.1/other/repos/detect")
    has = client.get("/api/papers", params={"repo": "has"}).json()
    none = client.get("/api/papers", params={"repo": "none"}).json()
    review = client.get("/api/papers", params={"repo": "candidate"}).json()
    assert [p["source_id"] for p in has] == [SID]
    assert [p["source_id"] for p in none] == ["doi:10.1/other"]
    assert [p["source_id"] for p in review] == ["doi:10.1/other"]


def test_batch_job(settings, fake, lib_fake, found):
    with TestClient(create_app(settings, fake)) as c:
        job = c.post("/api/repo-links/detect", json={"ids": [SID, "doi:10.1/other", SID]}).json()
        job = _wait(c, job)
    assert job["state"] == "done", job
    assert job["result"] == {"searched": 2, "found": 4, "missing": 0}
    assert job["total"] == 2


def test_maintenance_op(settings, fake, lib_fake, found):
    with TestClient(create_app(settings, fake)) as c:
        assert c.get("/api/maintenance/find-repos/options").json()["scope"] == "unchecked"
        job = _wait(c, c.post("/api/maintenance/find-repos/run").json())
        assert job["state"] == "done", job
        assert job["result"] == {"searched": 2, "found": 4, "left": 0}
        # every paper was searched: the default scope skips them next time
        job = _wait(c, c.post("/api/maintenance/find-repos/run").json())
        assert job["result"]["searched"] == 0
        r = c.put("/api/maintenance/find-repos/options", json={"scope": "stale"})
        assert r.json()["scope"] == "stale"
        assert json.loads(lib_fake["web_maint_repos"]) == {"scope": "stale"}
        assert c.put("/api/maintenance/find-repos/options", json={"scope": "x"}).status_code == 400
    report = json.loads((settings.data_dir / "maintenance" / repo_find.REPORT).read_text())
    assert report["to_review"] == 4


def test_stale_scope_due():
    from datetime import UTC, datetime, timedelta

    now = datetime.now(UTC)
    old = (now - timedelta(days=repo_find.STALE_DAYS + 1)).isoformat()
    new = now.isoformat()
    checked = {"a": old, "b": new, "c": "garbage"}
    assert repo_find.due("x", checked, "unchecked", now)
    assert not repo_find.due("a", checked, "unchecked", now)
    assert repo_find.due("a", checked, "stale", now)
    assert not repo_find.due("b", checked, "stale", now)
    assert repo_find.due("c", checked, "stale", now)


def test_settings_repo_sources_and_token(client, lib_fake, monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    r = client.patch("/api/settings", json={"web_repo_disabled": "zenodo,github,pdf"})
    assert r.status_code == 200, r.text
    assert r.json()["settings"]["web_repo_disabled"] == "pdf,zenodo,github"
    assert client.patch("/api/settings", json={"web_repo_disabled": "nope"}).status_code == 422
    r = client.patch("/api/settings", json={"GITHUB_TOKEN": "ghp_abcdefgh1234"})
    body = r.json()
    assert body["settings"]["GITHUB_TOKEN"] == ""
    assert body["github_token"] == {"set": True, "last4": "1234", "source": "settings"}


# --- repository links in Edit metadata -------------------------------------------


def _meta(**over):
    body = {"title": "A paper", "authors": ["A"], "published": "2020-01-01", "summary": ""}
    return {**body, **over}


def test_metadata_save_sets_confirmed_repos(client, lib_fake, found):
    fake = client.app.state.cli
    fake.on("paper", "repair", result={})
    # a found candidate and a rejected link exist before the edit
    client.post(f"/api/papers/{SID}/repos/detect")
    links = {x["url"]: x for x in client.get(f"/api/papers/{SID}/repos").json()["links"]}
    zen = links["https://zenodo.org/records/7"]["id"]
    client.patch(f"/api/papers/{SID}/repos/{zen}", json={"status": "rejected"})
    client.post(f"/api/papers/{SID}/repos", json={"url": "https://github.com/old/one"})

    r = client.put(
        f"/api/papers/{SID}/metadata",
        json=_meta(
            repos={
                "code": ["github.com/Lab/New.git", "  ", "https://github.com/a/one"],
                "data": ["10.5281/zenodo.7"],
            }
        ),
    )
    assert r.status_code == 200, r.text
    got = {
        x["url"]: (x["status"], x["kind"])
        for x in client.get(f"/api/papers/{SID}/repos").json()["links"]
    }
    assert got == {
        "https://github.com/Lab/New": ("confirmed", "code"),
        # the candidate typed in is confirmed; the rejected one typed in too
        "https://github.com/a/one": ("confirmed", "code"),
        "https://zenodo.org/records/7": ("confirmed", "data"),
    }  # old/one (confirmed, not listed) is gone

    # without `repos` nothing changes
    client.put(f"/api/papers/{SID}/metadata", json=_meta())
    assert len(client.get(f"/api/papers/{SID}/repos").json()["links"]) == 3
    # an invalid line refuses the save before anything is written
    repairs = len([c for c in fake.calls if c[:2] == ["paper", "repair"]])
    bad = client.put(f"/api/papers/{SID}/metadata", json=_meta(repos={"code": ["not a link"]}))
    assert bad.status_code == 400 and "not a repository link" in bad.json()["detail"]
    assert len([c for c in fake.calls if c[:2] == ["paper", "repair"]]) == repairs


def test_metadata_save_keeps_candidates(client, lib_fake, found):
    client.app.state.cli.on("paper", "repair", result={})
    client.post(f"/api/papers/{SID}/repos/detect")
    client.put(f"/api/papers/{SID}/metadata", json=_meta(repos={"code": [], "data": []}))
    statuses = [x["status"] for x in client.get(f"/api/papers/{SID}/repos").json()["links"]]
    assert statuses == ["candidate", "candidate"]
