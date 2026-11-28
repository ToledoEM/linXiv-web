"""PDF text with PDFium, for PDFs pypdf can't read (app/pdf_text.py).

Runs as its own process, `python -m app.pdfium_text <path> <max_pages>
<max_chars>`, so a PDF that crashes or hangs PDFium only takes this child down,
never the web server. It uses the libpdfium.so the image already ships for the
linXiv CLI (`LINXIV_PDFIUM_LIB`) through ctypes; no extra package.

Prints one JSON object: `{"text", "truncated"}`, or `{"error": "<what>"}` with
exit code 2.
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import sys

# Child limits: a hostile PDF gets this much memory and CPU, then dies.
MEMORY_BYTES = 1024 * 1024 * 1024
CPU_SECONDS = 50

# PDFium marks a hyphen that breaks a word at the line end as U+FFFE (or keeps a
# soft hyphen U+00AD); the word continues on the next line.
_BREAK = re.compile("[\ufffe\u00ad][ \t]*(?:\r?\n)?")


class PdfiumError(Exception):
    pass


def clean(text: str) -> str:
    """Join words PDFium split at a line-end hyphen; plain newlines."""
    return _BREAK.sub("", text).replace("\r\n", "\n").replace("\r", "\n")


def _load(path: str) -> ctypes.CDLL:
    if not path or not os.path.isfile(path):
        raise PdfiumError("no PDFium library")
    lib = ctypes.CDLL(path)
    void, handle, num = None, ctypes.c_void_p, ctypes.c_int
    sigs = {
        "FPDF_InitLibrary": ([], void),
        "FPDF_LoadDocument": ([ctypes.c_char_p, ctypes.c_char_p], handle),
        "FPDF_GetPageCount": ([handle], num),
        "FPDF_GetLastError": ([], ctypes.c_ulong),
        "FPDF_LoadPage": ([handle, num], handle),
        "FPDF_ClosePage": ([handle], void),
        "FPDF_CloseDocument": ([handle], void),
        "FPDFText_LoadPage": ([handle], handle),
        "FPDFText_CountChars": ([handle], num),
        "FPDFText_GetText": ([handle, num, num, ctypes.c_void_p], num),
        "FPDFText_ClosePage": ([handle], void),
    }
    for name, (args, res) in sigs.items():
        fn = getattr(lib, name)
        fn.argtypes = args
        fn.restype = res
    lib.FPDF_InitLibrary()
    return lib


def extract(lib_path: str, pdf: str, max_pages: int, max_chars: int) -> tuple[str, bool]:
    """(text, truncated) of the first `max_pages` pages, at most `max_chars`."""
    lib = _load(lib_path)
    doc = lib.FPDF_LoadDocument(os.fsencode(pdf), None)
    if not doc:
        # 4: password needed; anything else: not a readable PDF.
        raise PdfiumError(
            "the PDF is encrypted" if lib.FPDF_GetLastError() == 4 else "not a readable PDF"
        )
    try:
        pages = lib.FPDF_GetPageCount(doc)
        truncated = pages > max_pages
        parts: list[str] = []
        size = 0
        for i in range(min(pages, max_pages)):
            page = lib.FPDF_LoadPage(doc, i)
            if not page:
                continue
            text_page = lib.FPDFText_LoadPage(page)
            try:
                count = lib.FPDFText_CountChars(text_page) if text_page else 0
                if count > 0:
                    buf = ctypes.create_string_buffer((count + 1) * 2)
                    lib.FPDFText_GetText(text_page, 0, count, buf)
                    text = clean(buf.raw[: count * 2].decode("utf-16-le", "replace")).strip()
                    if text:
                        parts.append(text)
                        size += len(text) + 2
            finally:
                if text_page:
                    lib.FPDFText_ClosePage(text_page)
                lib.FPDF_ClosePage(page)
            if size >= max_chars:
                truncated = True
                break
    finally:
        lib.FPDF_CloseDocument(doc)
    return "\n\n".join(parts)[:max_chars], truncated


def _limit() -> None:
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (MEMORY_BYTES, MEMORY_BYTES))
        resource.setrlimit(resource.RLIMIT_CPU, (CPU_SECONDS, CPU_SECONDS))
    except (ImportError, ValueError, OSError):
        pass  # not on Linux, or already lower: the parent's timeout still applies


def main(argv: list[str]) -> int:
    try:
        pdf, max_pages, max_chars = argv[0], int(argv[1]), int(argv[2])
    except (IndexError, ValueError):
        print(json.dumps({"error": "usage: <path> <max_pages> <max_chars>"}))
        return 2
    _limit()
    try:
        text, truncated = extract(
            os.environ.get("LINXIV_PDFIUM_LIB", ""), pdf, max_pages, max_chars
        )
    except (PdfiumError, OSError) as e:
        print(json.dumps({"error": str(e) if isinstance(e, PdfiumError) else type(e).__name__}))
        return 2
    sys.stdout.write(json.dumps({"text": text, "truncated": truncated}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
