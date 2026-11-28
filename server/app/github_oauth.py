"""GitHub sign-in per account: OAuth web flow, device flow, or a pasted token.

With the OAuth app's client id AND secret (`GITHUB_OAUTH_CLIENT_ID`,
`GITHUB_OAUTH_CLIENT_SECRET`), "Link GitHub account" is GitHub's web flow:
`authorize_url` sends the browser to GitHub's Authorize page with an unguessable
`state` and a PKCE challenge; GitHub sends it back to `/api/github/callback`,
where `finish` checks the state and trades the code (plus the secret and the
PKCE verifier) for the token. Expiring tokens (GitHub's default for new apps,
8 hours) are refreshed with their refresh token by `fresh_token`.

Without the secret, the device flow below; without any app, a pasted token.

Private star lists and stars of private repositories are only visible to the
signed-in GitHub user, so the GitHub stars section (app/gh_stars.py) asks each
account to connect. The device flow needs only the OAuth app's client id, no
secret and no callback URL, so it works behind any host name or reverse proxy:

1. `start` asks GitHub for a device code and shows the user a short code;
2. the user types it at github.com/login/device;
3. `poll` (called by the browser at GitHub's interval) gets the token.

The client id ships with linXiv-web (`BUNDLED_CLIENT_ID`); an admin can use
their own OAuth app with `GITHUB_OAUTH_CLIENT_ID`. The device code stays on the
server. The token is kept per account (its library key: `root`, `u<id>`) in
linxiv-web-state.db, encrypted with a key in `<data dir>/github-token.key`
(or `LINXIV_WEB_TOKEN_KEY`), and never sent back to the browser.

Without an OAuth app, an account can paste a personal access token instead
(`save_token`): checked against GitHub, then stored the same way.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import os
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlencode

import httpx
from cryptography.fernet import Fernet, InvalidToken

if TYPE_CHECKING:
    from fastapi import FastAPI

log = logging.getLogger(__name__)

# linXiv-web's own GitHub App (Device Flow on, Starring read-only). Its client
# id is public; with it every server links accounts by the device flow, no secret.
BUNDLED_CLIENT_ID = "Iv23liBDLAQNwV9XwDXq"
CLIENT_ENV = "GITHUB_OAUTH_CLIENT_ID"
SECRET_ENV = "GITHUB_OAUTH_CLIENT_SECRET"  # noqa: S105 - env var name
PUBLIC_URL_ENV = "LINXIV_WEB_PUBLIC_URL"
AUTHORIZE_URL = "https://github.com/login/oauth/authorize"
ENC_PREFIX = "fernet:"
# Where the created app is recorded (root library settings; not user settings).
APP_SLUG_KEY = "web_github_app_slug"
APP_URL_KEY = "web_github_app_url"
CALLBACK_PATH = "/api/github/callback"
STATE_SECONDS = 600  # GitHub's code also expires after 10 minutes
REFRESH_EARLY = 300  # refresh this many seconds before the access token runs out
KEY_ENV = "LINXIV_WEB_TOKEN_KEY"
KEY_FILE = "github-token.key"

DEVICE_CODE_URL = "https://github.com/login/device/code"
TOKEN_URL = "https://github.com/login/oauth/access_token"  # noqa: S105 - endpoint, not a secret
USER_URL = "https://api.github.com/user"
VERIFY_URL = "https://github.com/login/device"
# Read the user's profile and star lists; `repo` adds stars of private
# repositories (GitHub has no read-only variant of it).
BASE_SCOPES = ("read:user",)
PRIVATE_SCOPE = "repo"
SLOW_DOWN_STEP = 5


class GitHubAuthError(Exception):
    pass


@dataclass
class Pending:
    device_code: str
    interval: int
    expires_at: float
    next_poll: float


# account -> device code waiting for the user (memory only: a restart drops it).
_pending: dict[str, Pending] = {}


@dataclass
class WebState:
    account: str
    verifier: str
    redirect_uri: str
    expires_at: float


# state -> web flow waiting for GitHub's redirect (memory only).
_web: dict[str, WebState] = {}

# The OAuth app as saved in Settings → Server Admin (root library settings);
# read by load_config, env vars win.
_cfg: dict[str, str] = {"id": "", "secret": "", "slug": "", "url": ""}


async def load_config(app: FastAPI) -> None:
    """Re-read the OAuth app saved in Settings (root library)."""
    try:
        stored = await app.state.cli(["settings", "get"], app.state.settings.timeout_short)
    except Exception:  # noqa: BLE001 - unreadable settings: keep what we had
        return
    stored = stored if isinstance(stored, dict) else {}
    for key, name in (
        ("id", CLIENT_ENV),
        ("secret", SECRET_ENV),
        ("slug", APP_SLUG_KEY),
        ("url", APP_URL_KEY),
    ):
        value = stored.get(name)
        _cfg[key] = value.strip() if isinstance(value, str) else ""
    if _cfg["secret"].startswith(ENC_PREFIX):
        try:
            raw = _cfg["secret"][len(ENC_PREFIX) :].encode()
            _cfg["secret"] = _fernet(app.state.settings.data_dir).decrypt(raw).decode()
        except (InvalidToken, ValueError):
            log.warning("GitHub app secret cannot be decrypted; link GitHub again")
            _cfg["secret"] = ""


def public_base(request_base: str) -> str:
    return (os.environ.get(PUBLIC_URL_ENV, "").strip() or request_base).rstrip("/")


def app_info() -> dict:
    """The server's GitHub app as far as linXiv-web knows it."""
    cid, source = client_id()
    return {
        "configured": bool(cid and client_secret()),
        "source": source,
        "slug": _cfg["slug"] or None,
        "url": _cfg["url"] or None,
    }


def client_id() -> tuple[str, str | None]:
    """(client id, "admin" | "bundled" | None)."""
    if env := os.environ.get(CLIENT_ENV, "").strip():
        return env, "admin"
    if _cfg["id"]:
        return _cfg["id"], "admin"
    if BUNDLED_CLIENT_ID:
        return BUNDLED_CLIENT_ID, "bundled"
    return "", None


def client_secret() -> str:
    return os.environ.get(SECRET_ENV, "").strip() or _cfg["secret"]


def flow() -> str:
    """How "Link GitHub account" works here: redirect (web flow), device, or token."""
    cid, _ = client_id()
    if cid and client_secret():
        return "redirect"
    return "device" if cid else "token"


def callback_url(base: str) -> str:
    """Where GitHub sends the browser back: LINXIV_WEB_PUBLIC_URL, else this
    request's own address. Must be one of the OAuth app's callback URLs."""
    root = os.environ.get(PUBLIC_URL_ENV, "").strip() or base
    return root.rstrip("/") + CALLBACK_PATH


def authorize_url(account: str, private: bool, redirect_uri: str) -> str:
    """GitHub's Authorize page for this account, with a fresh state and PKCE."""
    cid, _ = client_id()
    if flow() != "redirect":
        raise GitHubAuthError("GitHub sign-in needs the OAuth app's client id and secret")
    now = time.monotonic()
    for key in [k for k, v in _web.items() if v.expires_at <= now]:
        _web.pop(key, None)
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode()).digest()
    challenge = base64.urlsafe_b64encode(digest).decode().rstrip("=")
    _web[state] = WebState(account, verifier, redirect_uri, now + STATE_SECONDS)
    scopes = " ".join((*BASE_SCOPES, PRIVATE_SCOPE) if private else BASE_SCOPES)
    query = {
        "client_id": cid,
        "redirect_uri": redirect_uri,
        "scope": scopes,
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "allow_signup": "false",
    }
    return f"{AUTHORIZE_URL}?{urlencode(query)}"


async def finish(app: FastAPI, state: str, code: str) -> str:
    """GitHub sent the browser back: the state (unguessable, made for one
    account during its signed-in request, used once) says whose link this is;
    trade the code for the token and keep it. Returns the GitHub login.

    The session cookie is SameSite=Strict, so it does not come back with
    GitHub's redirect: the state is what ties the callback to the account."""
    pending = _web.pop(state, None)
    if pending is None or pending.expires_at <= time.monotonic():
        raise GitHubAuthError("expired")
    account = pending.account
    cid, _ = client_id()
    data = await _token_request(
        {
            "client_id": cid,
            "client_secret": client_secret(),
            "code": code,
            "redirect_uri": pending.redirect_uri,
            "code_verifier": pending.verifier,
        }
    )
    await _store(app, account, data, "oauth")
    return _state(app).github_auth(account)["login"]


async def _token_request(form: dict) -> dict:
    try:
        async with _http() as client:
            r = await client.post(TOKEN_URL, data=form)
        data = r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise GitHubAuthError(f"GitHub did not answer ({type(e).__name__})") from e
    if not isinstance(data, dict) or data.get("error") or not data.get("access_token"):
        err = data.get("error") if isinstance(data, dict) else None
        raise GitHubAuthError(str(err or f"HTTP {r.status_code}"))
    return data


async def _store(app: FastAPI, account: str, data: dict, method: str) -> None:
    value = str(data["access_token"])
    login, scopes = await _whoami(value)
    f = _fernet(app.state.settings.data_dir)
    refresh = data.get("refresh_token")
    expires = data.get("expires_in")
    _state(app).set_github_auth(
        account,
        login,
        scopes,
        f.encrypt(value.encode()).decode(),
        method,
        f.encrypt(str(refresh).encode()).decode() if refresh else None,
        time.time() + int(expires) if expires else None,
    )


def _http() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=20,
        follow_redirects=False,
        headers={"User-Agent": "linxiv-web", "Accept": "application/json"},
    )


def _fernet(data_dir: Path) -> Fernet:
    if env := os.environ.get(KEY_ENV, "").strip():
        return Fernet(env.encode())
    path = data_dir / KEY_FILE
    if not path.exists():
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as out:
            out.write(Fernet.generate_key())
    return Fernet(path.read_bytes().strip())


def _state(app: FastAPI):
    return app.state.auth.state


async def start(app: FastAPI, account: str, private: bool) -> dict:
    """Ask GitHub for a device code. Returns what the user needs to see."""
    cid, _ = client_id()
    if not cid:
        raise GitHubAuthError("no GitHub OAuth app is configured on this server")
    scopes = " ".join((*BASE_SCOPES, PRIVATE_SCOPE) if private else BASE_SCOPES)
    try:
        async with _http() as client:
            r = await client.post(DEVICE_CODE_URL, data={"client_id": cid, "scope": scopes})
        data = r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise GitHubAuthError(f"GitHub did not answer ({type(e).__name__})") from e
    if r.status_code != 200 or not isinstance(data, dict) or "device_code" not in data:
        err = data.get("error") if isinstance(data, dict) else None
        raise GitHubAuthError(_message(str(err or f"HTTP {r.status_code}")))
    now = time.monotonic()
    interval = int(data.get("interval") or 5)
    _pending[account] = Pending(
        device_code=str(data["device_code"]),
        interval=interval,
        expires_at=now + int(data.get("expires_in") or 900),
        next_poll=now + interval,
    )
    return {
        "user_code": str(data.get("user_code") or ""),
        "verification_uri": str(data.get("verification_uri") or VERIFY_URL),
        "expires_in": int(data.get("expires_in") or 900),
        "interval": interval,
    }


def _message(error: str) -> str:
    return {
        "device_flow_disabled": "the GitHub OAuth app does not have device flow switched on",
        "incorrect_client_credentials": "GitHub does not know this OAuth app client id",
        "unauthorized_client": "GitHub does not know this OAuth app client id",
    }.get(error, f"GitHub refused the sign-in ({error})")


async def poll(app: FastAPI, account: str) -> dict:
    """One poll for the token. {"state": pending | connected | expired | denied}
    plus `interval` while pending and `login`, `scopes` once connected."""
    pending = _pending.get(account)
    now = time.monotonic()
    if pending is None:
        return {"state": "expired"}
    if now >= pending.expires_at:
        _pending.pop(account, None)
        return {"state": "expired"}
    if now < pending.next_poll:
        # Too early: GitHub would answer slow_down and lengthen the interval.
        return {"state": "pending", "interval": pending.interval}
    cid, _ = client_id()
    try:
        async with _http() as client:
            r = await client.post(
                TOKEN_URL,
                data={
                    "client_id": cid,
                    "device_code": pending.device_code,
                    "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                },
            )
        data = r.json()
    except (httpx.HTTPError, ValueError) as e:
        pending.next_poll = now + pending.interval
        log.info("GitHub token poll failed (%s)", type(e).__name__)
        return {"state": "pending", "interval": pending.interval}
    data = data if isinstance(data, dict) else {}
    error = data.get("error")
    if error == "authorization_pending":
        pending.next_poll = now + pending.interval
        return {"state": "pending", "interval": pending.interval}
    if error == "slow_down":
        pending.interval = int(data.get("interval") or pending.interval + SLOW_DOWN_STEP)
        pending.next_poll = now + pending.interval
        return {"state": "pending", "interval": pending.interval}
    _pending.pop(account, None)
    if error == "expired_token":
        return {"state": "expired"}
    if error == "access_denied":
        return {"state": "denied"}
    token = data.get("access_token")
    if error or not isinstance(token, str) or not token:
        raise GitHubAuthError(_message(str(error or "no token")))
    login, scopes = await _whoami(token)
    enc = _fernet(app.state.settings.data_dir).encrypt(token.encode()).decode()
    _state(app).set_github_auth(account, login, scopes, enc)
    return {"state": "connected", "login": login, "scopes": scopes}


async def _whoami(token: str) -> tuple[str, str]:
    try:
        async with _http() as client:
            r = await client.get(
                USER_URL,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/vnd.github+json",
                },
            )
        data = r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise GitHubAuthError(f"GitHub did not answer ({type(e).__name__})") from e
    if r.status_code != 200 or not isinstance(data, dict) or not data.get("login"):
        raise GitHubAuthError(f"GitHub refused the token (HTTP {r.status_code})")
    scopes = ",".join(
        s.strip() for s in r.headers.get("x-oauth-scopes", "").split(",") if s.strip()
    )
    return str(data["login"]), scopes


MAX_TOKEN = 255


async def save_token(app: FastAPI, account: str, value: str) -> dict:
    """Check a pasted personal access token with GitHub and keep it for the
    account (replacing an OAuth sign-in). Returns the status."""
    value = value.strip()
    if not value or len(value) > MAX_TOKEN or any(c.isspace() for c in value):
        raise GitHubAuthError("that does not look like a GitHub token")
    login, scopes = await _whoami(value)
    enc = _fernet(app.state.settings.data_dir).encrypt(value.encode()).decode()
    _pending.pop(account, None)
    _state(app).set_github_auth(account, login, scopes, enc, "token")
    return status(app, account)


def token(app: FastAPI, account: str) -> str:
    """The account's GitHub token, or "" when not connected (or the key changed)."""
    row = _state(app).github_auth(account)
    if not row:
        return ""
    try:
        value = _fernet(app.state.settings.data_dir).decrypt(row["token_enc"].encode()).decode()
    except (InvalidToken, ValueError):
        log.warning("GitHub token of %s cannot be decrypted; reconnect GitHub", account)
        return ""
    _state(app).touch_github_auth(account)
    return value


async def fresh_token(app: FastAPI, account: str) -> str:
    """The account's token, refreshed first when it has run out (expiring OAuth
    tokens). A refused refresh unlinks the account: it must link again."""
    row = _state(app).github_auth(account)
    if row and row.get("expires_at"):
        await load_config(app)
    if not row:
        return ""
    expires = row.get("expires_at")
    if expires and row.get("refresh_enc") and time.time() > float(expires) - REFRESH_EARLY:
        f = _fernet(app.state.settings.data_dir)
        try:
            refresh = f.decrypt(row["refresh_enc"].encode()).decode()
        except (InvalidToken, ValueError):
            return ""
        cid, _ = client_id()
        try:
            form = {"client_id": cid, "grant_type": "refresh_token", "refresh_token": refresh}
            # Device-flow tokens renew with the client id alone; an app secret,
            # when the server has one, goes along.
            if secret := client_secret():
                form["client_secret"] = secret
            data = await _token_request(form)
        except GitHubAuthError as e:
            if str(e) in ("bad_refresh_token", "unauthorized_client"):
                log.info("GitHub refresh refused for %s; link GitHub again", account)
                disconnect(app, account)
                return ""
            raise
        await _store(app, account, data, row.get("method") or "oauth")
    return token(app, account)


def status(app: FastAPI, account: str) -> dict:
    row = _state(app).github_auth(account)
    cid, source = client_id()
    return {
        "connected": bool(row),
        "login": row["login"] if row else None,
        "scopes": row["scopes"].split(",") if row and row["scopes"] else [],
        "connected_at": row["created_at"] if row else None,
        "method": row.get("method") if row else None,
        "client_configured": bool(cid),
        "client_source": source,
        "pending": account in _pending,
        "flow": flow(),
        "app": app_info(),
    }


def disconnect(app: FastAPI, account: str) -> bool:
    """Forget the token here. Revoking the grant at GitHub needs the OAuth app's
    secret, which a device-flow app does not ship: the user does it at
    github.com/settings/applications."""
    _pending.pop(account, None)
    return _state(app).delete_github_auth(account)
