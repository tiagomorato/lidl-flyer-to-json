#!/usr/bin/env python3
"""Parse a Lidl Prospekt PDF into JSON.

usage:
  python3 -I parse_prospekt.py <prospekt.pdf | https-URL> --out <output-dir> [--download-dir DIR] [--pages 1-10] [--ocr-pages 17,23]
                               [--no-debug] [--orphan-ocr]
"""

import argparse
import hashlib
import json
import sys
from pathlib import Path

# run with `python3 -I` (isolated): add only this code directory, never the PDF's directory
sys.path.insert(0, str(Path(__file__).resolve().parent))

from lidl_parser.download import DEFAULT_ALLOWED_HOSTS, DownloadError, download_pdf
from lidl_parser.parser import parse_pdf
from lidl_parser.report import write_quality_report


def _pages(spec: str | None) -> set[int] | None:
    if not spec:
        return None
    out: set[int] = set()
    for part in spec.split(","):
        if "-" in part:
            a, b = part.split("-")
            out.update(range(int(a), int(b) + 1))
        elif part:
            out.add(int(part))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("source", help="path to a PDF, or an https URL of a Lidl flyer PDF")
    ap.add_argument(
        "--download-dir",
        type=Path,
        default=Path(__file__).resolve().parent / "input",
        help="where downloaded PDFs are stored, one sub-folder per file (default input)",
    )
    ap.add_argument(
        "--allow-any-host",
        action="store_true",
        help="allow URLs outside assets.leaflets.schwarz / lidl.de",
    )
    ap.add_argument(
        "--out",
        type=Path,
        default=Path(__file__).resolve().parent / "output",
        help="output directory (created, default output)",
    )
    ap.add_argument("--pages", help="only these pages, e.g. 1-5,17")
    ap.add_argument(
        "--ocr-pages", help="force OCR on these pages (to test/compare the OCR path)"
    )
    ap.add_argument(
        "--ocr-workers",
        type=int,
        default=None,
        help="parallel tesseract processes for OCR pages (default: number of CPU cores)",
    )
    ap.add_argument("--no-debug", action="store_true", help="skip debug images")
    ap.add_argument(
        "--orphan-ocr",
        action="store_true",
        help="experimental: OCR the image area next to a price that has no name in the text layer",
    )
    a = ap.parse_args()

    download_meta = None
    if a.source.lower().startswith(("http://", "https://")):
        try:
            pdf, download_meta = download_pdf(
                a.source,
                a.download_dir.expanduser(),
                None if a.allow_any_host else DEFAULT_ALLOWED_HOSTS,
            )
        except DownloadError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
        print(f"downloaded {download_meta['bytes']} bytes to {pdf}")
    else:
        pdf = Path(a.source)
    pdf = pdf.resolve()
    if not pdf.is_file() or pdf.read_bytes()[:5] != b"%PDF-":
        print(f"not a PDF: {pdf}", file=sys.stderr)
        return 2
    digest = (
        download_meta["sha256"]
        if download_meta
        else hashlib.sha256(pdf.read_bytes()).hexdigest()
    )
    out_dir = a.out / digest[:16]
    out_dir.mkdir(parents=True, exist_ok=True)
    result = parse_pdf(
        pdf,
        out_dir,
        ocr_pages=_pages(a.ocr_pages),
        pages=_pages(a.pages),
        debug_images=not a.no_debug,
        ocr_orphans=a.orphan_ocr,
        ocr_workers=a.ocr_workers,
    )
    stats = result.pop("_stats")
    result["source_url"] = download_meta["url"] if download_meta else None
    json_path = out_dir / (pdf.stem + ".json")
    json_path.write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    report = write_quality_report(result, stats, out_dir)
    print(f"wrote {json_path}")
    print(f"wrote {report}")
    n = sum(len(p["products"]) for p in result["pages"])
    print(f"{n} products, {len(result['warnings'])} warnings")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
