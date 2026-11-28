from __future__ import annotations

import pytest

from app.repo_url import github_name, normalize


@pytest.mark.parametrize(
    ("raw", "url", "host", "kind"),
    [
        ("https://github.com/Owner/Repo", "https://github.com/Owner/Repo", "github", "code"),
        ("github.com/owner/repo.git", "https://github.com/owner/repo", "github", "code"),
        ("http://www.github.com/o/r/tree/main/src", "https://github.com/o/r", "github", "code"),
        ("https://github.com/o/r).", "https://github.com/o/r", "github", "code"),
        ("https://github.com/o/r?tab=readme#x", "https://github.com/o/r", "github", "code"),
        (
            "https://gitlab.com/g/sub/proj/-/tree/x",
            "https://gitlab.com/g/sub/proj",
            "gitlab",
            "code",
        ),
        ("https://codeberg.org/a/b/", "https://codeberg.org/a/b", "codeberg", "code"),
        ("https://zenodo.org/record/12345", "https://zenodo.org/records/12345", "zenodo", "data"),
        (
            "https://zenodo.org/records/12345/files",
            "https://zenodo.org/records/12345",
            "zenodo",
            "data",
        ),
        ("10.5281/zenodo.777", "https://zenodo.org/records/777", "zenodo", "data"),
        ("doi:10.5281/ZENODO.777", "https://zenodo.org/records/777", "zenodo", "data"),
        ("https://doi.org/10.5281/zenodo.42", "https://zenodo.org/records/42", "zenodo", "data"),
        (
            "https://doi.org/10.5061/dryad.abc12",
            "https://doi.org/10.5061/dryad.abc12",
            "dryad",
            "data",
        ),
        ("https://osf.io/abcde/", "https://osf.io/abcde", "osf", "data"),
        (
            "https://huggingface.co/datasets/org/set/tree/main",
            "https://huggingface.co/datasets/org/set",
            "huggingface",
            "data",
        ),
        (
            "https://huggingface.co/spaces/org/demo",
            "https://huggingface.co/spaces/org/demo",
            "huggingface",
            "code",
        ),
    ],
)
def test_normalize_known_hosts(raw, url, host, kind):
    got = normalize(raw)
    assert got is not None
    assert (got.url, got.host, got.kind) == (url, host, kind)


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "https://github.com/owner",
        "https://github.com/topics/python",
        "https://github.com/orgs/x/people",
        "https://zenodo.org/communities/x",
        "https://doi.org/10.1038/nature14539",  # a paper DOI, not a repository
        "10.1038/nature14539",
        "https://example.org/code",
        "ftp://github.com/o/r",
        "https://github.com/o/r with space",
        "https://huggingface.co/papers/2106.09685",
    ],
)
def test_normalize_rejects(raw):
    assert normalize(raw) is None


def test_other_links_only_by_hand():
    got = normalize("https://Example.org/lab/tool/?v=2", allow_other=True)
    assert got is not None
    assert (got.url, got.host, got.kind) == ("https://example.org/lab/tool?v=2", "other", "code")
    assert normalize("https://user:pw@example.org/x", allow_other=True) is None
    assert normalize("javascript:alert(1)", allow_other=True) is None


def test_github_name():
    assert github_name("https://github.com/a/b") == "a/b"
    assert github_name("https://gitlab.com/a/b") is None
