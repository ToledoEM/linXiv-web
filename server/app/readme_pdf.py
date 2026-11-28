"""A starred repository's README as a searchable PDF (WeasyPrint).

GitHub renders the README to HTML (already sanitised); this wraps it with a
header (name, link, description, star date, lists) and prints it. Images and
stylesheets the README points at are fetched by `SafeFetcher`:

- http(s) only (plus inline `data:` images); no `file:`, no other schemes;
- every hop must resolve to a public address, and the request connects to the
  address that was checked (no second DNS lookup to rebind), as for PDF links
  (routes/add.py);
- each file and the whole README have a size cap, and the number of fetches
  is capped; a failed image becomes WeasyPrint's empty box, never an error;
- the account's GitHub token goes only to GitHub's own hosts (private
  repositories' images), never to a third-party image host.

No JavaScript runs. The plain text of the README is returned too, for search.
"""

from __future__ import annotations

import html
import ipaddress
import logging
import re
import socket
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

log = logging.getLogger(__name__)

MAX_FILE = 5 * 1024 * 1024
MAX_TOTAL = 40 * 1024 * 1024
MAX_FETCHES = 150
MAX_REDIRECTS = 4
TIMEOUT = 15
GITHUB_HOSTS = frozenset(
    {
        "github.com",
        "api.github.com",
        "raw.githubusercontent.com",
        "user-images.githubusercontent.com",
        "private-user-images.githubusercontent.com",
        "media.githubusercontent.com",
    }
)

# Printed like the README on GitHub, not like a document: one page at GitHub's
# content width, as tall as the README (measured in a first layout pass), no
# page breaks. A PDF page is at most 14,400 pt (19,200 px) tall, so a longer
# README is split into as few pages of that height as needed.
WIDTH_PX = 1012
MEASURE_PX = 2000
MAX_PAGE_PX = 19000
PAD_PX = 32
# Bumped when the look changes, so the next import prints every README again.
RENDER_VERSION = "web1"

CSS = """
body { margin: 0; padding: 32px; background: #ffffff; color: #1f2328;
  font-family: "DejaVu Sans", sans-serif; font-size: 15px; line-height: 1.5; overflow-wrap: break-word; }
header.lxw { border: 1px solid #d0d7de; border-radius: 6px; padding: 12px 16px; margin-bottom: 24px; background: #f6f8fa; }
header.lxw h1 { font-size: 20px; margin: 0 0 4px; border: 0; padding: 0; }
header.lxw p { margin: 2px 0; color: #59636e; font-size: 13px; }
h1, h2, h3, h4, h5, h6 { margin: 24px 0 16px; font-weight: 600; line-height: 1.25; }
h1 { font-size: 2em; padding-bottom: 0.3em; border-bottom: 1px solid #d1d9e0; }
h2 { font-size: 1.5em; padding-bottom: 0.3em; border-bottom: 1px solid #d1d9e0; }
h3 { font-size: 1.25em; } h4 { font-size: 1em; } h5 { font-size: 0.875em; } h6 { font-size: 0.85em; color: #59636e; }
p, blockquote, ul, ol, dl, table, pre, details { margin: 0 0 16px; }
ul, ol { padding-left: 2em; } li + li { margin-top: 0.25em; }
a { color: #0969da; text-decoration: none; }
hr { height: 0.25em; padding: 0; margin: 24px 0; background: #d1d9e0; border: 0; }
code, pre, kbd { font-family: "DejaVu Sans Mono", monospace; font-size: 85%; }
code { padding: 0.2em 0.4em; background: #eff1f3; border-radius: 6px; }
pre { padding: 16px; background: #f6f8fa; border-radius: 6px; line-height: 1.45; white-space: pre-wrap; overflow-wrap: anywhere; }
pre code { padding: 0; background: transparent; font-size: 100%; }
img { max-width: 100%; height: auto; }
p > a > img, p > img { vertical-align: middle; }
table { border-collapse: collapse; display: block; max-width: 100%; }
th, td { border: 1px solid #d1d9e0; padding: 6px 13px; }
th { font-weight: 600; } tr:nth-child(2n) { background: #f6f8fa; }
blockquote { padding: 0 1em; color: #59636e; border-left: 0.25em solid #d1d9e0; margin-left: 0; }
"""


def _page_css(height_px: int) -> str:
    return f"@page {{ size: {WIDTH_PX}px {height_px}px; margin: 0; }}"


class ReadmePdfError(Exception):
    pass


def _public_ip(host: str) -> str:
    infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    addrs = [i[4][0].split("%")[0] for i in infos]
    if not addrs or not all(ipaddress.ip_address(a).is_global for a in addrs):
        raise ValueError(f"{host} is not a public host")
    return addrs[0]


def _pinned(url: str, ip: str) -> str:
    parts = urlsplit(url)
    host = f"[{ip}]" if ":" in ip else ip
    if parts.port is not None:
        host = f"{host}:{parts.port}"
    return urlunsplit((parts.scheme, host, parts.path, parts.query, ""))


def _fetcher_base():
    from weasyprint.urls import URLFetcher

    return URLFetcher


def make_fetcher(token: str = ""):
    """A WeasyPrint URL fetcher with the rules in the module docstring."""
    from weasyprint.urls import URLFetcherResponse

    class SafeFetcher(_fetcher_base()):
        def __init__(self) -> None:
            super().__init__(timeout=TIMEOUT, allow_redirects=False)
            self.total = 0
            self.count = 0
            # Two layout passes: each file is fetched once.
            self.cache: dict[str, tuple[str, bytes, str]] = {}

        def fetch(self, url, headers=None):
            if url.startswith("data:"):
                return super().fetch(url, headers)
            if url in self.cache:
                final, body, kind = self.cache[url]
                return URLFetcherResponse(final, body, {"Content-Type": kind})
            asked = url
            self.count += 1
            if self.count > MAX_FETCHES:
                raise ValueError("too many files")
            with httpx.Client(timeout=TIMEOUT, follow_redirects=False) as client:
                for _ in range(MAX_REDIRECTS + 1):
                    parts = urlsplit(url)
                    if parts.scheme not in ("http", "https") or not parts.hostname:
                        raise ValueError("only http(s) links are fetched")
                    ip = _public_ip(parts.hostname)
                    head = {"User-Agent": "linxiv-web", "Host": parts.netloc.rpartition("@")[2]}
                    if token and parts.hostname in GITHUB_HOSTS:
                        head["Authorization"] = f"Bearer {token}"
                    with client.stream(
                        "GET",
                        _pinned(url, ip),
                        headers=head,
                        extensions={"sni_hostname": parts.hostname},
                    ) as resp:
                        if resp.is_redirect:
                            url = urljoin(url, resp.headers.get("location", ""))
                            continue
                        if resp.status_code != 200:
                            raise ValueError(f"HTTP {resp.status_code}")
                        body = b""
                        for chunk in resp.iter_bytes():
                            body += chunk
                            if len(body) > MAX_FILE or self.total + len(body) > MAX_TOTAL:
                                raise ValueError("file too large")
                        self.total += len(body)
                        kind = resp.headers.get("content-type", "application/octet-stream")
                        self.cache[asked] = (url, body, kind)
                        return URLFetcherResponse(url, body, {"Content-Type": kind})
            raise ValueError("too many redirects")

    return SafeFetcher()


class _Text(HTMLParser):
    SKIP = ("script", "style")

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag in ("p", "br", "li", "h1", "h2", "h3", "h4", "tr", "pre", "div"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def html_text(body: str) -> str:
    parser = _Text()
    parser.feed(body)
    text = "".join(parser.parts)
    return re.sub(r"\n\s*\n+", "\n\n", re.sub(r"[ \t]+", " ", text)).strip()


def page(repo: dict, readme_html: str) -> str:
    """The full HTML document: header block plus the rendered README."""
    e = html.escape
    lists = ", ".join(e(x["name"]) for x in repo.get("lists") or [])
    rows = [
        f'<p><a href="{e(repo["url"])}">{e(repo["url"])}</a></p>',
    ]
    if repo.get("description"):
        rows.append(f"<p>{e(repo['description'])}</p>")
    meta = [
        x
        for x in (
            repo.get("language") and e(repo["language"]),
            repo.get("starred_at") and f"starred {e(str(repo['starred_at'])[:10])}",
            lists and f"lists: {lists}",
        )
        if x
    ]
    if meta:
        rows.append(f"<p>{' · '.join(meta)}</p>")
    header = f'<header class="lxw"><h1>{e(repo["full_name"])}</h1>{"".join(rows)}</header>'
    return (
        "<!doctype html><html><head><meta charset='utf-8'>"
        f"<style>{CSS}</style></head><body>{header}{readme_html}</body></html>"
    )


def _content_bottom(page) -> float:
    """Bottom edge of the laid-out document on a page (px): the root (html)
    box's own height, not the page box around it."""
    try:
        roots = page._page_box.children
        return max((r.position_y + r.margin_height() for r in roots), default=0.0)
    except (AttributeError, TypeError):
        return 0.0


def render(repo: dict, readme_html: str, base_url: str, token: str = "") -> tuple[bytes, str]:
    """(PDF bytes, plain README text). Blocking; run in a worker thread."""
    try:
        from weasyprint import HTML
    except OSError as e:  # Pango missing: not the image this was built for
        raise ReadmePdfError("WeasyPrint cannot load its libraries") from e
    from weasyprint import CSS as Stylesheet

    doc = page(repo, readme_html)
    fetcher = make_fetcher(token)
    try:
        html_doc = HTML(string=doc, base_url=base_url, url_fetcher=fetcher)
        # Pass 1: lay out on fixed-height pages to measure the README's height.
        laid = html_doc.render(stylesheets=[Stylesheet(string=_page_css(MEASURE_PX))])
        last = _content_bottom(laid.pages[-1]) if laid.pages else 0.0
        total = (len(laid.pages) - 1) * MEASURE_PX + (last or MEASURE_PX) + PAD_PX
        height = max(400, min(MAX_PAGE_PX, int(total) + 1))
        # Pass 2: one page that tall (or a few of the largest allowed).
        pdf = html_doc.write_pdf(stylesheets=[Stylesheet(string=_page_css(height))])
    except Exception as e:  # WeasyPrint raises many types on odd HTML/CSS
        raise ReadmePdfError(f"could not render the README ({type(e).__name__})") from e
    if not pdf:
        raise ReadmePdfError("WeasyPrint produced no PDF")
    return pdf, html_text(readme_html)
