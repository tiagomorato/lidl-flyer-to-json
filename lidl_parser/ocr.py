"""Tesseract OCR helpers. OCR output is always kept separate from text-layer output."""

from __future__ import annotations

import io
import os
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import pymupdf as fitz  # PyMuPDF
from PIL import Image, ImageChops, ImageOps


@dataclass
class OcrWord:
    text: str
    bbox: tuple[float, float, float, float]  # PDF points
    conf: float
    block: int
    par: int
    line: int


def tesseract_available() -> bool:
    try:
        subprocess.run(["tesseract", "--version"], capture_output=True, check=True)
        return True
    except (OSError, subprocess.CalledProcessError):
        return False


@dataclass
class RenderedPage:
    """A page image ready for tesseract. Rendering uses PyMuPDF, which is not thread-safe, so it
    happens in the calling thread; only the tesseract subprocess runs in worker threads."""

    png: bytes
    scale: float
    offset: tuple[float, float]


def render_for_ocr(
    page: fitz.Page,
    dpi: int = 300,
    clip: fitz.Rect | None = None,
    preprocess: bool = True,
) -> RenderedPage:
    pix = page.get_pixmap(dpi=dpi, clip=clip)
    im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    if preprocess:
        # Lidl prices are yellow on red/blue. darker(R, G) keeps yellow and white bright and
        # turns red and blue panels dark, which gives tesseract far more contrast.
        r, g, _ = im.split()
        im = ImageOps.autocontrast(ImageChops.darker(r, g))
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    offset = (clip.x0, clip.y0) if clip is not None else (0.0, 0.0)
    return RenderedPage(png=buf.getvalue(), scale=72.0 / dpi, offset=offset)


def run_tesseract(
    rendered: RenderedPage,
    lang: str = "deu",
    psm: int = 11,
    single_thread: bool = False,
) -> list[OcrWord]:
    """Thread-safe: no PyMuPDF calls, only a subprocess (which releases the GIL).

    With single_thread=True tesseract's own OpenMP threads are switched off, so that several
    pages OCR'd in parallel do not oversubscribe the CPU.
    """
    env = dict(os.environ, OMP_THREAD_LIMIT="1") if single_thread else None
    with tempfile.TemporaryDirectory() as tmp:
        img = Path(tmp) / "page.png"
        img.write_bytes(rendered.png)
        res = subprocess.run(
            ["tesseract", str(img), "stdout", "-l", lang, "--psm", str(psm), "tsv"],
            capture_output=True,
            text=True,
            check=True,
            env=env,
        )
    scale = rendered.scale
    ox, oy = rendered.offset
    words: list[OcrWord] = []
    for row in res.stdout.splitlines()[1:]:
        cols = row.split("\t")
        if len(cols) < 12 or not cols[11].strip():
            continue
        try:
            conf = float(cols[10])
        except ValueError:
            continue
        if conf < 0:
            continue
        x, y, w, h = (int(c) for c in cols[6:10])
        words.append(
            OcrWord(
                text=cols[11].strip(),
                bbox=(
                    ox + x * scale,
                    oy + y * scale,
                    ox + (x + w) * scale,
                    oy + (y + h) * scale,
                ),
                conf=conf,
                block=int(cols[2]),
                par=int(cols[3]),
                line=int(cols[4]),
            )
        )
    return words


def ocr_page(
    page: fitz.Page,
    dpi: int = 300,
    clip: fitz.Rect | None = None,
    lang: str = "deu",
    psm: int = 11,
    preprocess: bool = True,
) -> list[OcrWord]:
    """Render (part of) a page and OCR it. Returns words in PDF coordinates.

    psm 11 (sparse text) works best on flyer pages, where text is scattered
    over images and coloured panels.
    """
    return run_tesseract(
        render_for_ocr(page, dpi, clip, preprocess), lang=lang, psm=psm
    )
