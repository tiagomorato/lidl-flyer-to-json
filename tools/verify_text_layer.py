"""Check how much visible text is missing from the PDF text layer.

OCRs every rendered page and counts OCR words that do not overlap any
text-layer word. A high share means text is drawn as vector paths or baked
into images, so the parser needs OCR for that page.

usage: python3 -I tools/verify_text_layer.py <pdf> <out.json> [first-last]
"""

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pymupdf as fitz

from lidl_parser.ocr import ocr_page

pdf, out = sys.argv[1], sys.argv[2]
doc = fitz.open(pdf)
rng = range(1, doc.page_count + 1)
if len(sys.argv) > 3:
    a, b = sys.argv[3].split("-")
    rng = range(int(a), int(b) + 1)

WORDY = re.compile(r"[A-Za-zÄÖÜäöüß0-9]{3,}")
report = []
for pno in rng:
    page = doc[pno - 1]
    tl = [fitz.Rect(w[:4]) + (-2, -2, 2, 2) for w in page.get_text("words")]
    ocr = [w for w in ocr_page(page, dpi=200) if w.conf >= 70 and WORDY.search(w.text)]
    missing = []
    for w in ocr:
        c = fitz.Rect(w.bbox)
        cx, cy = (c.x0 + c.x1) / 2, (c.y0 + c.y1) / 2
        if not any(r.contains(fitz.Point(cx, cy)) for r in tl):
            missing.append(
                {"text": w.text, "bbox": [round(v, 1) for v in w.bbox], "conf": w.conf}
            )
    row = {
        "page": pno,
        "text_layer_words": len(tl),
        "ocr_words": len(ocr),
        "ocr_words_not_in_text_layer": len(missing),
        "share_missing": round(len(missing) / len(ocr), 3) if ocr else None,
        "missing_samples": missing[:40],
    }
    report.append(row)
    print(
        pno,
        row["text_layer_words"],
        row["ocr_words"],
        row["ocr_words_not_in_text_layer"],
        " ".join(m["text"] for m in missing[:12]),
        flush=True,
    )
Path(out).write_text(json.dumps(report, ensure_ascii=False, indent=1))
