"""Plain text from a saved PDF, for the AI summary and tags, the PDF full-text
index and repository search. Bounded: a page cap and a character cap, so a huge
or hostile PDF can't stall the server.

pypdf reads it first. When pypdf fails on the file or on some pages, or finds
no text, PDFium (the library the image ships for the linXiv CLI) reads it in a
child process (app/pdfium_text.py) and its text is used if it holds more. Some
publisher PDFs carry fonts pypdf rejects on every page; PDFium reads them.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
import sys
from pathlib import Path

from pypdf import PdfReader

MAX_PAGES = 40
MAX_CHARS = 60_000
# The PDFium child: wall-clock limit, and its JSON reply's size limit.
PDFIUM_TIMEOUT = 60
PDFIUM_MAX_OUTPUT = 16 * 1024 * 1024
_SERVER_DIR = Path(__file__).resolve().parent.parent

log = logging.getLogger(__name__)
# pypdf logs a warning per malformed object; the caller only needs the text.
logging.getLogger("pypdf").setLevel(logging.ERROR)


class PdfTextError(Exception):
    pass


def _pypdf(path: Path, max_pages: int, max_chars: int) -> tuple[str, bool, int]:
    """(text, truncated, pages that failed). Raises PdfTextError when the file
    can't be opened or is encrypted."""
    try:
        reader = PdfReader(path)
        if reader.is_encrypted and not reader.decrypt(""):
            raise PdfTextError("the PDF is encrypted")
        pages = reader.pages
        truncated = len(pages) > max_pages
    except PdfTextError:
        raise
    except Exception as e:  # pypdf raises many types on malformed files
        raise PdfTextError(f"could not read the PDF ({type(e).__name__})") from e
    parts: list[str] = []
    size = failed = 0
    for i in range(min(len(pages), max_pages)):
        try:
            text = (pages[i].extract_text() or "").strip()
        except Exception:  # noqa: BLE001 - one bad page (font, stream) skips that page
            failed += 1
            continue
        if not text:
            continue
        parts.append(text)
        size += len(text) + 2
        if size >= max_chars:
            truncated = True
            break
    return "\n\n".join(parts)[:max_chars], truncated, failed


def _pdfium(path: Path, max_pages: int, max_chars: int) -> tuple[str, bool] | None:
    """PDFium's (text, truncated) from a child process; None when it is not
    available, fails, crashes or times out."""
    lib = os.environ.get("LINXIV_PDFIUM_LIB", "")
    if not lib or not os.path.isfile(lib):
        return None
    env = {"PATH": os.environ.get("PATH", ""), "LINXIV_PDFIUM_LIB": lib}
    try:
        done = subprocess.run(  # noqa: S603 - fixed argv: this interpreter, our module
            [sys.executable, "-m", "app.pdfium_text", str(path), str(max_pages), str(max_chars)],
            cwd=_SERVER_DIR,
            env=env,
            capture_output=True,
            timeout=PDFIUM_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        log.info("PDFium text: %s", type(e).__name__)
        return None
    if done.returncode != 0 or len(done.stdout) > PDFIUM_MAX_OUTPUT:
        log.info("PDFium text: exit %s", done.returncode)
        return None
    try:
        reply = json.loads(done.stdout)
    except ValueError:
        return None
    text = reply.get("text") if isinstance(reply, dict) else None
    if not isinstance(text, str):
        return None
    return text[:max_chars], bool(reply.get("truncated"))


def extract_text(
    path: Path, max_pages: int = MAX_PAGES, max_chars: int = MAX_CHARS
) -> tuple[str, bool]:
    """(text, truncated). Blocking: run it in a worker thread."""
    try:
        text, truncated, failed = _pypdf(path, max_pages, max_chars)
    except PdfTextError as e:
        if "encrypted" in str(e):
            raise
        found = _pdfium(path, max_pages, max_chars)
        if found is None or not found[0].strip():
            raise
        return found
    if failed or not text.strip():
        found = _pdfium(path, max_pages, max_chars)
        if found is not None and len(found[0]) > len(text):
            return found
    return text, truncated


# Extraction is CPU-bound and can hold a lot of memory on big files: at most this
# many run at once (AI summary, PDF full-text index, repository search); the rest
# wait.
MAX_PARALLEL = 2
_slots = asyncio.Semaphore(MAX_PARALLEL)


async def extract_text_async(
    path: Path, max_pages: int = MAX_PAGES, max_chars: int = MAX_CHARS
) -> tuple[str, bool]:
    """extract_text in a worker thread, at most MAX_PARALLEL at a time."""
    async with _slots:
        return await asyncio.to_thread(extract_text, path, max_pages, max_chars)
