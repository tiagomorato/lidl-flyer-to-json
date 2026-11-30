"""Per-page inventory of a flyer PDF: text layer, prices in text, vector drawings, images."""

import re
import sys

import fitz

PRICE = re.compile(r"^\d{1,3}[.,]\d{2}\*?$")
doc = fitz.open(sys.argv[1])
rows = []
for i, page in enumerate(doc, 1):
    words = page.get_text("words")
    prices = [w[4] for w in words if PRICE.match(w[4])]
    dr = page.get_drawings()
    rects = [d for d in dr if d["rect"].width > 60 and d["rect"].height > 60]
    fills = [d for d in dr if d.get("fill") is not None]
    imgs = page.get_images(full=True)
    rows.append(
        dict(
            page=i,
            words=len(words),
            prices=len(prices),
            drawings=len(dr),
            big_rects=len(rects),
            fills=len(fills),
            images=len(imgs),
            sample=" ".join(w[4] for w in words[:12])[:80],
        )
    )
for r in rows:
    print(
        "{page:3} w={words:4} pr={prices:3} dr={drawings:6} big={big_rects:4} img={images:3} | {sample}".format(
            **r
        )
    )
