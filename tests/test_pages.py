"""Tile-level regression checks on real flyer pages.

Needs the test PDF; set LIDL_TEST_PDF=/path/to/Aktionsprospekt-30-11-2026-05-12-2026-01.pdf
Expected values were read off the rendered pages by hand.
"""

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

PDF = os.environ.get("LIDL_TEST_PDF")
pytestmark = pytest.mark.skipif(
    not PDF or not Path(PDF).is_file(), reason="LIDL_TEST_PDF not set"
)


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    from lidl_parser.parser import parse_pdf

    out = tmp_path_factory.mktemp("out")
    r = parse_pdf(Path(PDF), out, pages={15, 17, 45, 62}, debug_images=False)
    return {p["page"]: p["products"] for p in r["pages"]}


def find(products, name_part, price):
    hits = [
        p for p in products if name_part in (p["name"] or "") and p["price"] == price
    ]
    assert len(hits) == 1, (
        f"{name_part} {price}: {[(p['name'], p['price']) for p in products]}"
    )
    return hits[0]


def test_page_counts(result):
    # visual count of offers per page; size variants under one name count as one product
    assert len(result[15]) == 9
    assert len(result[17]) == 12
    assert len(result[45]) == 6  # 8 price tiles, two products with 2 size variants each
    assert len(result[62]) == 6  # 7 price tiles, one product with 2 variants
    tiles45 = sum(
        max(1, sum(v["kind"] == "price" for v in p["variants"])) for p in result[45]
    )
    assert tiles45 == 8  # no price tile lost when merging


def test_meat_page(result):
    p = find(result[15], "Hähnchen-Brustfilets", 4.99)
    assert (
        p["brand"] == "METZGERFRISCH"
        and p["package_size"] == "600 g"
        and p["unit_price"] == "1 kg = 8.32"
    )
    ente = find(result[15], "junge Ente", 5.59)
    assert (
        ente["lidl_plus_required"]
        and ente["old_price"] == 6.99
        and ente["discount_percent"] == 20
    )
    assert (
        ente["unit_price"] == "1 kg = 5.59"
    )  # rotated "kg-Preis" label next to the price


def test_lidl_plus_with_two_prices(result):
    milka = find(result[17], "Tafelschokolade", 2.99)
    assert (
        len(milka["variants"]) == 4
        and milka["variants"][0]["unit_price"] == "1 kg = 11.96"
    )
    assert milka["lidl_plus_required"] and milka["price_without_lidl_plus"] == 3.29
    assert milka["old_price"] == 4.99 and milka["old_price_type"] == "UVP"
    assert milka["unit_price"] == "1 kg = 11.96/10.87/10.83/9.97"


def test_plain_uvp_offer(result):
    p = find(result[17], "Zarte Filets vom Hering", 1.11)
    assert (
        p["brand"] == "APPEL" and p["old_price"] == 1.99 and p["discount_percent"] == 44
    )
    assert not p["lidl_plus_required"]


def test_size_variants(result):
    p = find(result[45], "Edelstahl-Antihaft-Pfanne", 24.99)  # price = cheapest variant
    v = {x["label"]: x for x in p["variants"]}
    assert set(v) == {"ca. Ø 24 cm", "ca. Ø 28 cm"}
    assert (v["ca. Ø 24 cm"]["price"], v["ca. Ø 24 cm"]["old_price"]) == (24.99, 62.99)
    assert (v["ca. Ø 28 cm"]["price"], v["ca. Ø 28 cm"]["old_price"]) == (29.99, 72.99)
    assert all(x["kind"] == "price" for x in p["variants"])


def test_package_variants_from_unit_prices(result):
    torte = find(result[17], "Torte", 4.44)  # "Je 400/420 g", "1 kg = 11.10/10.57"
    assert [(x["package_size"], x["unit_price"]) for x in torte["variants"]] == [
        ("400 g", "1 kg = 11.10"),
        ("420 g", "1 kg = 10.57"),
    ]
    assert torte["unit_price"] == "1 kg = 11.10/10.57"  # printed text is kept


def test_tile_validity_override(result):
    p = find(result[62], "Wärmeunterbett", 14.99)
    assert (p["valid_from"], p["valid_to"]) == ("2026-12-03", "2026-12-09")
