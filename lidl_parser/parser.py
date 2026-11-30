"""Orchestration: PDF -> pages -> tiles -> products -> JSON + debug images + quality report."""

from __future__ import annotations

import collections
import hashlib
import os
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, date, datetime
from pathlib import Path

import pymupdf as fitz
from PIL import Image, ImageDraw, ImageFont

from . import fields, tiles
from .layout import PageLayout, extract_ocr_layout, extract_text_layout
from .ocr import ocr_page, render_for_ocr, run_tesseract, tesseract_available

MIN_TEXT_WORDS = (
    25  # fewer text-layer words than this -> treat page as image/vector-only
)


def _flyer_dates(
    doc: fitz.Document, pdf_name: str
) -> tuple[date | None, date | None, date | None, list[str]]:
    """Return (week_monday, valid_from, valid_to, notes). Content first, file name as fallback."""
    notes = []
    week_counts = collections.Counter()
    for page in doc:
        footer = page.get_text(
            "text",
            clip=fitz.Rect(0, page.rect.height - 25, page.rect.width, page.rect.height),
        )
        m = fields.parse_flyer_week(footer)
        if m:
            week_counts[m] += 1
    monday = week_counts.most_common(1)[0][0] if week_counts else None
    by_name = fields.parse_filename_dates(pdf_name)
    if monday is None and by_name:
        monday = by_name[0]
        notes.append("flyer week taken from file name (no 'NN/YYYY' footer found)")
    if monday is None:
        return None, None, None, ["no flyer week found; dates unresolved"]
    vf, vt = monday, fields.week_saturday(monday)
    if by_name and (by_name[0] != vf or by_name[1] != vt):
        notes.append(
            f"file name dates {by_name[0]}..{by_name[1]} differ from footer week {vf}..{vt}"
        )
    return monday, vf, vt, notes


def _page_validity_fn(lay: PageLayout, monday: date | None, flyer_from, flyer_to):
    headers = []
    for h in lay.role("header"):
        v = fields.parse_validity(h.text, monday or date.today())
        if v and v[0]:
            headers.append((h, v))

    def fn(bbox: fitz.Rect):
        best = None
        for h, v in headers:
            if h.bbox.y0 > bbox.y0 + 5:
                continue
            overlap = min(h.bbox.x1, bbox.x1) - max(h.bbox.x0, bbox.x0)
            score = (0 if overlap > -40 else 1, bbox.y0 - h.bbox.y1)
            if best is None or score < best[0]:
                best = (score, v)
        if best is None and headers:
            best = (None, min(headers, key=lambda hv: hv[0].bbox.y0)[1])
        if best is None:
            return flyer_from, flyer_to
        return best[1]

    return fn, headers


_TITLEISH = re.compile(r"[A-Za-zÄÖÜäöüß]{4,}")
_QTY_LABEL = re.compile(
    r"^\s*(?:ca\.\s*)?(?:Ø\s*)?\d[\d.,]*\s*(?:x\s*\d+\s*)?(?:Stück|Stk\.?|cm|mm|m|l|ml|g|kg|er)\b",
    re.IGNORECASE,
)


def _rect_gap(a, b) -> float:
    dx = max(0.0, b.x0 - a.x1, a.x0 - b.x1)
    dy = max(0.0, b.y0 - a.y1, a.y0 - b.y1)
    return (dx * dx + dy * dy) ** 0.5


_STOP = {
    "versch",
    "sorten",
    "stück",
    "gekühlt",
    "lidl",
    "aktion",
    "ca",
    "mit",
    "und",
    "oder",
}


def _stems(text: str) -> set[str]:
    words = re.findall(r"[A-Za-zÄÖÜäöüß]{5,}", text.lower())
    return {w[:7] for w in words if w not in _STOP}


def _ocr_orphan_name(page: fitz.Page, c: tiles.Cluster) -> tuple[str | None, list[str]]:
    p = c.price.bbox
    clip = fitz.Rect(p.x0 - 160, p.y0 - 130, p.x1 + 10, p.y1 + 5) & page.rect
    words = [w for w in ocr_page(page, dpi=300, clip=clip, psm=11) if w.conf >= 60]
    lines = collections.OrderedDict()
    for w in sorted(words, key=lambda w: (w.block, w.par, w.line, w.bbox[0])):
        lines.setdefault((w.block, w.par, w.line), []).append(w)
    texts = [" ".join(x.text for x in ws) for ws in lines.values()]
    good = [
        t
        for t in texts
        if _TITLEISH.search(t) and not re.search(r"UVP|Lidl Plus|%|=|Aktion", t)
    ]
    return (good[0] if good else None), texts


def parse_pdf(
    pdf_path: Path,
    out_dir: Path,
    ocr_pages: set[int] | None = None,
    pages: set[int] | None = None,
    debug_images: bool = True,
    ocr_orphans: bool = False,
    ocr_workers: int | None = None,
) -> dict:
    doc = fitz.open(pdf_path)
    has_tess = tesseract_available()
    monday, flyer_from, flyer_to, date_notes = _flyer_dates(doc, pdf_path.name)
    warnings: list[dict] = [
        {"page": None, "code": "flyer_dates", "message": n} for n in date_notes
    ]
    out_pages = []
    stats = collections.Counter()
    page_stats = []
    debug_dir = out_dir / "debug"
    if debug_images:
        debug_dir.mkdir(parents=True, exist_ok=True)

    # 1) pre-scan: text layout for every page, and which pages need OCR
    selected = [p for p in range(1, doc.page_count + 1) if not pages or p in pages]
    text_layouts = {pno: extract_text_layout(doc[pno - 1], pno) for pno in selected}
    need_ocr = [
        pno
        for pno in selected
        if (ocr_pages and pno in ocr_pages)
        or text_layouts[pno].word_count < MIN_TEXT_WORDS
    ]
    # 2) OCR those pages in parallel. Rendering stays in this thread (PyMuPDF is not
    #    thread-safe); the tesseract subprocesses run in a thread pool (subprocess releases the GIL).
    ocr_words = (
        _ocr_pages_parallel(doc, need_ocr, ocr_workers)
        if (need_ocr and has_tess)
        else {}
    )

    # 3) parse pages in order, exactly as before
    for pno in selected:
        page = doc[pno - 1]
        lay = text_layouts[pno]
        method = "text"
        forced = bool(ocr_pages and pno in ocr_pages)
        if forced or lay.word_count < MIN_TEXT_WORDS:
            if has_tess:
                lay = extract_ocr_layout(page, pno, ocr_words[pno])
                method = "ocr"
                if not forced:
                    warnings.append(
                        {
                            "page": pno,
                            "code": "ocr_page",
                            "message": f"only {lay.word_count} text-layer words; page parsed with OCR",
                        }
                    )
            else:
                warnings.append(
                    {
                        "page": pno,
                        "code": "no_text_no_ocr",
                        "message": "page has no usable text layer and tesseract is not installed",
                    }
                )

        fmap = tiles.footnote_map(lay)
        plus_letters = tiles.lidl_plus_markers(fmap)
        validity_fn, headers = _page_validity_fn(lay, monday, flyer_from, flyer_to)
        blocks = tiles.build_name_blocks(lay)
        used_desc = {id(d) for b in blocks for d in b.descs}
        clusters = tiles.build_clusters(lay, used_desc)
        pairs, orphans, unpaired = tiles.pair(blocks, clusters)

        prods = []
        records = []  # (product dict, block, cluster) for debug drawing
        for block, c, cost in pairs:
            prods.append((c.price.bbox.y0, c.price.bbox.x0, block, c, cost, None))
        for c in orphans:
            name = None
            # 1) labelled variant far from its name block: match by shared word stem
            if c.variant_label is not None:
                stems = _stems(c.variant_label.text)
                match = [b for b in blocks if stems & _stems(" ".join(b.title_lines))]
                if not match and _QTY_LABEL.match(c.variant_label.text):
                    # "16 Stück" next to "4 Stück": join the nearby block whose price also has a label
                    # ... or the block of a price stacked in the same column right next to this one
                    same_col = [
                        t[2]
                        for t in prods
                        if t[2] is not None
                        and abs(t[3].price.bbox.x0 - c.price.bbox.x0) < 15
                        and abs(t[3].price.bbox.y0 - c.price.bbox.y0) < 120
                    ]
                    labelled = [
                        t[2]
                        for t in prods
                        if t[2] is not None and t[3].variant_label is not None
                    ]
                    near = [
                        b
                        for b in labelled + same_col
                        if _rect_gap(b.bbox, c.price.bbox) <= 250
                    ]
                    match = sorted(near, key=lambda b: _rect_gap(b.bbox, c.price.bbox))[
                        :1
                    ]
                if match:
                    b = min(match, key=lambda b: abs(b.bbox.y0 - c.price.bbox.y0))
                    c.is_variant = True
                    for t in prods:
                        if t[2] is b:
                            t[3].is_variant = True
                    prods.append((c.price.bbox.y0, c.price.bbox.x0, b, c, 100.0, None))
                    if b in unpaired:
                        unpaired.remove(b)
                    stats["orphan_matched_by_label"] += 1
                    continue
                # 2) the label itself is the only printed name (text layer, not invented)
                if _TITLEISH.search(c.variant_label.text) and not _QTY_LABEL.match(
                    c.variant_label.text
                ):
                    lbl = c.variant_label
                    c.variant_label = None
                    prods.append(
                        (
                            c.price.bbox.y0,
                            c.price.bbox.x0,
                            None,
                            c,
                            0.0,
                            (None, lbl.text, "text"),
                        )
                    )
                    c.members.append(lbl)
                    stats["orphan_named_by_label"] += 1
                    continue
            if ocr_orphans and has_tess and method == "text":
                name, raw = _ocr_orphan_name(page, c)
            if name:
                prods.append(
                    (
                        c.price.bbox.y0,
                        c.price.bbox.x0,
                        None,
                        c,
                        0.0,
                        (None, name, "ocr"),
                    )
                )
                stats["orphan_ocr_named"] += 1
            else:
                warnings.append(
                    {
                        "page": pno,
                        "code": "price_without_name",
                        "message": f"price {c.price.text!r} has no readable product name; not emitted as product",
                        "bbox": [round(v, 1) for v in c.bbox],
                    }
                )
                records.append((None, None, c))
                stats["orphan_dropped_with_warning"] += 1
        # stable ids: reading order (columns are irregular, so sort by row band then x)
        prods.sort(key=lambda t: (round(t[0] / 40), t[1]))
        page_products = []
        for idx, (_, _, block, c, cost, override) in enumerate(prods, 1):
            pid = f"p{pno:02d}-t{idx:02d}"
            d = tiles.assemble(
                lay,
                block,
                c,
                cost,
                fmap,
                plus_letters,
                validity_fn,
                warnings,
                pid,
                name_override=override,
            )
            if override is not None and override[2] == "ocr":
                warnings.append(
                    {
                        "page": pno,
                        "id": pid,
                        "code": "name_from_ocr",
                        "message": f"name {d['name']!r} read by OCR near the price; verify",
                    }
                )
            if method == "ocr":
                d["extraction_method"] = "ocr"
            if not d["name"]:
                warnings.append(
                    {
                        "page": pno,
                        "id": pid,
                        "code": "missing_name",
                        "message": f"price {d['price']} found but no readable name; check the debug image",
                    }
                )
            page_products.append(d)
            records.append((d, block, c))
        page_products = _merge_price_variants(page_products, records, pno)
        for b in unpaired:
            looks_like_product = bool(
                fields.parse_package_size(b.desc_text)
                or fields.parse_unit_price(b.desc_text)
            )
            if looks_like_product:
                warnings.append(
                    {
                        "page": pno,
                        "code": "name_without_price",
                        "message": f"product text {' '.join(b.title_lines)!r} has no price nearby",
                        "bbox": [round(v, 1) for v in b.bbox],
                    }
                )
            records.append((None, b, None))

        out_pages.append(
            {"page": pno, "extraction_method": method, "products": page_products}
        )
        n_price = sum(1 for p in page_products if p["price"] is not None)
        page_stats.append(
            {
                "page": pno,
                "method": method,
                "text_layer_words": lay.word_count if method == "text" else None,
                "price_anchors": len(clusters),
                "name_blocks": len(blocks),
                "products": len(page_products),
                "with_price": n_price,
                "orphan_prices": len(orphans),
                "unpaired_name_blocks": len(unpaired),
                "unpaired_product_like": sum(
                    1
                    for b in unpaired
                    if fields.parse_package_size(b.desc_text)
                    or fields.parse_unit_price(b.desc_text)
                ),
                "headers": [h.text for h, _ in headers],
                "lidl_plus_footnote_letters": sorted(plus_letters),
            }
        )
        if debug_images:
            draw_debug(page, records, debug_dir / f"page-{pno:02d}.png", method)

    # flyer title from page 1 + footer code
    footer = doc[0].get_text(
        "text",
        clip=fitz.Rect(
            0, doc[0].rect.height - 25, doc[0].rect.width, doc[0].rect.height
        ),
    )
    code = re.search(
        r"([A-Z]{2,4})\s*[–-]\s*(\d{2}/\d{4})",
        footer + " " + doc[min(6, doc.page_count - 1)].get_text(),
    )
    title = "Lidl Aktionsprospekt"
    if flyer_from and flyer_to:
        title += f" {flyer_from:%d.%m.}–{flyer_to:%d.%m.%Y}"
    if code:
        title += f" (KW {code.group(2)})"

    all_products = [p for pg in out_pages for p in pg["products"]]
    _cross_checks(all_products, warnings)

    result = {
        "retailer": "Lidl",
        "flyer_title": title,
        "valid_from": flyer_from.isoformat() if flyer_from else None,
        "valid_to": flyer_to.isoformat() if flyer_to else None,
        "source_pdf": pdf_path.name,
        "source_sha256": hashlib.sha256(pdf_path.read_bytes()).hexdigest(),
        "page_count": doc.page_count,
        "parsed_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "parser_version": "0.2.0",
        "pages": out_pages,
        "warnings": warnings,
    }
    result["_stats"] = {"pages": page_stats, "counters": dict(stats)}
    return result


_VARIANT_KEYS = (
    "price",
    "old_price",
    "old_price_type",
    "discount_percent",
    "unit_price",
    "package_size",
    "lidl_plus_required",
    "price_without_lidl_plus",
    "bbox",
)


def _merge_price_variants(products: list[dict], records: list, pno: int) -> list[dict]:
    """Prices that share one name block (each with a printed variant label) become one product
    with a `variants` list. The product's price is the cheapest variant ("ab" price)."""
    groups: dict = {}
    out: list[dict] = []
    for p in products:
        key = p.get("_block") if p.get("_is_variant") else None
        if key is None:
            out.append(p)
            continue
        if key in groups:
            groups[key].append(p)
        else:
            groups[key] = [p]
            out.append(p)  # placeholder: first variant keeps its position and id
    for members in groups.values():
        base = members[0]
        variants = [
            dict(
                {"kind": "price", "label": m["_variant_label"], "id": m["id"]},
                **{k: m[k] for k in _VARIANT_KEYS},
            )
            for m in members
        ]
        for v, m in zip(variants, members):
            v["bbox"] = m["_cluster_bbox"]  # the variant's own price area
        cheapest = min(members, key=lambda m: (m["price"] is None, m["price"] or 0))
        merged = dict(base)
        for k in (
            "price",
            "old_price",
            "old_price_type",
            "discount_percent",
            "unit_price",
            "price_without_lidl_plus",
        ):
            merged[k] = cheapest[k]
        merged["package_size"] = cheapest["package_size"]
        merged["lidl_plus_required"] = any(m["lidl_plus_required"] for m in members)
        merged["variants"] = variants
        merged["confidence"] = min(m["confidence"] for m in members)
        x0 = min(m["bbox"][0] for m in members)
        y0 = min(m["bbox"][1] for m in members)
        x1 = max(m["bbox"][2] for m in members)
        y1 = max(m["bbox"][3] for m in members)
        merged["bbox"] = [x0, y0, x1, y1]
        if len(members) > 1:
            merged["notes"] = list(merged["notes"]) + [
                f"{len(members)} Varianten; Preis = günstigste Variante"
            ]
        out[out.index(base)] = merged
        for r_i, r in enumerate(records):
            if r[0] is base:
                records[r_i] = (merged, r[1], r[2])
    # the merged product keeps the id of its first tile; each variant records its own tile id
    # (ids may therefore skip numbers, but they never change meaning between runs)
    for p in out:
        p.pop("_variant_label", None)
        p.pop("_block", None)
        p.pop("_cluster_bbox", None)
        p.pop("_is_variant", None)
        for v in p["variants"]:
            if "id" in v:
                v["tile"] = v.pop("id")
    return out


def _ocr_pages_parallel(
    doc: fitz.Document, pnos: list[int], workers: int | None
) -> dict[int, list]:
    workers = max(1, min(workers or os.cpu_count() or 1, len(pnos)))
    results: dict[int, list] = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {}
        for (
            pno
        ) in pnos:  # render one page, hand it to the pool, render the next meanwhile
            rendered = render_for_ocr(doc[pno - 1], dpi=300)
            futures[
                pool.submit(run_tesseract, rendered, psm=11, single_thread=workers > 1)
            ] = pno
        for fut in as_completed(futures):
            results[futures[fut]] = fut.result()
    return results


def _cross_checks(products: list[dict], warnings: list[dict]) -> None:
    ids = collections.Counter(p["id"] for p in products)
    for pid, n in ids.items():
        if n > 1:
            warnings.append(
                {
                    "page": None,
                    "id": pid,
                    "code": "duplicate_id",
                    "message": f"id used {n} times",
                }
            )
    # same name+price twice on the SAME page = probably a double read
    seen = {}
    for p in products:
        page = int(p["id"][1:3])
        key = (page, (p["name"] or "").lower(), p["price"], p["bbox"][0] // 5)
        if key in seen:
            warnings.append(
                {
                    "page": page,
                    "id": p["id"],
                    "code": "possible_duplicate",
                    "message": f"same name and price as {seen[key]}",
                }
            )
        else:
            seen[key] = p["id"]


# --- debug images --------------------------------------------------------------------


def draw_debug(
    page: fitz.Page, records, path: Path, method: str, dpi: int = 100
) -> None:
    s = dpi / 72
    pix = page.get_pixmap(dpi=dpi)
    im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    im = Image.blend(im, Image.new("RGB", im.size, (255, 255, 255)), 0.35)
    d = ImageDraw.Draw(im)
    try:
        font = ImageFont.truetype("DejaVuSans-Bold.ttf", 11)
    except OSError:
        font = ImageFont.load_default()

    def rect(r, color, width=2):
        d.rectangle(
            [r[0] * s, r[1] * s, r[2] * s, r[3] * s], outline=color, width=width
        )

    for prod, block, c in records:
        if prod is not None:
            color = (
                (0, 160, 0) if prod["extraction_method"] == "text" else (150, 0, 200)
            )
            rect(prod["bbox"], color, 3)
            if block is not None:
                rect(block.bbox, (0, 90, 255), 1)
            rect(c.price.bbox, (255, 140, 0), 1)
            label = f"{prod['id'][4:]} {prod['price']}" + (
                " LP" if prod["lidl_plus_required"] else ""
            )
            x, y = prod["bbox"][0] * s + 2, prod["bbox"][1] * s + 1
            tb = d.textbbox((x, y), label, font=font)
            d.rectangle(tb, fill=color)
            d.text((x, y), label, fill=(255, 255, 255), font=font)
        elif c is not None:
            rect(c.bbox, (230, 0, 0), 3)
            d.text(
                (c.bbox[0] * s, c.bbox[1] * s - 12),
                "NO NAME",
                fill=(230, 0, 0),
                font=font,
            )
        elif block is not None:
            rect(block.bbox, (255, 0, 200), 1)
    d.text(
        (6, 4),
        f"page {page.number + 1} | method={method} | green=text tile, purple=OCR, "
        f"red=price w/o name, pink=text w/o price",
        fill=(0, 0, 0),
        font=font,
    )
    im.save(path, optimize=True)
