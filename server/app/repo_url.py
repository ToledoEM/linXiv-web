"""Code and data repository links of a paper: one canonical URL per repository.

`normalize` turns what a PDF, an API or a person gives (a GitHub link with
`.git` or `/tree/main`, a Zenodo DOI, `www.` hosts, trailing punctuation) into
the same URL, and tells the host and whether it holds code or data. The same
repository found twice (`github.com/a/b.git` and `https://github.com/a/b/`)
is then one link.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit

MAX_URL = 500
KINDS = ("code", "data")

# Code hosts: owner/name are the first two path parts (GitLab allows subgroups).
CODE_HOSTS = {
    "github.com": "github",
    "gitlab.com": "gitlab",
    "bitbucket.org": "bitbucket",
    "codeberg.org": "codeberg",
    "sourceforge.net": "sourceforge",
}
DATA_HOSTS = {
    "zenodo.org": "zenodo",
    "figshare.com": "figshare",
    "datadryad.org": "dryad",
    "osf.io": "osf",
    "huggingface.co": "huggingface",
}
# DOI prefixes of data repositories (a DOI elsewhere is a paper, not a repository).
DATA_DOIS = (
    (re.compile(r"^10\.5281/zenodo\.(\d+)$", re.I), "zenodo"),
    (re.compile(r"^10\.6084/m9\.figshare\.[\w.]+$", re.I), "figshare"),
    (re.compile(r"^10\.5061/dryad\.[\w.]+$", re.I), "dryad"),
    (re.compile(r"^10\.17605/osf\.io/\w+$", re.I), "osf"),
    (re.compile(r"^10\.7910/dvn/\w+$", re.I), "dataverse"),
)
# First path parts that are GitHub pages, not an owner.
_GITHUB_RESERVED = {
    "about",
    "apps",
    "collections",
    "contact",
    "customer-stories",
    "enterprise",
    "events",
    "explore",
    "features",
    "issues",
    "login",
    "marketplace",
    "new",
    "notifications",
    "orgs",
    "pricing",
    "pulls",
    "search",
    "settings",
    "site",
    "sponsors",
    "topics",
    "trending",
    "users",
}
_NAME = re.compile(r"^[A-Za-z0-9][\w.-]*$")
_TRAIL = ".,;:)]}>\"'*"


@dataclass(frozen=True)
class RepoUrl:
    url: str
    host: str  # github, zenodo, ... or "other"
    kind: str  # code | data


def _doi_link(doi: str) -> RepoUrl | None:
    doi = unquote(doi).strip().rstrip(_TRAIL)
    for pattern, host in DATA_DOIS:
        if m := pattern.match(doi):
            if host == "zenodo":
                return RepoUrl(f"https://zenodo.org/records/{m.group(1)}", "zenodo", "data")
            return RepoUrl(f"https://doi.org/{doi.lower()}", host, "data")
    return None


def _code(host: str, parts: list[str]) -> str | None:
    if host == "gitlab.com":
        parts = parts[: parts.index("-")] if "-" in parts else parts
    else:
        parts = parts[:2]
    if len(parts) < 2:
        return None
    parts[-1] = parts[-1].removesuffix(".git")
    if not all(_NAME.match(p) for p in parts):
        return None
    if host == "github.com" and parts[0].lower() in _GITHUB_RESERVED:
        return None
    return f"https://{host}/{'/'.join(parts)}"


def _data(host: str, parts: list[str]) -> RepoUrl | None:
    name = DATA_HOSTS[host]
    if host == "zenodo.org":
        if len(parts) >= 2 and parts[0] in ("record", "records") and parts[1].isdigit():
            return RepoUrl(f"https://zenodo.org/records/{parts[1]}", name, "data")
        if parts[:1] == ["doi"]:
            return _doi_link("/".join(parts[1:]))
        return None
    if host == "huggingface.co":
        if len(parts) >= 3 and parts[0] in ("datasets", "spaces"):
            kind = "data" if parts[0] == "datasets" else "code"
            if all(_NAME.match(p) for p in parts[1:3]):
                return RepoUrl(f"https://huggingface.co/{'/'.join(parts[:3])}", name, kind)
        return None
    if host == "osf.io":
        if parts and re.fullmatch(r"[a-z0-9]{5}", parts[0]):
            return RepoUrl(f"https://osf.io/{parts[0]}", name, "data")
        return None
    if host == "figshare.com" and len(parts) >= 2 and parts[0] in ("articles", "s"):
        return RepoUrl(f"https://figshare.com/{'/'.join(parts)}", name, "data")
    if host == "datadryad.org" and len(parts) >= 3 and parts[:2] == ["stash", "dataset"]:
        return RepoUrl(f"https://datadryad.org/{'/'.join(parts[:3])}", name, "data")
    return None


def normalize(raw: str | None, allow_other: bool = False) -> RepoUrl | None:
    """Canonical repository link, or None when `raw` is not one.

    Recognised: code hosts (owner/name), data repositories (records, DOIs).
    `allow_other` keeps any other http(s) link as host "other", kind "code"
    (a person adding a link by hand)."""
    text = (raw or "").strip().rstrip(_TRAIL)
    if not text or len(text) > MAX_URL or any(c.isspace() for c in text):
        return None
    low = text.lower()
    if low.startswith("doi:"):
        return _doi_link(text[4:])
    if re.match(r"^10\.\d{4,9}/", text):
        return _doi_link(text)
    if not low.startswith(("http://", "https://")):
        if re.match(r"^[a-z][a-z0-9+.-]*:(?!\d)", low):
            return None  # another scheme (javascript:, ftp:, mailto:...)
        text = "https://" + text
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        return None
    host = parts.hostname.lower().removeprefix("www.")
    path = [p for p in parts.path.split("/") if p]
    if host in ("doi.org", "dx.doi.org"):
        return _doi_link("/".join(path))
    if host in CODE_HOSTS:
        url = _code(host, path)
        return RepoUrl(url, CODE_HOSTS[host], "code") if url else None
    if host in DATA_HOSTS:
        return _data(host, path)
    if not allow_other or parts.username or parts.password:
        return None
    port = f":{port}" if port else ""
    rest = parts.path.rstrip("/")
    query = f"?{parts.query}" if parts.query else ""
    return RepoUrl(f"{parts.scheme.lower()}://{host}{port}{rest}{query}", "other", "code")


def github_name(url: str) -> str | None:
    """owner/name of a canonical GitHub link."""
    m = re.match(r"^https://github\.com/([^/]+/[^/]+)$", url)
    return m.group(1) if m else None
