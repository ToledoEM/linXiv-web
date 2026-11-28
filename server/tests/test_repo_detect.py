from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from app import repo_detect
from app.repo_detect import Context, arxiv_id, detect, pdf_links, readme_cites
from app.routes.user_settings import REPO_SOURCES

PAPER = {
    "source_id": "arxiv:2307.09288",
    "title": "Llama 2: Open Foundation and Fine-Tuned Chat Models",
    "doi": "10.1234/llama.2",
}


def _resp(body, status=200):
    if isinstance(body, str):
        return httpx.Response(status, text=body)
    return httpx.Response(status, content=json.dumps(body).encode())


@pytest.fixture
def web(monkeypatch):
    """{url prefix: body}; calls are recorded."""
    routes: dict[str, object] = {}
    calls: list[tuple[str, dict | None, dict | None]] = []

    async def fetch(url, params=None, headers=None):
        calls.append((url, params, headers))
        for prefix in sorted(routes, key=len, reverse=True):
            if url.startswith(prefix):
                body = routes[prefix]
                return body if isinstance(body, httpx.Response) else _resp(body)
        return _resp({}, 404)

    monkeypatch.setattr(repo_detect, "fetch", fetch)
    return routes, calls


def test_sources_match_settings():
    assert repo_detect.SOURCES == REPO_SOURCES


def test_pdf_links_joins_wraps_and_labels_sections():
    text = (
        "Intro cites https://github.com/other/tool for plotting.\n"
        "Code availability\nOur code is at https://github.com/lab/\nmethod and the data at\n"
        "10.5281/zenodo.123456. Mirror: github.com/lab/method.git"
    )
    links = pdf_links(text)
    assert [link["url"] for link in links] == [
        "https://github.com/other/tool",
        "https://github.com/lab/method",
        "https://zenodo.org/records/123456",
    ]
    assert not links[0]["evidence"].startswith("[")
    assert links[1]["evidence"].startswith("[Code availability]")
    assert links[2]["kind"] == "data"
    assert all(link["origin"] == "pdf" for link in links)


def test_arxiv_id():
    assert arxiv_id({"source_id": "arxiv:2106.09685v2"}) == "2106.09685"
    assert arxiv_id({"source_id": "doi:x", "doi": "10.48550/arXiv.2106.09685"}) == "2106.09685"
    assert arxiv_id({"source_id": "arxiv:hep-th/9901001"}) == "hep-th/9901001"
    assert arxiv_id({"source_id": "local:x"}) is None


def test_readme_cites():
    assert readme_cites("see doi 10.1234/LLAMA.2", PAPER) == "README cites DOI 10.1234/llama.2"
    assert readme_cites("arXiv:2307.09288", PAPER) == "README cites arXiv 2307.09288"
    assert readme_cites("# llama 2: open foundation and fine-tuned chat models", PAPER)
    assert readme_cites("an unrelated tool", PAPER) is None
    # a reading list citing the paper far down its README is not the paper's code
    assert readme_cites("# Reading list\n" + "- other paper\n" * 400 + "2307.09288", PAPER) is None


def test_detect_all_sources(web):
    routes, calls = web
    routes[f"{repo_detect.HUGGINGFACE}/api/papers/2307.09288"] = {
        "githubRepo": "https://github.com/facebookresearch/llama",
        "linkedDatasets": [{"id": "org/set"}],  # datasets citing the paper: ignored
    }
    routes[f"{repo_detect.CROSSREF}/works/10.1234/llama.2"] = {
        "message": {
            "relation": {
                "is-supplemented-by": [{"id": "10.5281/zenodo.99", "id-type": "doi"}],
                "cites": [{"id": "10.5281/zenodo.1"}],
            }
        }
    }
    routes[f"{repo_detect.ZENODO}/api/records"] = {
        "hits": {
            "hits": [
                {
                    "id": 55,
                    "metadata": {
                        "title": "Weights",
                        "resource_type": {"type": "dataset"},
                        "related_identifiers": [
                            {"identifier": "10.1234/LLAMA.2", "relation": "isSupplementTo"}
                        ],
                    },
                },
                {
                    "id": 56,
                    "metadata": {
                        "title": "Only cites it",
                        "related_identifiers": [
                            {"identifier": "10.1234/llama.2", "relation": "references"}
                        ],
                    },
                },
            ]
        }
    }
    routes[f"{repo_detect.GITHUB_API}/search/repositories"] = {
        "items": [{"full_name": "fan/llama-notes"}, {"full_name": "someone/unrelated"}]
    }
    routes[f"{repo_detect.GITHUB_API}/repos/fan/llama-notes/readme"] = "Notes on 10.1234/llama.2"
    routes[f"{repo_detect.GITHUB_API}/repos/someone/unrelated/readme"] = "nothing here"
    routes[f"{repo_detect.GITHUB_API}/repos/facebookresearch/llama/contents/CITATION.cff"] = (
        "doi: 10.5281/zenodo.4242\n"
    )
    known = {"https://zenodo.org/records/1"}  # already stored: not offered again
    routes[f"{repo_detect.CROSSREF}/works/10.1234/llama.2"]["message"]["relation"]["cites"] = [
        {"id": "10.5281/zenodo.1"}
    ]
    # Hugging Face names the code: GitHub search is skipped
    got = asyncio.run(detect(PAPER, Context(token="tok"), None, known))
    by_url = {link["url"]: link["origin"] for link in got}
    assert by_url == {
        "https://github.com/facebookresearch/llama": "huggingface",
        "https://zenodo.org/records/99": "crossref",
        "https://zenodo.org/records/55": "zenodo",
        "https://zenodo.org/records/4242": "citation_cff",
    }
    assert not [c for c in calls if c[0].endswith("/search/repositories")]
    # without it, GitHub search runs and keeps only the README that names the paper
    del routes[f"{repo_detect.HUGGINGFACE}/api/papers/2307.09288"]
    calls.clear()
    got = asyncio.run(detect(PAPER, Context(token="tok"), None, known))
    by_url = {link["url"]: link["origin"] for link in got}
    assert by_url["https://github.com/fan/llama-notes"] == "github"
    assert "https://github.com/someone/unrelated" not in by_url
    # the token goes to GitHub only
    for url, _, headers in calls:
        auth = (headers or {}).get("Authorization")
        assert (auth == "Bearer tok") == url.startswith(repo_detect.GITHUB_API)
    # with a token all three GitHub queries run (DOI, arXiv id, title)
    searches = [c for c in calls if c[0].endswith("/search/repositories")]
    assert len(searches) == 3


def test_detect_respects_switched_off_sources(web):
    routes, calls = web
    routes[f"{repo_detect.HUGGINGFACE}/api/papers/"] = {"githubRepo": "https://github.com/a/b"}
    off = frozenset(s for s in repo_detect.SOURCES if s != "huggingface")
    got = asyncio.run(detect(PAPER, Context(disabled=off), None, set()))
    assert [link["url"] for link in got] == ["https://github.com/a/b"]
    assert all(c[0].startswith(repo_detect.HUGGINGFACE) for c in calls)


def test_datacite_only_without_crossref_record(web):
    routes, _ = web
    paper = {"source_id": "doi:10.5555/dc", "title": "x", "doi": "10.5555/dc"}
    routes[f"{repo_detect.DATACITE}/dois/10.5555/dc"] = {
        "data": {
            "attributes": {
                "relatedIdentifiers": [
                    {
                        "relatedIdentifier": "https://github.com/dc/code",
                        "relationType": "References",
                    },
                    {"relatedIdentifier": "https://github.com/dc/no", "relationType": "IsCitedBy"},
                ]
            }
        }
    }
    got = asyncio.run(detect(paper, Context(), None, set()))
    assert [(link["url"], link["origin"]) for link in got] == [
        ("https://github.com/dc/code", "datacite")
    ]


def test_github_without_token_runs_two_queries(web):
    _, calls = web
    asyncio.run(repo_detect.from_github(PAPER, ""))
    assert len([c for c in calls if c[0].endswith("/search/repositories")]) == 2
    assert all("Authorization" not in (c[2] or {}) for c in calls)


def test_zenodo_title_match_without_doi(web):
    routes, calls = web
    paper = {"source_id": "local:x", "title": "A long enough title for searching"}
    routes[f"{repo_detect.ZENODO}/api/records"] = {
        "hits": {
            "hits": [
                {"id": 1, "metadata": {"title": "A long enough title for searching"}},
                {"id": 2, "metadata": {"title": "Something else entirely here"}},
            ]
        }
    }
    got = asyncio.run(repo_detect.from_zenodo(paper))
    assert [link["url"] for link in got] == ["https://zenodo.org/records/1"]
    assert calls[0][1]["q"].startswith('title:"')


def test_broken_reply_does_not_stop_other_sources(web, monkeypatch):
    routes, _ = web
    routes[f"{repo_detect.ZENODO}/api/records"] = {"hits": {"hits": [{"id": 9}]}}

    async def boom(paper):
        raise ValueError("bad json shape")

    monkeypatch.setattr(repo_detect, "from_huggingface", boom)
    paper = {"source_id": "arxiv:2307.09288", "title": "short"}
    assert asyncio.run(detect(paper, Context(), None, set())) == []


def test_fetch_decodes_compressed_replies_and_caps_size(monkeypatch):
    import gzip

    def handler(request):
        if request.url.path == "/big":
            return httpx.Response(200, content=b"x" * (repo_detect.MAX_BYTES + 10))
        body = gzip.compress(b'{"githubRepo": "https://github.com/a/b"}')
        return httpx.Response(200, content=body, headers={"Content-Encoding": "gzip"})

    monkeypatch.setattr(
        repo_detect, "_http", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )
    resp = asyncio.run(repo_detect._fetch_http("https://huggingface.co/api/papers/1"))
    assert resp is not None and resp.json() == {"githubRepo": "https://github.com/a/b"}
    assert asyncio.run(repo_detect._fetch_http("https://huggingface.co/big")) is None


def test_zenodo_latest(web):
    routes, _ = web
    routes[f"{repo_detect.ZENODO}/api/records/21864540/versions/latest"] = httpx.Response(
        302, headers={"Location": "https://zenodo.org/api/records/22817013"}
    )
    routes[f"{repo_detect.ZENODO}/api/records/5/versions/latest"] = {"id": 5}
    routes[f"{repo_detect.ZENODO}/api/records/6/versions/latest"] = httpx.Response(
        302, headers={"Location": "https://evil.example/api/records/1"}
    )
    assert asyncio.run(repo_detect.zenodo_latest("21864540")) == "22817013"
    assert asyncio.run(repo_detect.zenodo_latest("5")) == "5"
    assert asyncio.run(repo_detect.zenodo_latest("6")) is None
    assert asyncio.run(repo_detect.zenodo_latest("7")) is None  # 404


def test_pdf_zenodo_concept_id_becomes_latest_version(web, monkeypatch):
    routes, _ = web
    routes[f"{repo_detect.ZENODO}/api/records/21864540/versions/latest"] = httpx.Response(
        302, headers={"Location": "https://zenodo.org/api/records/22817013"}
    )
    # pdfium-style text: CRLF line ends, a DOI broken after "/", a soft break mark
    text = (
        "Data and code availability\r\nOriginal code has been deposited at Zenodo (DOI: "
        "https://doi.org/ \r\n10.5281/zenodo.21864540) and the atlas at https://github.com/"
        "ArcInstitute/ \r\narc-virtual-cell-atlas. Re\ufffe\r\nproducibility."
    )

    async def from_pdf(path):
        return pdf_links(text)

    monkeypatch.setattr(repo_detect, "from_pdf", from_pdf)
    paper = {"source_id": "doi:10.1016/j.cell.2026.08.035", "title": "x"}
    got = asyncio.run(detect(paper, Context(), None, set()))
    urls = [link["url"] for link in got]
    assert urls[:2] == [
        "https://zenodo.org/records/22817013",
        "https://github.com/ArcInstitute/arc-virtual-cell-atlas",
    ]
    zen = got[0]
    assert zen["evidence"].startswith("[Data and code availability]")
    assert zen["evidence"].endswith("(cited zenodo.21864540, latest version 22817013)")
    # an already stored (or rejected) latest record is not offered again
    again = asyncio.run(detect(paper, Context(), None, {"https://zenodo.org/records/22817013"}))
    assert "https://zenodo.org/records/22817013" not in [link["url"] for link in again]
    # Zenodo switched off: no version lookup, the cited id stays
    off = asyncio.run(detect(paper, Context(disabled=frozenset({"zenodo"})), None, set()))
    assert off[0]["url"] == "https://zenodo.org/records/21864540"
