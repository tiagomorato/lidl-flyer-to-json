# Design and usage details

Turns a Lidl Aktionsprospekt PDF into one JSON file listing every offer, plus a quality report
and one debug image per page with the detected tiles drawn on it.

Python 3.11+, PyMuPDF, Pillow. Tesseract (with German data) is only needed for the OCR fallback.

```bash
uv sync                                   # installs deps from pyproject.toml + uv.lock (incl. pytest)
sudo apt-get install tesseract-ocr tesseract-ocr-deu     # optional, OCR fallback

# keep the untrusted PDF in its own folder; pass paths as arguments
uv run python -I parse_prospekt.py input/Aktionsprospekt-30-11-2026-05-12-2026-01.pdf --out output

# or straight from a URL (https, assets.leaflets.schwarz or lidl.de unless --allow-any-host);
# the PDF is saved to input/<sha256-prefix>/ with a download.json, checked for %PDF-, then parsed
uv run python -I parse_prospekt.py "https://assets.leaflets.schwarz/leaflets/pdfs/<id>/Aktionsprospekt-07-12-2026-12-12-2026-00.pdf" --out output

# options
#   --download-dir DIR   where downloaded PDFs go, in <DIR>/<sha256-prefix>/ (default input/)
#   --out DIR            where results go, in <DIR>/<sha256-prefix>/ (default output/)
#   --pages 15-20,62     only these pages
#   --ocr-pages 17,19    force the OCR path on these pages (to test it against the text path)
#   --no-debug           skip debug images - it speeds up the processsing time by ~93%
#   --orphan-ocr         experimental: OCR the picture next to a price that has no name in the text layer

uv run python -I -m pytest -q tests                             # unit tests (no PDF needed)
LIDL_TEST_PDF=~/prospekte/Aktionsprospekt-...pdf uv run python -I -m pytest -q tests   # + real-page checks
```

`-I` (isolated mode) keeps Python from importing anything from the current folder or from the
PDF's folder. The entry script adds only its own folder to the import path.

## Output

Everything goes into a folder named after the first 16 hex characters of the PDF's SHA-256, so the
same PDF gets the same folder in `input/` and `output/`:

`<output>/<sha256-prefix>/<pdf-name>.json`, `<output>/<sha256-prefix>/quality-report.md|json`,
`<output>/<sha256-prefix>/debug/page-NN.png`.

For a URL the hash is the one computed during the download; for a local PDF it is computed by
`parse_prospekt.py` before parsing.

The JSON follows the requested structure. Extra fields are additive:

| field                                           | meaning                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| ----------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `old_price_type`                                | `UVP`, `Streichpreis` (struck-through earlier price), `Normalpreis` (price without Lidl Plus), `letzter Preis lidl.de`                                                                                                                                                                                                                                                                                                                                                       |
| `price_without_lidl_plus`                       | Lidl Plus tiles that print a second, regular promo price (e.g. Milka 2.99 with app, 3.29 without)                                                                                                                                                                                                                                                                                                                                                                            |
| `valid_from` / `valid_to`                       | per product: from the page header ("Ab Mo. 30.11. bis Sa. 5.12."), the nearest header above the tile on split pages, or a tile note ("Gültig vom 3.12.–9.12."). `valid_to` is `null` when only a start date is printed ("Ab Do. 3.12.", i.e. while stocks last).                                                                                                                                                                                                             |
| `description`                                   | the small description lines under the name, as printed                                                                                                                                                                                                                                                                                                                                                                                                                       |
| `price_label`                                   | "Aktion", "1 kg", ... when printed above the price                                                                                                                                                                                                                                                                                                                                                                                                                           |
| `notes`                                         | e.g. "Preis gilt für z.B. 299 g", "Preis je kg"                                                                                                                                                                                                                                                                                                                                                                                                                              |
| `variants`                                      | list, empty for most products. `kind: "price"`: several prices under one name, each with its printed label ("ca. Ø 24 cm"), `price`, `old_price`, `discount_percent`, `tile` id and `bbox`; the product's own `price` is then the cheapest variant. `kind: "package"`: one price for several pack sizes ("Je 400/420 g" + "1 kg = 11.10/10.57"), split only when price ÷ weight reproduces every printed unit price; otherwise only the printed `unit_price` string is kept. |
| `source_url`                                    | the URL when the PDF was downloaded by the parser, else `null`                                                                                                                                                                                                                                                                                                                                                                                                               |
| `source_sha256`, `page_count`, `parser_version` | provenance                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |

`warnings` is a list of objects `{page, id?, code, message, bbox?}`. Codes:
`price_without_name` (a price that could not be tied to a name; never emitted as a product),
`name_without_price`, `missing_name`, `field_check` (e.g. discount does not match the prices),
`name_from_ocr`, `ocr_page`, `no_text_no_ocr`, `possible_duplicate`, `flyer_dates`.

## How it works

1. **Layout** (`layout.py`). PyMuPDF spans with font name, size and position. The fonts tell the
   roles apart: `LidlFontPrice-*` large = headline price, `LidlFontCondPro-Bold` ~10 pt = name,
   `LidlFontCondPro-Book/Regular` 6.5–9 pt = description, the rest = labels around the price.
2. **Tiles** (`tiles.py`). The flyer does not draw tile borders, so tiles are rebuilt from anchors:
   every headline price is one offer, every left-aligned stack of name + description lines is one
   name block, and labels near a price (discount, UVP, old price, "Mit Lidl Plus", footnote marker,
   rotated kg-Preis / unit price, "z.B. 299 g") form its price cluster. Names and prices are paired
   by distance with a strong preference for "name left of or above the price". One name block can
   carry several prices only when each price has a printed variant label ("ca. Ø 24 cm").
   A smaller price stacked right above a bigger one is the non-app price of a Lidl Plus tile.
3. **Fields** (`fields.py`, pure functions, unit tested): prices (`1.99`, `1,99`, `14. 99*`,
   `139.-`), discounts, unit prices (`1 kg = 4.98`, `kg-Preis = 14.99`, multi-variant
   `1 kg = 11.10/10.57`), package sizes (`Je 500 g`, `Ca. 1,9–2,1 kg`, `Je 8x 125 g`), validity
   phrases, and the flyer week from the footer code (`LHZ – 49/2026`), which also resolves the year.
   Lidl Plus is detected from "Mit Lidl Plus" and from the footnote letter that the page footer
   defines as "Angebot ausschließlich für Nutzer der Lidl Plus App" (it is `d)` in this flyer, but
   it is read per page, not hard-coded).
4. **OCR fallback** (`ocr.py`): pages with fewer than 25 text-layer words are rendered at 300 dpi
   and OCR'd with tesseract (German, sparse text). The image is pre-processed (darker of red and
   green channel) because prices are yellow on red or blue. OCR products get
   `extraction_method: "ocr"` and confidence ≤ 0.55.
5. **Output and checks** (`parser.py`, `report.py`): stable ids `pNN-tMM` in reading order,
   duplicate checks, per-page counts, debug images.

Debug image colours: green = product tile (text layer), purple = OCR product, blue = name block,
orange = price, red = price without a name, pink = product-like text without a price.

## Tools

- `tools/inspect_pdf.py <pdf>`: per-page inventory (text-layer words, prices, vector drawings, images).
- `tools/verify_text_layer.py <pdf> <out.json>`: OCRs every page and lists visible words that are not
  in the text layer. Use this first on a new flyer to see whether the vector-path problem is back.
- `tools/compare_ocr.py <text-run.json> <ocr-run.json>`: accuracy of the OCR path against the text path.

## Known limits

See [OPEN_QUESTIONS.md](OPEN_QUESTIONS.md).
