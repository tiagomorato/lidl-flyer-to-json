"""Compare an OCR-forced run against the text-layer run for the same pages.

usage: python3 -I tools/compare_ocr.py <text-run.json> <ocr-run.json>
Matches products by page and nearest price box; prints accuracy per field.
"""

import json
import sys

text = json.load(open(sys.argv[1]))
ocr = json.load(open(sys.argv[2]))
T = {p["page"]: p["products"] for p in text["pages"]}
rows = {
    "reference_offers": 0,
    "ocr_products": 0,
    "matched": 0,
    "price_equal": 0,
    "name_present": 0,
    "name_equal_or_contained": 0,
    "lidl_plus_equal": 0,
}
for pg in ocr["pages"]:
    ref = T.get(pg["page"], [])
    rows["reference_offers"] += len(ref)
    rows["ocr_products"] += len(pg["products"])
    for o in pg["products"]:
        ox, oy = o["bbox"][2], o["bbox"][3]
        best = min(
            ref,
            key=lambda r: abs(r["bbox"][2] - ox) + abs(r["bbox"][3] - oy),
            default=None,
        )
        if best is None or abs(best["bbox"][3] - oy) > 40:
            continue
        rows["matched"] += 1
        rows["price_equal"] += o["price"] == best["price"]
        rows["lidl_plus_equal"] += o["lidl_plus_required"] == best["lidl_plus_required"]
        if o["name"]:
            rows["name_present"] += 1
            a, b = o["name"].lower(), (best["name"] or "").lower()
            rows["name_equal_or_contained"] += a in b or b in a
print(json.dumps(rows, indent=1))
