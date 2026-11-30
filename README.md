# Lidl Promotional Flyers to JSON

**Goal:** turn every weekly Lidl Prospekt (promotional flyer PDF) into a structured JSON list of _all_ offers.

**How**: It reads the PDF text layer with font-aware layout analysis (one headline price = one tile),
falls back to OCR for pages without text, never invents data, and accounts for every price it
finds (product or warning). On the 30.11.–05.12.2026 flyer: 78 pages, 415 products, 2 warnings.

## Quick start

```bash
git clone https://github.com/tiagomorato/lidl-flyer-to-json.git
cd lidl-flyer-to-json
uv sync                                                       # Python ≥ 3.11 (.python-version pins 3.14), PyMuPDF, Pillow
uv run python -I parse_prospekt.py flyer.pdf                  # Local PDF
uv run python -I parse_prospekt.py "https://assets.leaflets.schwarz/leaflets/pdfs/<id>/Aktionsprospekt-....pdf"   # Download the flyer
uv run python -I -m pytest -q tests                           # LIDL_TEST_PDF=flyer.pdf adds real-page checks
```

## Output

`output/<sha256-prefix>/<flyer>.json` · `output/<sha256-prefix>/quality-report.md` · `output/<sha256-prefix>/debug/page-NN.png` (detected tiles drawn on each page). The folder name is the first 16 hex characters of the PDF's SHA-256; downloads go to `input/<sha256-prefix>/`.

```json
{
  "retailer": "Lidl",
  "valid_from": "2026-11-30",
  "valid_to": "2026-12-05",
  "pages": [
    {
      "page": 17,
      "products": [
        {
          "id": "p17-t01",
          "brand": "MILKA/DAIM/ALMONDY",
          "name": "Torte",
          "package_size": "400/420 g",
          "price": 4.44,
          "old_price": null,
          "unit_price": "1 kg = 11.10/10.57",
          "lidl_plus_required": false,
          "variants": [
            {
              "kind": "package",
              "package_size": "400 g",
              "unit_price": "1 kg = 11.10"
            },
            "..."
          ],
          "bbox": [14.2, 150.7, 147.3, 220.4],
          "extraction_method": "text",
          "confidence": 0.95
        }
      ]
    }
  ],
  "warnings": [{ "page": 71, "code": "price_without_name", "message": "..." }]
}
```

## Known limits

- Tuned on one flyer layout. Check the debug images when Lidl changes its layout.
- OCR fallback is rough (21 of 23 OCR prices right, names often missing). OCR results are capped at confidence 0.55.
- `category_hint` is a keyword guess. Brands printed only on the pack are `null`.
- Flyer discovery (finding this week's PDF link) is not built in yet. Pass a PDF or a link.

More:

- [design and field reference](docs/DESIGN.md)
- [risks and open questions](docs/OPEN_QUESTIONS.md)

## License

[MIT](LICENSE). Not affiliated with Lidl. Flyer content belongs to its owners. Respect Lidl's terms when you download flyers.
