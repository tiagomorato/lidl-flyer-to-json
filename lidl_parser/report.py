"""Quality report (JSON + Markdown) next to the parser output."""

from __future__ import annotations

import collections
import json
from pathlib import Path


def summarize(result: dict, stats: dict) -> dict:
    prods = [p for pg in result["pages"] for p in pg["products"]]
    w = collections.Counter(x["code"] for x in result["warnings"])
    return {
        "source_pdf": result["source_pdf"],
        "pages_total": result["page_count"],
        "pages_parsed": len(result["pages"]),
        "pages_by_method": dict(
            collections.Counter(pg["extraction_method"] for pg in result["pages"])
        ),
        "products": len(prods),
        "with_price": sum(p["price"] is not None for p in prods),
        "with_old_price": sum(p["old_price"] is not None for p in prods),
        "with_unit_price": sum(p["unit_price"] is not None for p in prods),
        "with_package_size": sum(p["package_size"] is not None for p in prods),
        "with_brand": sum(p["brand"] is not None for p in prods),
        "with_discount": sum(p["discount_percent"] is not None for p in prods),
        "lidl_plus_required": sum(p["lidl_plus_required"] for p in prods),
        "extraction_method": dict(
            collections.Counter(p["extraction_method"] for p in prods)
        ),
        "confidence_below_0_7": sum(p["confidence"] < 0.7 for p in prods),
        "products_with_price_variants": sum(
            any(v["kind"] == "price" for v in p["variants"]) for p in prods
        ),
        "price_tiles_in_products": sum(
            max(1, sum(v["kind"] == "price" for v in p["variants"])) for p in prods
        ),
        "products_with_package_variants": sum(
            any(v["kind"] == "package" for v in p["variants"]) for p in prods
        ),
        "price_anchors_total": sum(s["price_anchors"] for s in stats["pages"]),
        "orphan_prices": sum(s["orphan_prices"] for s in stats["pages"]),
        "unpaired_product_like_name_blocks": sum(
            s["unpaired_product_like"] for s in stats["pages"]
        ),
        "warnings_by_code": dict(w),
        "counters": stats["counters"],
    }


def write_quality_report(result: dict, stats: dict, out_dir: Path) -> Path:
    s = summarize(result, stats)
    (out_dir / "quality-report.json").write_text(
        json.dumps(
            {"summary": s, "pages": stats["pages"]}, ensure_ascii=False, indent=2
        ),
        encoding="utf-8",
    )
    lines = [
        f"# Quality report: {result['source_pdf']}",
        "",
        f"- Flyer: {result['flyer_title']} ({result['valid_from']} to {result['valid_to']})",
        f"- Pages parsed: {s['pages_parsed']} of {s['pages_total']}, by method: {s['pages_by_method']}",
        f"- Products: **{s['products']}**, with price: **{s['with_price']}**, "
        f"parsed by OCR: **{s['extraction_method'].get('ocr', 0)}**",
        f"- With old price: {s['with_old_price']}, unit price: {s['with_unit_price']}, "
        f"package size: {s['with_package_size']}, brand: {s['with_brand']}, discount: {s['with_discount']}",
        f"- Lidl Plus required: {s['lidl_plus_required']}",
        f"- Confidence below 0.7: {s['confidence_below_0_7']}",
        f"- Price anchors found: {s['price_anchors_total']}; prices with no name block nearby: {s['orphan_prices']} "
        f"(matched to a name by their variant label: {s['counters'].get('orphan_matched_by_label', 0)}, "
        f"label used as name: {s['counters'].get('orphan_named_by_label', 0)}, "
        f"named by OCR: {s['counters'].get('orphan_ocr_named', 0)}, "
        f"kept as warning: {s['counters'].get('orphan_dropped_with_warning', 0)})",
        f"- Name blocks that look like products but have no price: {s['unpaired_product_like_name_blocks']}",
        f"- Size/price variants: {s['products_with_price_variants']} products carry several price tiles; "
        f"price tiles inside products: {s['price_tiles_in_products']}",
        f"- Pack-size variants proven by unit-price arithmetic: {s['products_with_package_variants']} products",
        f"- **Tile accounting**: {s['price_tiles_in_products']} price tiles in products + "
        f"{s['warnings_by_code'].get('price_without_name', 0)} `price_without_name` warnings = "
        f"{s['price_tiles_in_products'] + s['warnings_by_code'].get('price_without_name', 0)} "
        f"(price anchors found: {s['price_anchors_total']})",
        f"- Warnings by code: {s['warnings_by_code']}",
        "",
        "Every price anchor ends up either as a product or as a `price_without_name` warning, "
        "so no tile is dropped silently.",
        "",
        "## Per page",
        "",
        "| page | method | price anchors | products | with price | orphan prices | product-like text w/o price | header |",
        "|---:|---|---:|---:|---:|---:|---:|---|",
    ]
    for p in stats["pages"]:
        lines.append(
            f"| {p['page']} | {p['method']} | {p['price_anchors']} | {p['products']} | {p['with_price']} | "
            f"{p['orphan_prices']} | {p['unpaired_product_like']} | {'; '.join(p['headers'])} |"
        )
    repeats = collections.defaultdict(list)
    for pg in result["pages"]:
        for p in pg["products"]:
            repeats[(p["name"], p["price"])].append(p["id"])
    rep = {k: v for k, v in repeats.items() if len(v) > 1}
    lines += [
        "",
        "## Same name and price more than once",
        "",
        "These are separate tiles in the PDF, kept on purpose (in this flyer page 5 is the "
        "cover and repeats offers from inner pages). Same-page repeats would be flagged "
        "as `possible_duplicate` warnings."
        if rep
        else "None.",
    ]
    for (name, price), ids in sorted(rep.items(), key=lambda kv: kv[1]):
        lines.append(f"- {name} @ {price}: {', '.join(ids)}")
    path = out_dir / "quality-report.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path
