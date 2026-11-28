"""GitHub sign-in with the device flow (app/github_oauth.py, routes/stars.py)."""

from __future__ import annotations

import json
import stat

import httpx
import pytest

from app import github_oauth


@pytest.fixture
def github(monkeypatch):
    """Fake github.com: queue of token replies, recorded requests."""
    state: dict = {"token_replies": [], "calls": [], "device": None, "user_status": 200}

    def handler(request: httpx.Request):
        state["calls"].append(request)
        url = str(request.url)
        if url == github_oauth.DEVICE_CODE_URL:
            return httpx.Response(
                200,
                json=state["device"]
                or {
                    "device_code": "dev-123",
                    "user_code": "ABCD-1234",
                    "verification_uri": "https://github.com/login/device",
                    "expires_in": 900,
                    "interval": 5,
                },
            )
        if url == github_oauth.TOKEN_URL:
            return httpx.Response(200, json=state["token_replies"].pop(0))
        if url == github_oauth.USER_URL:
            return httpx.Response(
                state["user_status"],
                json={"login": "octo"},
                headers={"X-OAuth-Scopes": "read:user, repo"},
            )
        return httpx.Response(404)

    monkeypatch.setattr(
        github_oauth,
        "_http",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    monkeypatch.setenv(github_oauth.CLIENT_ENV, "Iv1.test")
    monkeypatch.delenv(github_oauth.KEY_ENV, raising=False)
    clock = {"t": 1000.0}
    monkeypatch.setattr(github_oauth.time, "monotonic", lambda: clock["t"])
    state["clock"] = clock
    github_oauth._pending.clear()
    return state


def _form(request: httpx.Request) -> dict:
    from urllib.parse import parse_qs

    return {k: v[0] for k, v in parse_qs(request.content.decode()).items()}


def test_full_device_flow(client, github, settings):
    assert client.get("/api/github/status").json()["connected"] is False
    r = client.post("/api/github/connect", json={"private": True})
    assert r.status_code == 200, r.text
    assert r.json()["user_code"] == "ABCD-1234"
    assert "device_code" not in r.text  # stays on the server
    sent = _form(github["calls"][0])
    assert sent == {"client_id": "Iv1.test", "scope": "read:user repo"}

    # too early: no call to GitHub
    assert client.post("/api/github/connect/poll").json()["state"] == "pending"
    assert len(github["calls"]) == 1

    github["clock"]["t"] += 5
    github["token_replies"].append({"error": "authorization_pending"})
    assert client.post("/api/github/connect/poll").json()["state"] == "pending"

    github["clock"]["t"] += 5
    github["token_replies"].append({"error": "slow_down", "interval": 10})
    assert client.post("/api/github/connect/poll").json()["interval"] == 10

    github["clock"]["t"] += 10
    github["token_replies"].append({"access_token": "gho_secret_token", "token_type": "bearer"})
    r = client.post("/api/github/connect/poll")
    body = r.json()
    assert body["state"] == "connected" and body["login"] == "octo"
    assert body["status"]["scopes"] == ["read:user", "repo"]
    assert "gho_secret_token" not in r.text
    assert "gho_secret_token" not in client.get("/api/github/status").text

    # stored encrypted, key file owner-only
    app = client.app
    row = app.state.auth.state.github_auth("root")
    assert row and "gho_secret_token" not in row["token_enc"]
    key = settings.data_dir / github_oauth.KEY_FILE
    assert stat.S_IMODE(key.stat().st_mode) == 0o600
    assert github_oauth.token(app, "root") == "gho_secret_token"

    r = client.delete("/api/github/connect")
    assert r.json()["connected"] is False
    assert github_oauth.token(app, "root") == ""


@pytest.mark.parametrize(
    ("reply", "state"),
    [({"error": "expired_token"}, "expired"), ({"error": "access_denied"}, "denied")],
)
def test_poll_end_states(client, github, reply, state):
    client.post("/api/github/connect")
    github["clock"]["t"] += 5
    github["token_replies"].append(reply)
    assert client.post("/api/github/connect/poll").json()["state"] == state
    # the device code is gone
    assert client.post("/api/github/connect/poll").json()["state"] == "expired"


def test_device_code_runs_out(client, github):
    client.post("/api/github/connect")
    github["clock"]["t"] += 901
    assert client.post("/api/github/connect/poll").json()["state"] == "expired"


def test_errors_are_explained(client, github, monkeypatch):
    github["device"] = {"error": "device_flow_disabled"}
    r = client.post("/api/github/connect")
    assert r.status_code == 400 and "device flow" in r.json()["detail"]
    monkeypatch.delenv(github_oauth.CLIENT_ENV)
    monkeypatch.setattr(github_oauth, "BUNDLED_CLIENT_ID", "")
    r = client.post("/api/github/connect")
    assert r.status_code == 400 and "no GitHub OAuth app" in r.json()["detail"]
    assert client.get("/api/github/status").json()["client_configured"] is False


def test_token_refused_by_github(client, github):
    client.post("/api/github/connect")
    github["clock"]["t"] += 5
    github["token_replies"].append({"access_token": "gho_x"})
    github["user_status"] = 401
    r = client.post("/api/github/connect/poll")
    assert r.status_code == 400
    assert client.get("/api/github/status").json()["connected"] is False


def test_changed_key_means_reconnect(client, github, settings, monkeypatch):
    client.post("/api/github/connect")
    github["clock"]["t"] += 5
    github["token_replies"].append({"access_token": "gho_x"})
    client.post("/api/github/connect/poll")
    from cryptography.fernet import Fernet

    monkeypatch.setenv(github_oauth.KEY_ENV, Fernet.generate_key().decode())
    assert github_oauth.token(client.app, "root") == ""


def test_client_id_sources(monkeypatch):
    monkeypatch.delenv(github_oauth.CLIENT_ENV, raising=False)
    monkeypatch.setattr(github_oauth, "BUNDLED_CLIENT_ID", "Ov23bundled")
    assert github_oauth.client_id() == ("Ov23bundled", "bundled")
    monkeypatch.setenv(github_oauth.CLIENT_ENV, "Iv1.own")
    assert github_oauth.client_id() == ("Iv1.own", "admin")


def test_deleting_a_user_drops_their_sign_in(tmp_path):
    from app.state_db import StateDB

    db = StateDB(tmp_path)
    uid = db.create_user("ana", "hash", "user")
    lib = db.get_user(uid)["library"]
    db.set_github_auth(lib, "ana-gh", "read:user", "enc")
    db.delete_user(uid)
    assert db.github_auth(lib) is None
    assert json.dumps(db.github_auth("root")) == "null"


def test_personal_token(client, github):
    r = client.post("/api/github/token", json={"token": "ghp_personal_123"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["connected"] is True and body["login"] == "octo" and body["method"] == "token"
    assert "ghp_personal_123" not in r.text
    assert github_oauth.token(client.app, "root") == "ghp_personal_123"
    assert github["calls"][-1].headers["authorization"] == "Bearer ghp_personal_123"
    # refused by GitHub: nothing stored, old one kept
    github["user_status"] = 401
    r = client.post("/api/github/token", json={"token": "ghp_bad_token"})
    assert r.status_code == 400 and "refused" in r.json()["detail"]
    assert github_oauth.token(client.app, "root") == "ghp_personal_123"
    assert client.post("/api/github/token", json={"token": "has space"}).status_code == 400


def test_method_column_added_to_old_state_db(tmp_path):
    import sqlite3

    from app.state_db import StateDB

    db = sqlite3.connect(tmp_path / "linxiv-web-state.db")
    db.execute(
        "CREATE TABLE github_auth (account TEXT PRIMARY KEY, login TEXT NOT NULL, "
        "scopes TEXT NOT NULL, token_enc TEXT NOT NULL, created_at TEXT NOT NULL, last_used_at TEXT)"
    )
    db.execute("INSERT INTO github_auth VALUES ('root', 'octo', '', 'enc', 'now', NULL)")
    db.commit()
    db.close()
    assert StateDB(tmp_path).github_auth("root")["method"] == "oauth"


# --- web flow (GitHub's Authorize page) ---------------------------------------------


@pytest.fixture
def web_flow(github, monkeypatch):
    monkeypatch.setenv(github_oauth.SECRET_ENV, "sekret")
    monkeypatch.delenv(github_oauth.PUBLIC_URL_ENV, raising=False)
    github_oauth._web.clear()
    return github


def _authorize(client, private=False):
    from urllib.parse import parse_qs, urlsplit

    r = client.get(
        f"/api/github/authorize?private={'true' if private else 'false'}", follow_redirects=False
    )
    assert r.status_code == 303, r.text
    loc = urlsplit(r.headers["location"])
    return loc, {k: v[0] for k, v in parse_qs(loc.query).items()}


def test_web_flow_links_the_account(client, web_flow):
    assert client.get("/api/github/status").json()["flow"] == "redirect"
    loc, q = _authorize(client, private=True)
    assert f"{loc.scheme}://{loc.netloc}{loc.path}" == github_oauth.AUTHORIZE_URL
    assert q["client_id"] == "Iv1.test" and q["scope"] == "read:user repo"
    assert q["redirect_uri"] == "http://testserver/api/github/callback"
    assert q["code_challenge_method"] == "S256" and len(q["state"]) > 30
    web_flow["token_replies"].append(
        {
            "access_token": "gho_web",
            "refresh_token": "ghr_r1",
            "expires_in": 28800,
            "token_type": "bearer",
        }
    )
    r = client.get(f"/api/github/callback?code=c0de&state={q['state']}", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/settings?github=linked#integrations"
    sent = _form(next(c for c in web_flow["calls"] if str(c.url) == github_oauth.TOKEN_URL))
    assert sent["client_secret"] == "sekret" and sent["code"] == "c0de"
    assert sent["redirect_uri"] == q["redirect_uri"]
    import base64
    import hashlib

    digest = hashlib.sha256(sent["code_verifier"].encode()).digest()
    assert base64.urlsafe_b64encode(digest).decode().rstrip("=") == q["code_challenge"]
    row = client.app.state.auth.state.github_auth("root")
    assert row["method"] == "oauth" and row["refresh_enc"] and row["expires_at"]
    assert "gho_web" not in row["token_enc"]
    assert github_oauth.token(client.app, "root") == "gho_web"
    # the state works once
    again = client.get(f"/api/github/callback?code=c0de&state={q['state']}", follow_redirects=False)
    assert again.headers["location"] == "/settings?github=expired#integrations"


def test_web_flow_cancel_and_bad_state(client, web_flow):
    r = client.get("/api/github/callback?error=access_denied&state=x", follow_redirects=False)
    assert r.headers["location"] == "/settings?github=denied#integrations"
    r = client.get("/api/github/callback?code=c&state=unknown", follow_redirects=False)
    assert r.headers["location"] == "/settings?github=expired#integrations"


def test_callback_needs_no_session(auth_client, web_flow):
    # GitHub's redirect comes back without the SameSite=Strict session cookie
    r = auth_client.get("/api/github/callback?code=c&state=unknown", follow_redirects=False)
    assert r.status_code == 303


def test_public_url_sets_the_callback(client, web_flow, monkeypatch):
    monkeypatch.setenv(github_oauth.PUBLIC_URL_ENV, "https://linxiv.example.org/")
    _, q = _authorize(client)
    assert q["redirect_uri"] == "https://linxiv.example.org/api/github/callback"


def test_no_secret_no_web_flow(client, github):
    assert client.get("/api/github/status").json()["flow"] == "device"
    assert client.get("/api/github/authorize", follow_redirects=False).status_code == 400


def test_expired_token_is_refreshed(client, web_flow):
    import asyncio

    _, q = _authorize(client)
    web_flow["token_replies"].append(
        {"access_token": "gho_old", "refresh_token": "ghr_1", "expires_in": 1}
    )
    client.get(f"/api/github/callback?code=c&state={q['state']}", follow_redirects=False)
    web_flow["token_replies"].append(
        {"access_token": "gho_new", "refresh_token": "ghr_2", "expires_in": 28800}
    )
    assert asyncio.run(github_oauth.fresh_token(client.app, "root")) == "gho_new"
    sent = _form([c for c in web_flow["calls"] if str(c.url) == github_oauth.TOKEN_URL][-1])
    assert sent["grant_type"] == "refresh_token" and sent["refresh_token"] == "ghr_1"
    # not expired: no refresh call
    calls = len(web_flow["calls"])
    assert asyncio.run(github_oauth.fresh_token(client.app, "root")) == "gho_new"
    assert len(web_flow["calls"]) == calls


def test_refused_refresh_unlinks(client, web_flow):
    import asyncio

    _, q = _authorize(client)
    web_flow["token_replies"].append(
        {"access_token": "gho_old", "refresh_token": "ghr_1", "expires_in": 1}
    )
    client.get(f"/api/github/callback?code=c&state={q['state']}", follow_redirects=False)
    web_flow["token_replies"].append({"error": "bad_refresh_token"})
    assert asyncio.run(github_oauth.fresh_token(client.app, "root")) == ""
    assert client.get("/api/github/status").json()["connected"] is False


def test_oauth_app_saved_in_settings(client, fake, monkeypatch):
    monkeypatch.delenv(github_oauth.CLIENT_ENV, raising=False)
    monkeypatch.delenv(github_oauth.SECRET_ENV, raising=False)
    monkeypatch.setattr(github_oauth, "BUNDLED_CLIENT_ID", "")
    github_oauth._cfg.update({"id": "", "secret": ""})
    stored: dict = {}

    def update(argv):
        stored[argv[-2]] = json.loads(argv[-1])
        return {}

    fake.on("settings", "get", result=lambda _: stored)
    fake.on("settings", "update", result=update)
    assert client.get("/api/github/status").json()["flow"] == "token"
    r = client.patch(
        "/api/settings",
        json={
            "GITHUB_OAUTH_CLIENT_ID": "Ov23liAbc",
            "GITHUB_OAUTH_CLIENT_SECRET": "s3cretvalue1234",
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["settings"]["GITHUB_OAUTH_CLIENT_ID"] == "Ov23liAbc"
    assert body["settings"]["GITHUB_OAUTH_CLIENT_SECRET"] == ""  # write-only
    assert body["github_oauth_secret"]["set"] is True
    st = client.get("/api/github/status").json()
    assert st["flow"] == "redirect" and st["client_source"] == "admin"
    r = client.get("/api/github/authorize", follow_redirects=False)
    assert r.status_code == 303 and "client_id=Ov23liAbc" in r.headers["location"]


def test_bundled_app_is_the_default(monkeypatch):
    monkeypatch.delenv(github_oauth.CLIENT_ENV, raising=False)
    monkeypatch.delenv(github_oauth.SECRET_ENV, raising=False)
    github_oauth._cfg.update({"id": "", "secret": "", "slug": "", "url": ""})
    assert github_oauth.client_id() == ("Iv23liBDLAQNwV9XwDXq", "bundled")
    assert github_oauth.flow() == "device"


def test_link_gives_the_device_code_then_poll_links(client, github):
    body = client.get("/api/github/link?private=false").json()
    assert body["device"]["user_code"] == "ABCD-1234"
    assert body["device"]["verification_uri"] == "https://github.com/login/device"
    assert "device_code" not in json.dumps(body)  # stays on the server
    github["clock"]["t"] += 5
    github["token_replies"].append(
        {"access_token": "ghu_dev", "refresh_token": "ghr_dev", "expires_in": 28800}
    )
    r = client.post("/api/github/connect/poll").json()
    assert r["state"] == "connected" and r["login"] == "octo"
    assert github_oauth.token(client.app, "root") == "ghu_dev"


def test_device_token_refresh_needs_no_secret(client, github, monkeypatch):
    import asyncio

    monkeypatch.delenv(github_oauth.SECRET_ENV, raising=False)
    github_oauth._cfg.update({"id": "", "secret": ""})
    enc = github_oauth._fernet(client.app.state.settings.data_dir)
    client.app.state.auth.state.set_github_auth(
        "root",
        "octo",
        "",
        enc.encrypt(b"ghu_old").decode(),
        "oauth",
        enc.encrypt(b"ghr_1").decode(),
        1.0,  # long expired
    )
    github["token_replies"].append(
        {"access_token": "ghu_new", "refresh_token": "ghr_2", "expires_in": 28800}
    )
    assert asyncio.run(github_oauth.fresh_token(client.app, "root")) == "ghu_new"
    sent = _form([c for c in github["calls"] if str(c.url) == github_oauth.TOKEN_URL][-1])
    assert sent == {
        "client_id": "Iv1.test",
        "grant_type": "refresh_token",
        "refresh_token": "ghr_1",
    }
