"""Turn a PDF page (text layer or OCR) into classified layout items.

An *item* is one run of text with a role:

  price     large headline price (LidlFontPrice*, or tall digits in OCR)
  title     product name line (LidlFontCondPro-Bold ~10 pt)
  desc      description line (LidlFontCondPro-* 6.5-9 pt): "Je 500 g", "1 kg = 9.18"
  small     everything else near prices: "-20%", "UVP", "Mit Lidl Plus", "d)", old prices
  header    big validity header "Ab Mo. 30.11. bis Sa. 5.12."
  footnote  legal footer text (size <= 6.5 near the bottom)
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import pymupdf as fitz

from . import fields
from .ocr import OcrWord


@dataclass
class Item:
    text: str
    bbox: fitz.Rect
    role: str
    size: float = 0.0
    font: str = ""
    rotated: bool = False
    source: str = "text"  # text | ocr
    bullet: bool = False  # raw text started with a no-break space (icon bullet lines in wine tiles)
    conf: float = 100.0

    @property
    def cx(self) -> float:
        return (self.bbox.x0 + self.bbox.x1) / 2

    @property
    def cy(self) -> float:
        return (self.bbox.y0 + self.bbox.y1) / 2


@dataclass
class PageLayout:
    number: int
    width: float
    height: float
    items: list[Item] = field(default_factory=list)
    word_count: int = 0
    image_boxes: list[fitz.Rect] = field(default_factory=list)
    method: str = "text"

    def role(self, *roles: str) -> list[Item]:
        return [i for i in self.items if i.role in roles]


def _short_font(name: str) -> str:
    return name.split("+")[-1]


def _classify_span(
    text: str, font: str, size: float, rotated: bool, bbox: fitz.Rect, page_h: float
) -> str:
    t = text.strip()
    if "LidlFontPrice" in font and size >= 15 and fields.parse_price(t) is not None:
        return "price"
    if rotated:
        return "small"
    if size <= 6.6 and bbox.y0 > page_h - 70:
        return "footnote"
    if size >= 14 and fields.parse_validity(t, _DUMMY_ANCHOR):
        return "header"
    if (
        "LidlFontPro-Bold" == font
        and 9.5 <= size <= 12.5
        and re.search(r"[A-Za-zÄÖÜäöüß]{3,}", t)
        and not re.search(
            r"%|Lidl\s*Plus|^/|^(?:Ab|Oder|Nur|Bis|Statt)\s|Punkte|/5\b|lidl\.de|online|Gültig",
            t,
        )
    ):
        return "title"  # wine/online tiles use the wide font for names
    if "CondPro" in font:
        if 9.2 <= size <= 13 and "Bold" in font:
            return "title"
        if 6.5 <= size < 9.2:
            return "desc"
    return "small"


from datetime import date as _date

_DUMMY_ANCHOR = _date(2026, 1, 1)


def extract_text_layout(page: fitz.Page, number: int) -> PageLayout:
    """Text-layer path: spans with font names and sizes."""
    lay = PageLayout(number=number, width=page.rect.width, height=page.rect.height)
    lay.word_count = len(page.get_text("words"))
    lay.image_boxes = [fitz.Rect(i["bbox"]) for i in page.get_image_info()]
    d = page.get_text("dict", flags=fitz.TEXT_PRESERVE_WHITESPACE)
    for block in d["blocks"]:
        if block.get("type") != 0:
            continue
        for line in block["lines"]:
            rotated = abs(line["dir"][1]) > 0.2
            # merge consecutive spans with the same role into one item
            cur: Item | None = None
            for s in line["spans"]:
                txt = s["text"]
                if not txt.strip():
                    continue
                font = _short_font(s["font"])
                bbox = fitz.Rect(s["bbox"])
                role = _classify_span(txt, font, s["size"], rotated, bbox, lay.height)
                if (
                    cur is not None
                    and cur.role == role
                    and role != "price"
                    and abs(cur.size - s["size"]) < 1.5
                ):
                    cur.text += txt
                    cur.bbox |= bbox
                    continue
                cur = Item(
                    text=txt,
                    bbox=bbox,
                    role=role,
                    size=s["size"],
                    font=font,
                    rotated=rotated,
                    bullet=txt.startswith("\u00a0"),
                )
                lay.items.append(cur)
    # The header phrase may be split over spans; classify joined big lines again
    for it in lay.items:
        it.text = re.sub(r"[ \t]+", " ", it.text).strip()
        if (
            it.role == "small"
            and it.size >= 14
            and fields.parse_validity(it.text, _DUMMY_ANCHOR)
        ):
            it.role = "header"
    _merge_split_headers(lay)
    return lay


def _merge_split_headers(lay: PageLayout) -> None:
    """'Ab' 'Mo.' '30.11.' may come as separate big spans; join spans on one baseline."""
    bigs = [
        i
        for i in lay.items
        if i.size >= 14 and i.role in ("small", "header") and not i.rotated
    ]
    bigs.sort(key=lambda i: (round(i.bbox.y1), i.bbox.x0))
    rows: list[list[Item]] = []
    for it in bigs:
        if (
            rows
            and abs(rows[-1][-1].bbox.y1 - it.bbox.y1) < 3
            and it.bbox.x0 - rows[-1][-1].bbox.x1 < 20
        ):
            rows[-1].append(it)
        else:
            rows.append([it])
    for row in rows:
        if len(row) < 2:
            continue
        text = " ".join(i.text for i in row)
        if fields.parse_validity(text, _DUMMY_ANCHOR) and not any(
            i.role == "header" for i in row
        ):
            bbox = fitz.Rect(row[0].bbox)
            for i in row[1:]:
                bbox |= i.bbox
                lay.items.remove(i)
            row[0].text, row[0].bbox, row[0].role = text, bbox, "header"


# --- OCR path ------------------------------------------------------------------

_DESC_HINT = re.compile(
    r"^(Je\b|Versch|Ca\.|ca\.|\d+\s*(?:kg|g|l|ml)\b|1\s*(?:kg|l)\s*=|kg-Preis|Gekühlt|Tiefgefroren|"
    r"Normalpreis|Mit\s|In\s|Aus\s|\d)",
    re.IGNORECASE,
)


def extract_ocr_layout(
    page: fitz.Page, number: int, words: list[OcrWord]
) -> PageLayout:
    """OCR path: no fonts, so roles come from glyph height and position.

    Lower confidence by design; items carry source='ocr'.
    """
    lay = PageLayout(
        number=number, width=page.rect.width, height=page.rect.height, method="ocr"
    )
    lay.word_count = len(words)
    lay.image_boxes = []
    words = [w for w in words if w.conf >= 30]
    # group to tesseract lines
    lines: dict[tuple, list[OcrWord]] = {}
    for w in words:
        lines.setdefault((w.block, w.par, w.line), []).append(w)
    paragraphs: dict[tuple, list[Item]] = {}
    for key, ws in sorted(lines.items()):
        ws.sort(key=lambda w: w.bbox[0])
        # pull out price-looking tall tokens (also "4." + "99*" split by OCR)
        i = 0
        rest: list[OcrWord] = []
        while i < len(ws):
            w = ws[i]
            h = w.bbox[3] - w.bbox[1]
            txt = w.text
            if (
                i + 1 < len(ws)
                and re.fullmatch(r"\d{1,4}[.,]", txt)
                and re.fullmatch(r"\d{2}\*?", ws[i + 1].text)
            ):
                txt = txt + ws[i + 1].text
                bb = fitz.Rect(w.bbox) | fitz.Rect(ws[i + 1].bbox)
                i += 1
            else:
                bb = fitz.Rect(w.bbox)
            # price font: big euros with small raised cents -> OCR reads "4.44*" as "444"
            m = re.fullmatch(r"(\d{1,3})(\d{2})[*\"°']*", txt)
            if h >= 18 and fields.parse_price(txt) is None and m:
                txt = f"{m.group(1)}.{m.group(2)}"
            txt = re.sub(r"[\"°']+$", "", txt)
            line_text = " ".join(x.text for x in ws)
            in_header = bool(re.search(r"\b(Ab|bis)\b", line_text))
            if h >= 16 and not in_header and fields.parse_price(txt) is not None:
                lay.items.append(
                    Item(
                        text=txt,
                        bbox=bb,
                        role="price",
                        size=h,
                        source="ocr",
                        conf=w.conf,
                    )
                )
            else:
                rest.append(w)
            i += 1
        if not rest:
            continue
        # split the remaining words into runs (large gaps break a line)
        run: list[OcrWord] = [rest[0]]
        runs = []
        for w in rest[1:]:
            if w.bbox[0] - run[-1].bbox[2] > 12:
                runs.append(run)
                run = [w]
            else:
                run.append(w)
        runs.append(run)
        for r in runs:
            bb = fitz.Rect(r[0].bbox)
            for w in r[1:]:
                bb |= fitz.Rect(w.bbox)
            text = " ".join(w.text for w in r)
            h = bb.height
            conf = sum(w.conf for w in r) / len(r)
            if h <= 7 and bb.y0 > lay.height - 70:
                role = "footnote"
            elif h >= 14 and fields.parse_validity(text, _DUMMY_ANCHOR):
                role = "header"
            else:
                role = "line"
            it = Item(text=text, bbox=bb, role=role, size=h, source="ocr", conf=conf)
            lay.items.append(it)
            if role == "line":
                paragraphs.setdefault(key[:2], []).append(it)
    # inside a paragraph: leading lines are the title, then description
    for items in paragraphs.values():
        items.sort(key=lambda i: i.bbox.y0)
        in_desc = False
        for it in items:
            short = len(it.text) <= 6 or fields.parse_discount(it.text) is not None
            if short or re.search(r"UVP|Lidl Plus|%", it.text):
                it.role = "small"
                continue
            if not in_desc and _DESC_HINT.search(it.text) and it is not items[0]:
                in_desc = True
            it.role = "desc" if in_desc else "title"
    return lay
