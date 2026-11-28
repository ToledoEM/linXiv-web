"""linXiv user settings (`linxiv settings get/update`), limited to an allowlist.

`settings update` accepts any key, and the store also holds p2p relay
credentials, so only the keys below are read or written through the web UI.
"""

from __future__ import annotations

import json
import os
import re
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .. import logs
from ..activity import note_fields
from ..auth import current_user
from ..libraries import ROOT
from .common import library, run
from .feed import clear_feed_cache
from .mcp import settings_changed as mcp_settings_changed

router = APIRouter(prefix="/api", tags=["settings"])

# Contact addresses linXiv sends to arXiv / CrossRef / OpenAlex. An env var of
# the same name wins over the stored setting (linxiv core config::mailto_setting).
MAILTO_KEYS = ("ARXIV_MAILTO", "CROSSREF_MAILTO", "OPENALEX_MAILTO")
DEFAULTS: dict[str, object] = {
    "pdf_save_limit_mb": 1024,
    "tex_rendering_enabled": True,
    **{k: "" for k in MAILTO_KEYS},
    "home_feed_url": "",
    # Extra Home feeds (web-only key): JSON list of {id, name, url, enabled}.
    # Empty means the single `home_feed_url` above is the only feed.
    "web_feeds": "",
    "rss_cache_retention_days": 30,
    "search_history_enabled": True,
    "search_history_max": 200,
    "full_text_worker_enabled": False,
    # Last layout applied in Settings → PDF folders (web-only key; linXiv ignores it).
    "web_pdf_folder_layout": "none",
    # Source preselected in Retrieve metadata (web-only key): "auto" picks by paper id/DOI.
    "web_lookup_source": "auto",
    # Lookup sources switched off in Settings (web-only key): comma list, "" = all on.
    "web_lookup_disabled": "",
    # App log level (web-only key); LINXIV_WEB_LOG_LEVEL applies until it is saved.
    "web_log_level": "",
    # Automatic release check (web-only key): off, daily, weekly or monthly.
    "web_update_check": "off",
    # AI features (web-only keys): off until the user opts in.
    "ai_enabled": False,
    "genai_provider": "gemini",
    "genai_model": "",
    "genai_base_url": "",
    # AI tag suggestions (web-only keys, app/tag_pipeline.py): how strictly new
    # tags are matched to the vocabulary, the new-tag cap (-1 = the mode's own),
    # the frequency boost in similarity points, and whether PDF text is read.
    "web_tag_mode": "soft",
    "web_tag_max_new": -1,
    "web_tag_freq_weight": 10,
    "web_tag_use_pdf": False,
    # linXiv MCP over HTTP (web-only keys): off until the user opts in.
    "mcp_enabled": False,
    "mcp_profile": "read",
    # Repository search sources switched off (web-only key, app/repo_detect.py):
    # comma list, "" = all on.
    "web_repo_disabled": "",
    # GitHub stars section (web-only keys, app/gh_stars.py): off until switched
    # on; the GitHub user name whose public stars are imported when not signed in.
    "web_repos_enabled": False,
    "web_github_username": "",
    # GitHub OAuth app client id (server-wide; the secret is in SECRET_KEYS).
    "GITHUB_OAUTH_CLIENT_ID": "",
}
# Same values as SettingsPatch.web_lookup_source.
LOOKUP_SOURCES = ("auto", "crossref", "arxiv", "openalex", "pubmed", "biorxiv")
# Sources that can be switched off; "ai" is the AI cleanup candidate.
TOGGLE_SOURCES = (*LOOKUP_SOURCES[1:], "ai")
_SOURCE = "|".join(TOGGLE_SOURCES)
DISABLED_RE = rf"^$|^({_SOURCE})(,({_SOURCE}))*$"
REPO_SOURCES = ("pdf", "huggingface", "crossref", "datacite", "zenodo", "github")
_REPO = "|".join(REPO_SOURCES)
REPO_DISABLED_RE = rf"^$|^({_REPO})(,({_REPO}))*$"
FEED_KEYS = ("home_feed_url", "web_feeds", "rss_cache_retention_days")
# Feeds the Home page may fetch, and how long a name may be.
MAX_FEEDS = 10
MAX_FEED_NAME = 80
# NCBI E-utilities key for PubMed lookups (10 instead of 3 requests/s). A secret:
# stored like any setting but never sent back; the env var of the same name wins.
NCBI_KEY = "NCBI_API_KEY"
NCBI_KEY_RE = r"^$|^[A-Za-z0-9]{20,64}$"
# AI provider keys, write-only like NCBI_API_KEY; GENAI_API_KEY_TAG_GEN belongs
# to the generic OpenAI-compatible endpoint.
AI_KEYS = ("GEMINI_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GENAI_API_KEY_TAG_GEN")
AI_KEY_RE = r"^$|^[\x21-\x7e]{8,256}$"
# GitHub token (read:packages) for the release check while the GHCR package is private.
GHCR_KEY = "GHCR_TOKEN"
# GitHub token for repository search (higher rate limit), server-wide.
GITHUB_KEY = "GITHUB_TOKEN"
# The server's GitHub OAuth app ("Link GitHub account"): client id (public) and
# secret (write-only). Server-wide, admins only; env vars of the same name win.
OAUTH_ID_KEY = "GITHUB_OAUTH_CLIENT_ID"
OAUTH_SECRET_KEY = "GITHUB_OAUTH_CLIENT_SECRET"  # noqa: S105 - setting name
SECRET_KEYS = (NCBI_KEY, *AI_KEYS, GHCR_KEY, GITHUB_KEY, OAUTH_SECRET_KEY)
# Free-text values the CLI would otherwise JSON-parse ("123" -> int).
QUOTED_KEYS = (
    *SECRET_KEYS,
    "genai_provider",
    "genai_model",
    "genai_base_url",
    "mcp_profile",
    "web_lookup_source",
    "web_lookup_disabled",
    "web_log_level",
    "web_update_check",
    "web_feeds",
    "web_tag_mode",
    "web_repo_disabled",
    "web_github_username",
    OAUTH_ID_KEY,
)
# Server-wide keys: kept in the root library only, changed by admins only (in
# multi-user mode each library holds its own copy of everything else).
SERVER_KEYS = (
    "web_log_level",
    "web_update_check",
    GHCR_KEY,
    GITHUB_KEY,
    OAUTH_ID_KEY,
    OAUTH_SECRET_KEY,
    "mcp_enabled",
    "mcp_profile",
)
MODEL_RE = r"^[A-Za-z0-9._:/@+-]{0,128}$"
BASE_URL = r"^$|^[Hh][Tt][Tt][Pp][Ss]?://[^\s/?#]+[^\s?#]*$"
EMAIL = r"^$|^[^@\s]+@[^@\s]+\.[^@\s]+$"
FEED_URL = r"^$|^[Hh][Tt][Tt][Pp][Ss]?://[^\s/?#]+[^\s]*$"


class SettingsPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    pdf_save_limit_mb: int | None = Field(None, ge=1, le=10_000_000)
    tex_rendering_enabled: bool | None = None
    ARXIV_MAILTO: str | None = Field(None, max_length=254, pattern=EMAIL)
    CROSSREF_MAILTO: str | None = Field(None, max_length=254, pattern=EMAIL)
    OPENALEX_MAILTO: str | None = Field(None, max_length=254, pattern=EMAIL)
    home_feed_url: str | None = Field(None, max_length=512, pattern=FEED_URL)
    web_feeds: str | None = Field(None, max_length=8192)
    rss_cache_retention_days: int | None = Field(None, ge=1, le=3650)
    search_history_enabled: bool | None = None
    search_history_max: int | None = Field(None, ge=1, le=10_000)
    full_text_worker_enabled: bool | None = None
    NCBI_API_KEY: str | None = Field(None, max_length=64, pattern=NCBI_KEY_RE)
    ai_enabled: bool | None = None
    genai_provider: Literal["gemini", "openai", "anthropic", "generic"] | None = None
    genai_model: str | None = Field(None, pattern=MODEL_RE)
    genai_base_url: str | None = Field(None, max_length=512, pattern=BASE_URL)
    GEMINI_API_KEY: str | None = Field(None, pattern=AI_KEY_RE)
    OPENAI_API_KEY: str | None = Field(None, pattern=AI_KEY_RE)
    ANTHROPIC_API_KEY: str | None = Field(None, pattern=AI_KEY_RE)
    GENAI_API_KEY_TAG_GEN: str | None = Field(None, pattern=AI_KEY_RE)
    mcp_enabled: bool | None = None
    mcp_profile: Literal["read", "write", "full"] | None = None
    web_lookup_source: (
        Literal["auto", "crossref", "arxiv", "openalex", "pubmed", "biorxiv"] | None
    ) = None
    web_lookup_disabled: str | None = Field(None, max_length=128, pattern=DISABLED_RE)
    web_log_level: Literal["debug", "info", "warning", "error"] | None = None
    web_update_check: Literal["off", "daily", "weekly", "monthly"] | None = None
    GHCR_TOKEN: str | None = Field(None, pattern=AI_KEY_RE)
    web_tag_mode: Literal["free", "soft", "mild", "hard"] | None = None
    web_tag_max_new: int | None = Field(None, ge=-1, le=6)
    web_tag_freq_weight: int | None = Field(None, ge=0, le=30)
    web_tag_use_pdf: bool | None = None
    GITHUB_TOKEN: str | None = Field(None, pattern=AI_KEY_RE)
    web_repo_disabled: str | None = Field(None, max_length=128, pattern=REPO_DISABLED_RE)
    web_repos_enabled: bool | None = None
    GITHUB_OAUTH_CLIENT_ID: str | None = Field(None, max_length=64, pattern=r"^$|^[A-Za-z0-9._-]+$")
    GITHUB_OAUTH_CLIENT_SECRET: str | None = Field(None, pattern=AI_KEY_RE)
    web_github_username: str | None = Field(
        None, max_length=39, pattern=r"^$|^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$"
    )


async def _root_settings(request: Request) -> dict:
    out = await request.app.state.cli(["settings", "get"], request.app.state.settings.timeout_short)
    return out if isinstance(out, dict) else {}


async def _current(request: Request) -> dict:
    raw = await run(request, ["settings", "get"])
    raw = raw if isinstance(raw, dict) else {}
    admin = current_user(request)["role"] == "admin"
    if admin and library(request).key != ROOT:
        root = await _root_settings(request)
        raw = {**raw, **{k: root[k] for k in SERVER_KEYS if k in root}}
    values = {k: raw.get(k, d) for k, d in DEFAULTS.items()}
    for k in (
        *MAILTO_KEYS,
        "home_feed_url",
        "genai_model",
        "genai_base_url",
        "web_github_username",
        OAUTH_ID_KEY,
    ):
        values[k] = values[k] or ""
    # Not saved yet: show the level in use (LINXIV_WEB_LOG_LEVEL or "info").
    if values["web_log_level"] not in logs.LEVELS:
        values["web_log_level"] = logs.level_name()
    if values["web_update_check"] not in ("off", "daily", "weekly", "monthly"):
        values["web_update_check"] = "off"
    if values["web_tag_mode"] not in ("free", "soft", "mild", "hard"):
        values["web_tag_mode"] = "soft"
    if values["web_lookup_source"] not in LOOKUP_SOURCES:
        values["web_lookup_source"] = "auto"
    values["web_lookup_disabled"] = ",".join(
        s for s in TOGGLE_SOURCES if s in disabled_sources(raw)
    )
    env_overrides = [k for k in (*MAILTO_KEYS, *SECRET_KEYS) if os.environ.get(k)]
    out = {
        # write-only: stored keys never leave the server
        "settings": {**values, **{k: "" for k in SECRET_KEYS}},
        "env_overrides": env_overrides,
        "ncbi_api_key": _status(raw, NCBI_KEY),
        "ai_keys": {k: _status(raw, k) for k in AI_KEYS},
        "ghcr_token": _status(raw, GHCR_KEY),
        "github_token": _status(raw, GITHUB_KEY),
        "github_oauth_secret": _status(raw, OAUTH_SECRET_KEY),
    }
    if not admin:
        for k in SERVER_KEYS:
            out["settings"].pop(k, None)
        out["env_overrides"] = [k for k in env_overrides if k not in SERVER_KEYS]
        del out["ghcr_token"]
        del out["github_token"]
        del out["github_oauth_secret"]
    return out


def _status(stored: dict, name: str) -> dict:
    key, source = secret(stored, name)
    return {"set": bool(key), "last4": key[-4:] if key else None, "source": source}


def secret(stored: dict, name: str) -> tuple[str, str | None]:
    """(key, "env" | "settings" | None) — the env var wins over the stored setting."""
    if env := os.environ.get(name, "").strip():
        return env, "env"
    saved = stored.get(name) if isinstance(stored, dict) else None
    if isinstance(saved, str) and saved.strip():
        return saved.strip(), "settings"
    return "", None


def ncbi_api_key(stored: dict) -> tuple[str, str | None]:
    return secret(stored, NCBI_KEY)


def disabled_sources(stored: dict) -> set[str]:
    """Lookup sources switched off in Settings; unknown names are ignored."""
    raw = stored.get("web_lookup_disabled") if isinstance(stored, dict) else None
    if not isinstance(raw, str):
        return set()
    return {s for s in raw.split(",") if s in TOGGLE_SOURCES}


def parse_feeds(stored: dict) -> list[dict]:
    """Configured Home feeds, newest format first.

    Falls back to the single `home_feed_url` so existing installs keep their feed
    until they save the list. Anything malformed is dropped rather than raised:
    this reads back what was already stored.
    """
    feeds: list[dict] = []
    raw = stored.get("web_feeds") if isinstance(stored, dict) else None
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = []
        if isinstance(parsed, list):
            for item in parsed[:MAX_FEEDS]:
                if not isinstance(item, dict):
                    continue
                url = str(item.get("url") or "").strip()
                if not re.fullmatch(FEED_URL, url) or not url:
                    continue
                feeds.append(
                    {
                        "id": str(item.get("id") or url)[:64],
                        "name": str(item.get("name") or "").strip()[:MAX_FEED_NAME] or url,
                        "url": url,
                        "enabled": item.get("enabled") is not False,
                    }
                )
    if feeds:
        return feeds
    legacy = str(stored.get("home_feed_url") or "").strip() if isinstance(stored, dict) else ""
    if legacy:
        return [{"id": legacy, "name": "Home feed", "url": legacy, "enabled": True}]
    return []


def _check_feeds(patch: dict) -> None:
    """Validate the feed list the user is saving (these URLs get fetched)."""
    raw = patch["web_feeds"].strip()
    if not raw:
        patch["web_feeds"] = ""
        return
    try:
        parsed = json.loads(raw)
    except ValueError as e:
        raise HTTPException(status_code=400, detail="Feeds must be a JSON list") from e
    if not isinstance(parsed, list):
        raise HTTPException(status_code=400, detail="Feeds must be a JSON list")
    if len(parsed) > MAX_FEEDS:
        raise HTTPException(status_code=400, detail=f"At most {MAX_FEEDS} feeds")
    clean, seen = [], set()
    for item in parsed:
        if not isinstance(item, dict):
            raise HTTPException(status_code=400, detail="Each feed must be an object")
        url = str(item.get("url") or "").strip()
        if not url or not re.fullmatch(FEED_URL, url):
            raise HTTPException(
                status_code=400, detail=f"Feed URL must be http(s): {url or '(empty)'}"
            )
        if url in seen:
            raise HTTPException(status_code=400, detail=f"Feed listed twice: {url}")
        seen.add(url)
        name = str(item.get("name") or "").strip()
        if len(name) > MAX_FEED_NAME:
            raise HTTPException(status_code=400, detail="Feed name is too long")
        clean.append(
            {
                "id": url,
                "name": name or url,
                "url": url,
                "enabled": item.get("enabled") is not False,
            }
        )
    patch["web_feeds"] = json.dumps(clean)


async def _check_lookup(request: Request, patch: dict) -> None:
    """Keep at least one non-AI source on and the default source switched on.
    Rewrites the disabled list in a fixed order."""
    stored = await run(request, ["settings", "get"])
    stored = stored if isinstance(stored, dict) else {}
    if "web_lookup_disabled" in patch:
        names = [s for s in patch["web_lookup_disabled"].split(",") if s]
        if len(names) != len(set(names)):
            raise HTTPException(status_code=400, detail="Lookup source listed twice")
        off = set(names)
        patch["web_lookup_disabled"] = ",".join(s for s in TOGGLE_SOURCES if s in off)
    else:
        off = disabled_sources(stored)
    if all(s in off for s in LOOKUP_SOURCES[1:]):
        raise HTTPException(status_code=400, detail="Keep at least one lookup source on")
    default = patch.get("web_lookup_source", stored.get("web_lookup_source"))
    if default in off:
        raise HTTPException(
            status_code=400, detail=f"Default lookup source {default} is switched off"
        )


@router.get("/settings")
async def get_settings(request: Request):
    return await _current(request)


@router.patch("/settings")
async def update_settings(request: Request, body: SettingsPatch):
    patch = body.model_dump(exclude_none=True)
    note_fields(request, patch)  # key names only, never values (API keys)
    server_wide = [k for k in patch if k in SERVER_KEYS]
    if server_wide and current_user(request)["role"] != "admin":
        raise HTTPException(
            status_code=403, detail=f"server-wide settings are admin only: {', '.join(server_wide)}"
        )
    if "web_lookup_disabled" in patch or "web_lookup_source" in patch:
        await _check_lookup(request, patch)
    if "web_feeds" in patch:
        _check_feeds(patch)
    if "web_repo_disabled" in patch:
        off = set(patch["web_repo_disabled"].split(",")) - {""}
        patch["web_repo_disabled"] = ",".join(s for s in REPO_SOURCES if s in off)
    root_cli = request.app.state.cli
    timeout = request.app.state.settings.timeout_short
    for key, value in patch.items():
        # The CLI JSON-parses the value, so bools/ints go as JSON; an email is
        # never valid JSON and stays a string.
        arg = json.dumps(value) if isinstance(value, bool | int) else value
        if key in QUOTED_KEYS:
            arg = json.dumps(value)  # quoted, so an all-digit value stays a string
        args = ["settings", "update", "--", key, arg]
        if key in SERVER_KEYS:
            await root_cli(args, timeout)
        else:
            await run(request, args)
    if any(k in patch for k in FEED_KEYS):
        clear_feed_cache(request)
    if any(k.startswith("mcp_") for k in patch):
        await mcp_settings_changed(request.app, patch)
    if "web_log_level" in patch:
        logs.set_level(patch["web_log_level"])
    if "full_text_worker_enabled" in patch:
        # Start or stop the background indexer now, not at its next poll.
        library(request).worker.wake()
    if OAUTH_ID_KEY in patch or OAUTH_SECRET_KEY in patch:
        from .. import github_oauth

        await github_oauth.load_config(request.app)
    if "web_update_check" in patch or GHCR_KEY in patch:
        request.app.state.update_checker.wake()
    return await _current(request)


# ---------------------------------------------------------------------------
# Export / import (Settings → Server & data → Backup)

EXPORT_FORMAT = 1


@router.get("/settings/export")
async def export_settings(request: Request):
    """The settings a Save can change, as a JSON file, without API keys or
    tokens. Admins also get the server-wide keys."""
    current = (await _current(request))["settings"]
    key = library(request).key
    body = {
        "linxiv_web_settings": EXPORT_FORMAT,
        "exported_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "library": key,
        # Only keys a Save can change (not e.g. the applied PDF folder layout).
        "settings": {
            k: v
            for k, v in current.items()
            if k in SettingsPatch.model_fields and k not in SECRET_KEYS
        },
    }
    name = f"linxiv-web-settings-{key}-{datetime.now(UTC):%Y%m%d}.json"
    return JSONResponse(body, headers={"Content-Disposition": f'attachment; filename="{name}"'})


class SettingsImport(BaseModel):
    # The exported file as a whole; only `settings` is read.
    model_config = ConfigDict(extra="ignore")

    settings: dict[str, Any] = Field(max_length=200)


@router.post("/settings/import")
async def import_settings(request: Request, body: SettingsImport):
    """Apply an exported file through the same checks as a Save. API keys are
    never imported; unknown keys fail the whole import."""
    secrets = [k for k in body.settings if k in SECRET_KEYS]
    if secrets:
        raise HTTPException(
            status_code=400, detail=f"API keys are not imported: {', '.join(secrets)}"
        )
    try:
        patch = SettingsPatch.model_validate(body.settings)
    except ValidationError as e:
        first = e.errors()[0]
        where = ".".join(str(p) for p in first.get("loc", ())) or "settings"
        raise HTTPException(status_code=400, detail=f"{where}: {first.get('msg')}") from e
    return await update_settings(request, patch)
