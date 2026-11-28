from __future__ import annotations

import json

from .conftest import fixture


def test_get_settings_hides_unlisted_keys(client, fake, monkeypatch):
    monkeypatch.delenv("OPENALEX_MAILTO", raising=False)
    monkeypatch.setenv("CROSSREF_MAILTO", "env@example.org")
    fake.on("settings", "get", result=fixture("settings-get.json"))
    r = client.get("/api/settings")
    assert r.status_code == 200
    body = r.json()
    assert body["settings"] == {
        "pdf_save_limit_mb": 1024,
        "tex_rendering_enabled": True,
        "ARXIV_MAILTO": "",
        "CROSSREF_MAILTO": "",
        "OPENALEX_MAILTO": "",
        "home_feed_url": "",
        "web_feeds": "",
        "rss_cache_retention_days": 30,
        "search_history_enabled": True,
        "search_history_max": 200,
        "full_text_worker_enabled": False,
        "web_pdf_folder_layout": "none",
        "web_lookup_source": "auto",
        "web_lookup_disabled": "",
        "web_log_level": "info",
        "web_update_check": "off",
        "ai_enabled": False,
        "genai_provider": "gemini",
        "genai_model": "",
        "genai_base_url": "",
        "web_tag_mode": "soft",
        "web_tag_max_new": -1,
        "web_tag_freq_weight": 10,
        "web_tag_use_pdf": False,
        "mcp_enabled": False,
        "mcp_profile": "read",
        "web_repo_disabled": "",
        "web_repos_enabled": False,
        "web_github_username": "",
        "GITHUB_OAUTH_CLIENT_ID": "",
        "NCBI_API_KEY": "",
        "GEMINI_API_KEY": "",
        "OPENAI_API_KEY": "",
        "ANTHROPIC_API_KEY": "",
        "GENAI_API_KEY_TAG_GEN": "",
        "GHCR_TOKEN": "",
        "GITHUB_TOKEN": "",
        "GITHUB_OAUTH_CLIENT_SECRET": "",
    }
    assert "p2p_relay_auth_token" not in r.text
    assert body["env_overrides"] == ["CROSSREF_MAILTO"]


def test_patch_settings_sends_json_values(client, fake):
    stored = fixture("settings-get.json")

    def update(argv):
        key, value = argv[-2], argv[-1]
        stored[key] = value
        return {key: value}

    fake.on("settings", "get", result=lambda _: stored)
    fake.on("settings", "update", result=update)
    r = client.patch(
        "/api/settings",
        json={
            "pdf_save_limit_mb": 2048,
            "tex_rendering_enabled": False,
            "OPENALEX_MAILTO": "me@example.org",
        },
    )
    assert r.status_code == 200, r.text
    updates = [c for c in fake.calls if c[:2] == ["settings", "update"]]
    assert updates == [
        ["settings", "update", "--", "pdf_save_limit_mb", "2048"],
        ["settings", "update", "--", "tex_rendering_enabled", "false"],
        ["settings", "update", "--", "OPENALEX_MAILTO", "me@example.org"],
    ]
    assert r.json()["settings"]["OPENALEX_MAILTO"] == "me@example.org"


def test_patch_can_clear_mailto(client, fake):
    fake.on("settings", "get", result={})
    fake.on("settings", "update", result={})
    r = client.patch("/api/settings", json={"ARXIV_MAILTO": ""})
    assert r.status_code == 200
    assert ["settings", "update", "--", "ARXIV_MAILTO", ""] in fake.calls


def test_patch_rejects_unlisted_and_invalid(client, fake):
    fake.on("settings", "update", result={})
    for body in (
        {"p2p_relay_auth_token": "x"},
        {"OPENALEX_MAILTO": "not-an-email"},
        {"pdf_save_limit_mb": 0},
        {"tex_rendering_enabled": "yes"},
        {"home_feed_url": "file:///etc/passwd"},
        {"home_feed_url": "https://"},
        {"home_feed_url": "https://a b"},
        {"rss_cache_retention_days": 0},
        {"rss_cache_retention_days": "7"},
        {"search_history_max": 0},
        {"search_history_max": 10_001},
        {"search_history_enabled": "no"},
    ):
        assert client.patch("/api/settings", json=body).status_code == 422, body
    assert not [c for c in fake.calls if c[:2] == ["settings", "update"]]


def test_patch_feed_settings(client, fake):
    stored: dict = {}
    fake.on("settings", "get", result=lambda _: stored)
    fake.on("settings", "update", result=lambda argv: stored.update({argv[-2]: argv[-1]}))
    r = client.patch(
        "/api/settings",
        json={"home_feed_url": "https://rss.arxiv.org/rss/cs.LG", "rss_cache_retention_days": 7},
    )
    assert r.status_code == 200, r.text
    updates = [c[-2:] for c in fake.calls if c[:2] == ["settings", "update"]]
    assert updates == [
        ["home_feed_url", "https://rss.arxiv.org/rss/cs.LG"],
        ["rss_cache_retention_days", "7"],
    ]
    assert client.patch("/api/settings", json={"home_feed_url": ""}).status_code == 200


def test_patch_web_feeds(client, fake):
    stored: dict = {}
    fake.on("settings", "get", result=lambda _: stored)
    fake.on("settings", "update", result=lambda argv: stored.update({argv[-2]: argv[-1]}))
    ok = json.dumps([{"name": "ML", "url": "https://rss.arxiv.org/rss/cs.LG", "enabled": True}])
    r = client.patch("/api/settings", json={"web_feeds": ok})
    assert r.status_code == 200, r.text
    # Stored quoted (the CLI JSON-parses values), name and id filled in.
    saved = json.loads(json.loads(stored["web_feeds"]))
    assert saved == [
        {
            "id": "https://rss.arxiv.org/rss/cs.LG",
            "name": "ML",
            "url": "https://rss.arxiv.org/rss/cs.LG",
            "enabled": True,
        }
    ]
    assert client.patch("/api/settings", json={"web_feeds": ""}).status_code == 200


def test_patch_web_feeds_rejects_bad_lists(client, fake):
    fake.on("settings", "get", result={})
    fake.on("settings", "update", result={})
    dupe = "https://rss.arxiv.org/rss/cs.LG"
    for raw in (
        "not json",
        json.dumps({"url": dupe}),
        json.dumps([{"url": "file:///etc/passwd"}]),
        json.dumps([{"url": ""}]),
        json.dumps([{"url": dupe}, {"url": dupe}]),
        json.dumps([{"url": dupe, "name": "x" * 81}]),
        json.dumps([{"url": f"https://a.example/{i}"} for i in range(11)]),
    ):
        r = client.patch("/api/settings", json={"web_feeds": raw})
        assert r.status_code == 400, raw
    assert not [c for c in fake.calls if c[:2] == ["settings", "update"]]


def test_patch_search_history_settings(client, fake):
    stored: dict = {}
    fake.on("settings", "get", result=lambda _: stored)
    fake.on("settings", "update", result=lambda argv: stored.update({argv[-2]: argv[-1]}))
    body = {"search_history_enabled": False, "search_history_max": 50}
    assert client.patch("/api/settings", json=body).status_code == 200
    updates = [c[-2:] for c in fake.calls if c[:2] == ["settings", "update"]]
    assert updates == [["search_history_enabled", "false"], ["search_history_max", "50"]]


def test_patch_lookup_source_and_log_level(client, fake):
    import logging

    stored: dict = {}
    fake.on("settings", "get", result=lambda _: stored)
    fake.on(
        "settings", "update", result=lambda argv: stored.update({argv[-2]: json.loads(argv[-1])})
    )
    r = client.patch(
        "/api/settings", json={"web_lookup_source": "pubmed", "web_log_level": "debug"}
    )
    assert r.status_code == 200, r.text
    updates = [c[-2:] for c in fake.calls if c[:2] == ["settings", "update"]]
    assert updates == [["web_lookup_source", '"pubmed"'], ["web_log_level", '"debug"']]
    assert r.json()["settings"]["web_lookup_source"] == "pubmed"
    assert r.json()["settings"]["web_log_level"] == "debug"
    assert logging.getLogger().level == logging.DEBUG
    for body in (
        {"web_lookup_source": "ai"},
        {"web_lookup_source": "scholar"},
        {"web_log_level": "trace"},
    ):
        assert client.patch("/api/settings", json=body).status_code == 422, body


def test_unknown_stored_lookup_source_reads_auto(client, fake):
    fake.on(
        "settings",
        "get",
        result={
            "web_lookup_source": "nope",
            "web_log_level": 3,
            "web_lookup_disabled": "scholar,pubmed,crossref",
        },
    )
    body = client.get("/api/settings").json()["settings"]
    assert body["web_lookup_source"] == "auto"
    assert body["web_log_level"] == "info"
    assert body["web_lookup_disabled"] == "crossref,pubmed"


def _settings_store(fake, stored: dict):
    fake.on("settings", "get", result=lambda _: stored)
    fake.on(
        "settings", "update", result=lambda argv: stored.update({argv[-2]: json.loads(argv[-1])})
    )


def test_patch_lookup_disabled(client, fake):
    stored: dict = {}
    _settings_store(fake, stored)
    r = client.patch("/api/settings", json={"web_lookup_disabled": "pubmed,ai,arxiv"})
    assert r.status_code == 200, r.text
    # Stored quoted, in a fixed order.
    assert ["settings", "update", "--", "web_lookup_disabled", '"arxiv,pubmed,ai"'] in fake.calls
    assert r.json()["settings"]["web_lookup_disabled"] == "arxiv,pubmed,ai"
    assert client.patch("/api/settings", json={"web_lookup_disabled": ""}).status_code == 200
    assert stored["web_lookup_disabled"] == ""


def test_patch_lookup_disabled_rejects_bad_lists(client, fake):
    stored: dict = {"web_lookup_source": "pubmed"}
    _settings_store(fake, stored)
    for value in ("scholar", "pubmed,", " arxiv", "PUBMED"):
        r = client.patch("/api/settings", json={"web_lookup_disabled": value})
        assert r.status_code == 422, value
    every = "crossref,arxiv,openalex,pubmed,biorxiv"
    for body, detail in (
        ({"web_lookup_disabled": "arxiv,arxiv"}, "twice"),
        ({"web_lookup_disabled": every}, "at least one"),
        ({"web_lookup_disabled": "pubmed"}, "Default lookup source pubmed"),
        (
            {"web_lookup_disabled": "crossref", "web_lookup_source": "crossref"},
            "Default lookup source crossref",
        ),
    ):
        r = client.patch("/api/settings", json=body)
        assert r.status_code == 400, body
        assert detail in r.json()["detail"]
    assert not any(c[:2] == ["settings", "update"] for c in fake.calls)
    # Changing the default to a disabled source is refused too.
    stored["web_lookup_disabled"] = "openalex"
    r = client.patch("/api/settings", json={"web_lookup_source": "openalex"})
    assert r.status_code == 400
    # Switching off the default together with picking a new one is fine.
    r = client.patch(
        "/api/settings", json={"web_lookup_disabled": "pubmed", "web_lookup_source": "auto"}
    )
    assert r.status_code == 200, r.text


def test_ncbi_api_key_is_write_only(client, fake, monkeypatch):
    monkeypatch.delenv("NCBI_API_KEY", raising=False)
    stored: dict = {}
    fake.on("settings", "get", result=lambda _: stored)
    fake.on(
        "settings", "update", result=lambda argv: stored.update({argv[-2]: json.loads(argv[-1])})
    )
    key = "abcdef0123456789abcdef0123456789ab12"
    r = client.patch("/api/settings", json={"NCBI_API_KEY": key})
    assert r.status_code == 200, r.text
    assert ["settings", "update", "--", "NCBI_API_KEY", f'"{key}"'] in fake.calls
    body = client.get("/api/settings").json()
    assert key not in str(body)
    assert body["settings"]["NCBI_API_KEY"] == ""
    assert body["ncbi_api_key"] == {"set": True, "last4": "ab12", "source": "settings"}

    monkeypatch.setenv("NCBI_API_KEY", "ENVKEY0123456789ENVzz99")
    body = client.get("/api/settings").json()
    assert body["ncbi_api_key"]["source"] == "env" and "NCBI_API_KEY" in body["env_overrides"]
    monkeypatch.delenv("NCBI_API_KEY")

    assert (
        client.patch("/api/settings", json={"NCBI_API_KEY": ""}).json()["ncbi_api_key"]["set"]
        is False
    )
    for bad in ("short", "has space in it 12345678", "x" * 65, "abc$def0123456789abcdef"):
        assert client.patch("/api/settings", json={"NCBI_API_KEY": bad}).status_code == 422, bad


def _parsing_store(fake, stored):
    """Like the CLI: values arrive as JSON when they parse, else as plain text."""

    def update(argv):
        try:
            stored[argv[-2]] = json.loads(argv[-1])
        except ValueError:
            stored[argv[-2]] = argv[-1]
        return {}

    fake.on("settings", "get", result=lambda _: stored)
    fake.on("settings", "update", result=update)


def test_settings_export_leaves_out_secrets(client, fake):
    _parsing_store(
        fake,
        {"GEMINI_API_KEY": "secret-key-123", "web_lookup_source": "pubmed", "ai_enabled": True},
    )
    r = client.get("/api/settings/export")
    assert r.status_code == 200
    assert "attachment" in r.headers["content-disposition"]
    assert "secret-key-123" not in r.text
    body = r.json()
    assert body["linxiv_web_settings"] == 1 and body["library"] == "root"
    assert not any(k.endswith(("_API_KEY", "_TOKEN", "TAG_GEN")) for k in body["settings"])
    assert body["settings"]["web_lookup_source"] == "pubmed"
    assert body["settings"]["ai_enabled"] is True


def test_settings_import_roundtrip_and_checks(client, fake):
    _parsing_store(fake, {"web_lookup_source": "pubmed", "search_history_max": 50})
    exported = client.get("/api/settings/export").json()
    stored: dict = {}
    _parsing_store(fake, stored)
    r = client.post("/api/settings/import", json=exported)
    assert r.status_code == 200, r.text
    assert r.json()["settings"]["web_lookup_source"] == "pubmed"
    assert stored["search_history_max"] == 50

    bad = {"settings": {"OPENAI_API_KEY": "sk-whatever-1234"}}
    r = client.post("/api/settings/import", json=bad)
    assert r.status_code == 400 and "API keys" in r.json()["detail"]
    r = client.post("/api/settings/import", json={"settings": {"no_such_key": 1}})
    assert r.status_code == 400 and "no_such_key" in r.json()["detail"]
    r = client.post("/api/settings/import", json={"settings": {"search_history_max": 0}})
    assert r.status_code == 400 and "search_history_max" in r.json()["detail"]
