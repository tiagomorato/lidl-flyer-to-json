"""Price, unit-price, package and date parsing. All examples are copied from the test flyer
(Aktionsprospekt 30.11.-05.12.2026), page numbers in the comments."""

import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lidl_parser import fields

MONDAY = date(2026, 11, 30)


@pytest.mark.parametrize(
    "text,expected",
    [
        ("4.99*", 4.99),  # p15 headline price
        ("4.44*", 4.44),  # p17
        ("1,99", 1.99),  # comma variant
        ("14. 99*", 14.99),  # p57, price font puts a space after the dot
        ("39. 99*", 39.99),  # p45
        ("139.-", 139.0),  # p10 whole-euro price
        ("299.- ", 299.0),  # p10 UVP
        ("1999.-", 1999.0),  # p71 travel
        ("0.99*", 0.99),  # p17 Weihenstephan
        ("15.99", 15.99),
    ],
)
def test_parse_price(text, expected):
    assert fields.parse_price(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "-20%",
        "UVP",
        "1 kg = 9.18",
        "5.95€ Versand-",
        "49/2026",
        "",
        None,
        "Ab Mo. 30.11.",
    ],
)
def test_parse_price_rejects_non_prices(text):
    assert fields.parse_price(text) is None


def test_find_prices_in_text():
    assert fields.find_prices("Normalpreis: 4.99; 1 l = 6.65") == [
        4.99,
        6.65,
    ]  # p15 wine
    assert fields.find_prices("Ca. Ø 24 cm, 3,3 l") == []  # p45, not a price


@pytest.mark.parametrize(
    "text,expected",
    [
        ("-20%", 20),
        ("-44%", 44),
        ("–70 %", 70),
        ("Bis zu -33% sparen", None),
        ("UVP", None),
    ],
)
def test_parse_discount(text, expected):
    assert fields.parse_discount(text) == expected


def test_discount_matches():
    assert fields.discount_matches(1.11, 1.99, 44)  # p17 Appel: -44%
    assert fields.discount_matches(2.99, 4.99, 40)  # p17 Milka Lidl Plus vs UVP: -40%
    assert not fields.discount_matches(2.99, 4.99, 20)


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Je 500 g 1 kg = 9.18", "1 kg = 9.18"),  # p15 Hackfleisch
        ("Je 0,75 l 1 l = 5.32", "1 l = 5.32"),  # p15 Riesling
        ("kg-Preis = 14.99", "1 kg = 14.99"),  # p15 Rindersteak
        (
            "Je 250/275/276/300 g 1 kg = 13.16/ 11.96/11.92/ 10.97",
            "1 kg = 13.16/11.96/11.92/10.97",
        ),  # p17 Milka
        (
            "1 kg = 11.96/10.87/10.83/9.97",
            "1 kg = 11.96/10.87/10.83/9.97",
        ),  # p17 rotated Lidl Plus
        ("Je 0,7 l; 1 l = 38.56", "1 l = 38.56"),  # p17 Bumbu
        ("Je 200 g; 1 kg = 29.95", "1 kg = 29.95"),  # p16 Nescafé
        ("Versch. Sorten. Gekühlt.", None),
    ],
)
def test_parse_unit_price(text, expected):
    assert fields.parse_unit_price(text) == expected


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Teilstücke. Je 600 g 1 kg = 8.32", "600 g"),  # p15
        (
            "Ohne Innereien, HKL A. Ca. 1,9–2,1 kg Normalpreis:",
            "ca. 1,9–2,1 kg",
        ),  # p15 Ente
        ("Mit Haut. Je 8x 125 g", "8x 125 g"),  # p15 Lachs
        (
            "Versch. Sorten. Tiefge­ froren. Je 400/420 g",
            "400/420 g",
        ),  # p17, soft hyphen
        ("Je 12x 0,33 l zzgl. 3.00 Pfand", "12x 0,33 l"),  # p19 Spezi
        ("Höhe (inkl. Topf): ca. 32 cm. Je Topf", "Topf"),  # p41, height is not a size
        ("Versch. Sorten.", None),
    ],
)
def test_parse_package_size(text, expected):
    assert fields.parse_package_size(text) == expected


@pytest.mark.parametrize(
    "text,expected",
    [
        (
            "Ab Mo. 30.11. bis Sa. 5.12.",
            (date(2026, 11, 30), date(2026, 12, 5)),
        ),  # p15 header
        ("Ab Do. 3.12.", (date(2026, 12, 3), None)),  # p41 header
        (
            "Ab So. 22.11. bis Sa. 5.12.",
            (date(2026, 11, 22), date(2026, 12, 5)),
        ),  # p37 online wine
        ("Gültig vom 3.12.–9.12.R", (date(2026, 12, 3), date(2026, 12, 9))),  # p62 tile
        ("Ab Mo. 30.11.", (date(2026, 11, 30), None)),  # p45
    ],
)
def test_parse_validity(text, expected):
    assert fields.parse_validity(text, MONDAY) == expected


def test_validity_year_rollover():
    # a flyer in week 1/2027 printing "Ab Mo. 28.12. bis Sa. 2.1."
    anchor = date(2026, 12, 28)
    assert fields.parse_validity("Ab Mo. 28.12. bis Sa. 2.1.", anchor) == (
        date(2026, 12, 28),
        date(2027, 1, 2),
    )


def test_no_validity():
    assert fields.parse_validity("Versch. Sorten.", MONDAY) is None


def test_flyer_week_from_footer():
    assert fields.parse_flyer_week("7 LHZ – 49/2026 – DE") == date(
        2026, 11, 30
    )  # p17 footer
    assert fields.parse_flyer_week("no code") is None


def test_filename_dates():
    assert fields.parse_filename_dates(
        "Aktionsprospekt-30-11-2026-05-12-2026-01.pdf"
    ) == (date(2026, 11, 30), date(2026, 12, 5))


@pytest.mark.parametrize(
    "lines,expected",
    [
        (
            ["Frische ", "Hähnchen- ", "Brustfilets"],
            "Frische Hähnchen-Brustfilets",
        ),  # p15
        (["MÖVEN­", "PICK"], "MÖVENPICK"),  # p17 soft hyphen
        (["MILKA/DAIM/", "ALMONDY"], "MILKA/DAIM/ALMONDY"),  # p17
        (["Weihnachts-", "baumkugel"], "Weihnachtsbaumkugel"),  # p27
    ],
)
def test_join_title_lines(lines, expected):
    assert fields.join_title_lines(lines) == expected


def test_brand_split():
    from lidl_parser.tiles import split_brand

    assert split_brand(["METZGERFRISCH ", "Frische ", "Hähnchen- ", "Brustfilets"]) == (
        "METZGERFRISCH",
        "Frische Hähnchen-Brustfilets",
    )
    assert split_brand(["WEINGUT ", "HAMMEL ", "Riesling "]) == (
        "WEINGUT HAMMEL",
        "Riesling",
    )
    assert split_brand(["Frische ", "junge Ente"]) == (None, "Frische junge Ente")
    assert split_brand(["SANELLA"]) == (None, "SANELLA")  # only caps: no guess
    assert split_brand(["[ 3 ] STRENESSE BLUE ", "Jeans"]) == (
        "STRENESSE BLUE",
        "Jeans",
    )


@pytest.mark.parametrize(
    "price,pkg,up,expected",
    [
        (
            4.44,
            "400/420 g",
            "1 kg = 11.10/10.57",
            [("400 g", "1 kg = 11.10"), ("420 g", "1 kg = 10.57")],
        ),  # p17 Torte
        (
            1.29,
            "100/80 g",
            "1 kg = 12.90/16.13",
            [("100 g", "1 kg = 12.90"), ("80 g", "1 kg = 16.13")],
        ),  # p17 Chester's
        (
            1.99,
            "125/200 g",
            "1 kg = 9.95/15.92",
            [("125 g", "1 kg = 15.92"), ("200 g", "1 kg = 9.95")],
        ),  # reordered
        (
            1.99,
            "125/200 g",
            "1 kg = 5.00/9.95",
            None,
        ),  # arithmetic does not fit -> no guess
        (1.99, "200 g", "1 kg = 9.95", None),  # single size: nothing to split
        (2.99, "250/275 g", "1 l = 11.96/10.87", None),  # unit mismatch
    ],
)
def test_split_unit_price_variants(price, pkg, up, expected):
    got = fields.split_unit_price_variants(price, pkg, up)
    assert (
        None if got is None else [(v["package_size"], v["unit_price"]) for v in got]
    ) == expected
