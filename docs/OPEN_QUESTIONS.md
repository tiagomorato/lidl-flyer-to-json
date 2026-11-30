# Open questions and risks

## Findings that change the plan

1. **The "vector text since October" assumption does not hold for this file.** All 78 pages have a
   real, visible text layer (embedded Lidl fonts, fill render mode). I OCR'd every page and compared:
   of 7,519 confident OCR words, 365 (4.9 %) are missing from the text layer. All of them are on
   product photos, packaging or badges ("Nur online", "Haltbare Milch" on a carton). None are prices
   or tile text. Reproduce with `tools/verify_text_layer.py`.
   *Risk:* `pdfinfo` shows `Producer: pypdf` and a modification date of 27.11., one week after
   creation. So this copy was rewritten after Lidl produced it. A copy downloaded straight from
   `endpoints.leaflets.schwarz` may differ, and the vector-path problem may be real there.
   **Please check a fresh download** with `tools/verify_text_layer.py` before trusting the text path.
2. **No tile borders are drawn.** The vector rectangles are page backgrounds, colour panels and
   image shadows (black/white pairs). Tiles are rebuilt from the font roles instead (one headline
   price = one offer). This works here, but it depends on Lidl keeping its fonts.
3. **The Shoppingtool code has no license.** Ideas only, no code or fixtures copied.
4. Shoppingtool's last measured run (PR #1, 02.–07.11.) produced only 26 candidates from 75 pages.
   This parser finds 424 offers on 78 pages. If the app later merges the two approaches, the
   font-role tile detection should replace the block heuristics.

## Decisions (30.11.2026)

1. Keep everything, including non-food, travel and services. No filtering. (Already the behaviour.)
2. Lidl Plus design stays: `price` is the app price when `lidl_plus_required` is true; the price
   without the app is in `price_without_lidl_plus` or `old_price` (`Normalpreis`).
3. Travel and services are included when a name is printed.
4. Size variants are now **one product with a `variants` list** (done in v0.2).
5. Multi-value unit prices are now matched to the pack sizes in the description and verified by
   arithmetic (done in v0.2). 21 of 22 cases split; the one left ("4x 95/460 ml", a multipack vs.
   a tub) keeps the printed text only.
6. Download from a PDF URL is added (v0.2). Discovery via Lidl's JSON-LD and the leaflets endpoint
   is still open and can be added later.

## Known gaps and risks in the output

- **2 prices are not emitted** (page 21 "9.99 /Monat" streaming offer, page 71 "25.-" travel
  add-on): no product name in the text layer. Kept as `price_without_name` warnings with their
  boxes, so nothing is dropped silently.
- **Brands printed only on the pack** (e.g. "Bergbauern Käse" by Bergader, "Sanella") end up with
  `brand: null` or the brand as the name. No guessing from images.
- **The download step was not tested live**: the development environment could not reach `assets.leaflets.schwarz`.
  It is covered by tests with a fake server (PDF check, folder layout, host and https rules).
- **One variant without a label**: p56-t02 Weihnachtskugeln has variants "16 Stück" 4.99 and an
  unlabelled 3.99 (the flyer prints "4 Stück" on the same line as the price, which is not read yet).
- **Inline extra prices in descriptions** ("Ca. 80 x 80 cm | 37.99", page 10) are not extracted as
  separate offers. They stay in `description`.
- **Wine tiles**: the vintage ("2024") is not part of the name.
- **`package_size` for non-food** is usually just "Stück"/"Set"/"Topf" (as printed after "Je").
  Dimensions like "ca. 32 cm" are deliberately not treated as package size.
- **`category_hint`** is a keyword guess. Treat it as a hint only. It is wrong now and then
  (e.g. a cat-food multipack lands in no category).
- **`old_price_type`**: "Streichpreis" is used for any struck-through price without a UVP label. I
  did not detect the strike line itself.
- **OCR fallback quality** (forced on pages 15, 17, 19, 41, compared with the text path): of 39 real
  offers, OCR produced 23 products. 21 of the 23 prices are correct, and names were found for 15
  (11 match). Good enough as a flag that a page needs a look. Not good enough to trust blindly. That
  is why OCR products are capped at confidence 0.55 and marked `extraction_method: "ocr"`. If Lidl
  really switches to vector text, the next step is a better OCR layout (per-tile crops, price-digit
  model) or a vision model per tile.
- **Layout drift**: thresholds (font sizes, 200 pt pairing limit, 25-word OCR trigger) were tuned on
  one flyer. Run the real-page tests (`LIDL_TEST_PDF=…`) and check the debug images on every new
  flyer layout.
- **Regional flyers**: Shoppingtool hard-codes `region_id=0`. It is unknown whether regions differ.
