"""PDF text: pypdf first, PDFium in a child process when pypdf falls short."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from app import pdf_text, pdfium_text
from app.pdf_text import PdfTextError, extract_text

from .test_ai import _pdf_bytes

HAS_PDFIUM = os.path.isfile(os.environ.get("LINXIV_PDFIUM_LIB", ""))


@pytest.fixture
def pdf(tmp_path) -> Path:
    path = tmp_path / "paper.pdf"
    path.write_bytes(_pdf_bytes("Code at github.com/lab/tool"))
    return path


@pytest.fixture
def child(monkeypatch, tmp_path):
    """Fake PDFium child: set `reply` (JSON-able, or an exception) per test."""
    lib = tmp_path / "libpdfium.so"
    lib.write_bytes(b"")
    monkeypatch.setenv("LINXIV_PDFIUM_LIB", str(lib))
    state: dict = {"reply": {"text": "from pdfium", "truncated": False}, "calls": []}

    def run(argv, **kw):
        state["calls"].append((argv, kw))
        reply = state["reply"]
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, subprocess.CompletedProcess):
            return reply
        return subprocess.CompletedProcess(argv, 0, json.dumps(reply).encode(), b"")

    monkeypatch.setattr(pdf_text.subprocess, "run", run)
    return state


def _broken_pages(monkeypatch, fail_all: bool):
    from pypdf import PageObject

    real = PageObject.extract_text
    calls = {"n": 0}

    def extract(self, *a, **kw):
        calls["n"] += 1
        if fail_all or calls["n"] == 1:
            raise ValueError("More than one /FontFile found")
        return real(self, *a, **kw)

    monkeypatch.setattr(PageObject, "extract_text", extract)


def test_pypdf_text_needs_no_pdfium(pdf, child):
    text, truncated = extract_text(pdf)
    assert "github.com/lab/tool" in text and truncated is False
    assert child["calls"] == []


def test_every_page_failing_falls_back_to_pdfium(pdf, child, monkeypatch):
    _broken_pages(monkeypatch, fail_all=True)
    assert extract_text(pdf) == ("from pdfium", False)
    argv, kw = child["calls"][0]
    assert argv[1:4] == ["-m", "app.pdfium_text", str(pdf)]
    assert kw["timeout"] == pdf_text.PDFIUM_TIMEOUT
    assert set(kw["env"]) == {"PATH", "LINXIV_PDFIUM_LIB"}


def test_unopenable_file_falls_back_then_raises(tmp_path, child):
    junk = tmp_path / "junk.pdf"
    junk.write_bytes(b"%PDF-1.4 not really")
    assert extract_text(junk) == ("from pdfium", False)
    child["reply"] = {"text": "  ", "truncated": False}
    with pytest.raises(PdfTextError):
        extract_text(junk)


@pytest.mark.parametrize(
    "reply",
    [
        subprocess.TimeoutExpired(["x"], 60),
        OSError("no exec"),
        subprocess.CompletedProcess(["x"], -11, b"", b""),  # PDFium crashed
        subprocess.CompletedProcess(["x"], 0, b"not json", b""),
        subprocess.CompletedProcess(["x"], 2, b'{"error": "not a readable PDF"}', b""),
    ],
)
def test_pdfium_trouble_keeps_original_error(tmp_path, child, reply):
    junk = tmp_path / "junk.pdf"
    junk.write_bytes(b"%PDF-1.4 not really")
    child["reply"] = reply
    with pytest.raises(PdfTextError, match="could not read the PDF"):
        extract_text(junk)


def test_no_pdfium_library(tmp_path, monkeypatch):
    monkeypatch.delenv("LINXIV_PDFIUM_LIB", raising=False)
    junk = tmp_path / "junk.pdf"
    junk.write_bytes(b"%PDF-1.4 not really")
    with pytest.raises(PdfTextError):
        extract_text(junk)


def test_some_pages_failing_uses_the_longer_text(tmp_path, child, monkeypatch):
    two = tmp_path / "two.pdf"
    two.write_bytes(_pdf_bytes("short"))
    _broken_pages(monkeypatch, fail_all=False)  # the only page fails
    child["reply"] = {"text": "pdfium read every page", "truncated": True}
    assert extract_text(two) == ("pdfium read every page", True)


def test_clean_joins_hyphenated_words():
    assert pdfium_text.clean("com\ufffe\r\npounds and repro\u00ad\nducibility\r\nnext") == (
        "compounds and reproducibility\nnext"
    )


def test_child_reports_bad_arguments(capsys):
    assert pdfium_text.main(["only-path"]) == 2
    assert "usage" in json.loads(capsys.readouterr().out)["error"]


def test_child_without_library(pdf, monkeypatch, capsys):
    monkeypatch.setattr(pdfium_text, "_limit", lambda: None)
    monkeypatch.setenv("LINXIV_PDFIUM_LIB", "/nowhere/libpdfium.so")
    assert pdfium_text.main([str(pdf), "5", "1000"]) == 2
    assert json.loads(capsys.readouterr().out) == {"error": "no PDFium library"}


@pytest.mark.skipif(not HAS_PDFIUM, reason="needs LINXIV_PDFIUM_LIB (server-test image)")
def test_real_pdfium_child(pdf, tmp_path, monkeypatch):
    """The real child process with the image's libpdfium.so."""
    _broken_pages(monkeypatch, fail_all=True)
    text, truncated = extract_text(pdf)
    assert "github.com/lab/tool" in text and truncated is False
    junk = tmp_path / "junk.pdf"
    junk.write_bytes(b"%PDF-1.4 not really")
    with pytest.raises(PdfTextError):
        extract_text(junk)
