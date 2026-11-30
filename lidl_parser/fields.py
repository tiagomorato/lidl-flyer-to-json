"""Pure text parsers for Lidl flyer fields. No PDF access here, so they are easy to test."""

from __future__ import annotations

import re
from datetime import date, timedelta

# --- prices -----------------------------------------------------------------

# Accepts "1.99", "1,99", "1.99*", "14. 99*" (price font puts a space after the dot),
# "139.-" (whole euros) and ".99" style is rejected on purpose.
_PRICE_RE = re.compile(r"^\s*(\d{1,4})\s*[.,]\s*(\d{2}|-{1,2}|–)\s*\*?\s*$")


def parse_price(text: str | None) -> float | None:
    """Parse a single price token. Returns None if the text is not exactly one price."""
    if not text:
        return None
    t = text.replace(" ", " ").replace("€", "").strip()
    m = _PRICE_RE.match(t)
    if not m:
        return None
    euros, cents = m.groups()
    cents = "00" if not cents.isdigit() else cents
    return round(int(euros) + int(cents) / 100, 2)


_PRICE_IN_TEXT_RE = re.compile(r"(?<![\d/])(\d{1,4})[.,](\d{2})(?!\d)")


def find_prices(text: str) -> list[float]:
    """All prices like 1.99 / 1,99 inside a longer string, in order."""
    return [
        round(int(a) + int(b) / 100, 2)
        for a, b in _PRICE_IN_TEXT_RE.findall(text or "")
    ]


_DISCOUNT_RE = re.compile(r"^\s*[-–]\s*(\d{1,2})\s*%\s*$")


def parse_discount(text: str | None) -> int | None:
    """'-20%' -> 20. Banner texts such as 'Bis zu -33% sparen' are rejected."""
    if not text:
        return None
    m = _DISCOUNT_RE.match(text)
    return int(m.group(1)) if m else None


def discount_matches(
    price: float, old_price: float, discount: int, tolerance: int = 1
) -> bool:
    """Lidl rounds the percentage; allow +-tolerance points."""
    if not old_price:
        return False
    actual = (1 - price / old_price) * 100
    return abs(actual - discount) <= tolerance + 0.5


# --- unit price and package size ---------------------------------------------

_UNIT = r"(?:kg|g|l|ml|cl|Stück|Stk\.?|m|cm|Paar|Rolle|Blatt|WL|Waschladungen)(?![A-Za-zäöüß])"
_UNIT_PRICE_RE = re.compile(
    r"(?:(?P<qty>\d+(?:[.,]\d+)?)\s*(?P<unit>kg|g|l|ml|m|Stück|Stk\.?|WL|Paar)\s*=\s*"
    r"(?P<val>\d+[.,]\d{2}(?:\s*/\s*\d+[.,]\d{2})*(?:\s*/)?)"
    r"|kg-Preis\s*=\s*(?P<kgval>\d+[.,]\d{2}))",
)


def parse_unit_price(text: str | None) -> str | None:
    """Return a normalised unit-price string such as '1 kg = 4.98' or '1 l = 11.96/10.87'.

    Several variants keep all values, separated by '/', exactly as printed.
    'kg-Preis = 14.99' becomes '1 kg = 14.99'.
    """
    if not text:
        return None
    t = _join_soft(text)
    m = _UNIT_PRICE_RE.search(t)
    if not m:
        return None
    if m.group("kgval"):
        return f"1 kg = {m.group('kgval').replace(',', '.')}"
    vals = re.sub(r"\s+", "", m.group("val")).rstrip("/").replace(",", ".")
    unit = m.group("unit").rstrip(".")
    return f"{m.group('qty')} {unit} = {vals}"


_NUM = r"\d+(?:[.,]\d+)?"
_QTY = r"(?:\d+\s*x\s*)?" + _NUM + r"(?:\s*[-–/]\s*" + _NUM + r")*\s*"
_PACKAGE_JE_RE = re.compile(
    r"\bJe\s+(?P<size>"
    + _QTY
    + _UNIT
    + r"(?:\s*[-–]\s*"
    + _NUM
    + r"\s*"
    + _UNIT
    + r")?"
    r"|(?:Paar|Packung|Set|Stück|Stk\.|Rolle|Beutel|Pack|Topf|Bund|Schale|Netz|Flasche|Dose|Glas))"
)
# "Ca." only for weights/volumes ("Ca. 1,9–2,1 kg"); "ca. 32 cm" is a dimension, not a package size
_WEIGHT = r"(?:kg|g|l|ml)(?![A-Za-zäöüß])"
_PACKAGE_CA_RE = re.compile(
    r"(?:^|[.;]\s|\s)[Cc]a\.\s+(?P<size>"
    + _NUM
    + r"(?:\s*[-–]\s*"
    + _NUM
    + r")?\s*"
    + _WEIGHT
    + r"(?:\s*[-–]\s*"
    + _NUM
    + r"\s*"
    + _WEIGHT
    + r")?)"
)


def parse_package_size(text: str | None) -> str | None:
    """'Je 500 g' -> '500 g', 'Ca. 1,9–2,1 kg' -> 'ca. 1,9–2,1 kg', 'Je 8x 125 g' -> '8x 125 g'."""
    if not text:
        return None
    t = _join_soft(text)
    m = _PACKAGE_JE_RE.search(t)
    if m:
        return re.sub(r"\s+", " ", m.group("size")).strip()
    m = _PACKAGE_CA_RE.search(t)
    if m:
        return "ca. " + re.sub(r"\s+", " ", m.group("size")).strip()
    return None


def clean_soft_hyphens(text: str) -> str:
    """Lidl uses U+00AD both as a real soft hyphen ('Techno-logie') and in place of a space
    ('Je<SHY>Stück'). Join before a lowercase letter, otherwise turn it into a space."""
    t = re.sub("(?<=[A-Za-zäöüß])\u00ad\\s*(?=[a-zäöüß])", "", text or "")
    t = t.replace("\u00ad", " ")
    return re.sub(r"[ \t]+", " ", t).strip()


def _join_soft(text: str) -> str:
    return clean_soft_hyphens(text).replace("\n", " ")


# --- dates --------------------------------------------------------------------

_WD = r"(?:Mo|Di|Mi|Do|Fr|Sa|So)\.?"
_DM = r"(\d{1,2})\.\s?(\d{1,2})\.(?:(\d{2,4}))?"
_HEADER_RE = re.compile(
    rf"\bAb\s+(?:{_WD}\s*)?{_DM}(?:\s*(?:bis|–|-)\s*(?:{_WD}\s*)?{_DM})?", re.IGNORECASE
)
_GUELTIG_RE = re.compile(
    rf"Gültig\s+(?:vom|ab)\s+{_DM}\s*(?:[-–]|bis)\s*{_DM}", re.IGNORECASE
)
_RANGE_RE = re.compile(rf"{_DM}\s*[-–]\s*{_DM}")


def resolve_day_month(
    day: int, month: int, anchor: date, year: int | None = None
) -> date | None:
    """Turn 'D.M.' without year into a date close to the flyer week (handles New Year)."""
    if year is not None:
        if year < 100:
            year += 2000
        try:
            return date(year, month, day)
        except ValueError:
            return None
    best = None
    for y in (anchor.year - 1, anchor.year, anchor.year + 1):
        try:
            d = date(y, month, day)
        except ValueError:
            continue
        if best is None or abs((d - anchor).days) < abs((best - anchor).days):
            best = d
    if best is not None and abs((best - anchor).days) > 120:
        return None
    return best


def _mk(g: tuple, anchor: date) -> date | None:
    d, m, y = g
    if d is None:
        return None
    return resolve_day_month(int(d), int(m), anchor, int(y) if y else None)


def parse_validity(
    text: str | None, anchor: date
) -> tuple[date | None, date | None] | None:
    """Parse 'Ab Mo. 30.11. bis Sa. 5.12.', 'Ab Do. 3.12.' or 'Gültig vom 3.12.–9.12.'.

    Returns (from, to); `to` is None when only a start date is printed.
    Returns None when no validity phrase is found.
    """
    if not text:
        return None
    t = text.replace(" ", " ")
    m = _HEADER_RE.search(t)
    if m:
        g = m.groups()
        return _mk(g[0:3], anchor), _mk(g[3:6], anchor)
    m = _GUELTIG_RE.search(t)
    if m:
        g = m.groups()
        return _mk(g[0:3], anchor), _mk(g[3:6], anchor)
    return None


_WEEK_RE = re.compile(r"\b(\d{2})\s*/\s*(20\d{2})\b")


def parse_flyer_week(text: str) -> date | None:
    """Footer code 'LHZ – 49/2026 – DE' -> Monday of ISO week 49/2026."""
    m = _WEEK_RE.search(text or "")
    if not m:
        return None
    week, year = int(m.group(1)), int(m.group(2))
    if not 1 <= week <= 53:
        return None
    try:
        return date.fromisocalendar(year, week, 1)
    except ValueError:
        return None


_FILENAME_RE = re.compile(r"(\d{2})-(\d{2})-(\d{4})-(\d{2})-(\d{2})-(\d{4})")


def parse_filename_dates(name: str) -> tuple[date, date] | None:
    """'Aktionsprospekt-30-11-2026-05-12-2026-01.pdf' -> (2026-11-30, 2026-12-05)."""
    m = _FILENAME_RE.search(name or "")
    if not m:
        return None
    d1, m1, y1, d2, m2, y2 = map(int, m.groups())
    try:
        return date(y1, m1, d1), date(y2, m2, d2)
    except ValueError:
        return None


def week_saturday(monday: date) -> date:
    return monday + timedelta(days=5)


# --- names --------------------------------------------------------------------


def join_title_lines(lines: list[str]) -> str:
    """Join wrapped title lines: 'Hähnchen-' + 'Brustfilets' -> 'Hähnchen-Brustfilets',
    soft hyphen 'MÖVEN­' + 'PICK' -> 'MÖVENPICK'."""
    out = ""
    for raw in lines:
        line = re.sub(r"\s+", " ", raw.replace(" ", " ")).strip()
        if not line:
            continue
        if not out:
            out = line
        elif out.endswith("­"):
            out = out[:-1] + line
        elif out.endswith("-") and not out.endswith(" -"):
            # keep the hyphen for compounds ("Hähnchen-Brustfilets"), drop it
            # only when the next line starts lowercase ("Weihnachts-baumkugel")
            out = out[:-1] + line if line[:1].islower() else out + line
        elif out.endswith("/"):
            out = out + line
        else:
            out = out + " " + line
    return out.replace("­", "").strip()


def is_brand_line(line: str) -> bool:
    """Brand lines are printed in capitals: 'METZGERFRISCH', 'MILKA/DAIM/', 'WEINGUT'."""
    letters = [c for c in line if c.isalpha()]
    if len(letters) < 2:
        return False
    return all(c.isupper() for c in letters)


# --- multi-value unit prices ---------------------------------------------------------

_BASE = {
    "g": ("kg", 0.001),
    "kg": ("kg", 1.0),
    "ml": ("l", 0.001),
    "cl": ("l", 0.01),
    "l": ("l", 1.0),
}
_PKG_MULTI_RE = re.compile(
    r"^(?:(?P<count>\d+)\s*x\s*)?(?P<qtys>\d+(?:[.,]\d+)?(?:\s*/\s*\d+(?:[.,]\d+)?)*)\s*(?P<unit>kg|g|ml|cl|l)$"
)
_UP_RE = re.compile(r"^1\s*(?P<unit>kg|l)\s*=\s*(?P<vals>\d+\.\d{2}(?:/\d+\.\d{2})*)$")


def _num(s: str) -> float:
    return float(s.replace(",", "."))


def split_unit_price_variants(
    price: float | None,
    package_size: str | None,
    unit_price: str | None,
    tolerance: float = 0.02,
) -> list[dict] | None:
    """Match '1 kg = 11.10/10.57' to 'Je 400/420 g' and prove it with arithmetic.

    Returns [{'package_size': '400 g', 'unit_price': '1 kg = 11.10'}, ...] only when the number of
    weights equals the number of unit prices and price / weight reproduces every unit price within
    `tolerance` (relative). Tries printed order first, then the best one-to-one assignment.
    Returns None when it cannot be proven, so the printed string stays the only truth.
    """
    if price is None or not package_size or not unit_price:
        return None
    pm = _PKG_MULTI_RE.match(package_size.strip())
    um = _UP_RE.match(unit_price.strip())
    if not pm or not um:
        return None
    qtys = [q.strip() for q in pm.group("qtys").split("/")]
    vals = [float(v) for v in um.group("vals").split("/")]
    if len(qtys) < 2 or len(qtys) != len(vals):
        return None
    base, factor = _BASE[pm.group("unit")]
    if base != um.group("unit"):
        return None
    count = int(pm.group("count") or 1)
    expected = [price / (count * _num(q) * factor) for q in qtys]

    def ok(e: float, v: float) -> bool:
        return abs(e - v) <= max(0.011, tolerance * v)

    order = list(range(len(vals)))
    if not all(ok(expected[i], vals[i]) for i in order):
        # best unique assignment (lists are tiny, so brute force is fine)
        from itertools import permutations

        best = None
        for perm in permutations(range(len(vals))):
            if all(ok(expected[i], vals[perm[i]]) for i in range(len(qtys))):
                best = list(perm)
                break
        if best is None:
            return None
        order = best
    prefix = f"{count}x " if count > 1 else ""
    return [
        {
            "package_size": f"{prefix}{q} {pm.group('unit')}",
            "unit_price": f"1 {base} = {vals[order[i]]:.2f}",
        }
        for i, q in enumerate(qtys)
    ]
