"""Product tile detection and field assembly.

This flyer does not draw tile borders (the vector rectangles are page
backgrounds and image shadows), so a tile is reconstructed from its anchors:

  * one headline price  -> one offer
  * one name block      -> title lines + description lines, left aligned
  * a price cluster     -> small labels around the price (discount, UVP,
                           old price, Lidl Plus, footnote marker, kg-Preis)

The tile box is the union of name block and price cluster.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import date

import pymupdf as fitz

from . import fields
from .layout import Item, PageLayout

MAX_PAIR_COST = 200.0  # points; farther than this a name and a price are not one tile


@dataclass
class NameBlock:
    titles: list[Item]
    descs: list[Item]

    @property
    def bbox(self) -> fitz.Rect:
        r = fitz.Rect(self.titles[0].bbox)
        for i in self.titles[1:] + self.descs:
            r |= i.bbox
        return r

    @property
    def title_lines(self) -> list[str]:
        return [i.text for i in self.titles]

    @property
    def desc_text(self) -> str:
        return fields.clean_soft_hyphens(" ".join(i.text for i in self.descs))


@dataclass
class Cluster:
    price: Item
    members: list[Item] = field(default_factory=list)
    variant_label: Item | None = None
    secondary: list[Item] = field(
        default_factory=list
    )  # smaller extra prices in the tile
    is_variant: bool = False  # one of several prices under one name block

    @property
    def bbox(self) -> fitz.Rect:
        r = fitz.Rect(self.price.bbox)
        for i in self.members + self.secondary:
            r |= i.bbox
        if self.variant_label:
            r |= self.variant_label.bbox
        return r


# --- footnotes ---------------------------------------------------------------------

_FOOT_RE = re.compile(r"(?:^|\s)([A-Za-z]{1,2})\)\s*([^)]*?)(?=\s[A-Za-z]{1,2}\)\s|$)")


def footnote_map(lay: PageLayout) -> dict[str, str]:
    """Letter -> footnote text, e.g. {'d': 'Angebot ausschließlich für Nutzer der Lidl Plus App ...'}."""
    text = " ".join(
        i.text
        for i in sorted(lay.role("footnote"), key=lambda i: (i.bbox.y0, i.bbox.x0))
    )
    out: dict[str, str] = {}
    for m in _FOOT_RE.finditer(text):
        out.setdefault(m.group(1), m.group(2).strip())
    return out


def lidl_plus_markers(fmap: dict[str, str]) -> set[str]:
    return {
        k
        for k, v in fmap.items()
        if re.search(r"Lidl Plus App", v) and re.search(r"ausschlie(ß|ss)lich|nur", v)
    }


# --- name blocks ---------------------------------------------------------------------

_JUNK_TITLE = re.compile(r"^(\[?\s*\d+\s*\]?|Neu|NEU|XXL|Abb\..*)$")


def build_name_blocks(lay: PageLayout) -> list[NameBlock]:
    titles = [i for i in lay.role("title") if not _JUNK_TITLE.match(i.text)]
    descs = lay.role("desc")
    lines = sorted(titles + descs, key=lambda i: (i.bbox.y0, i.bbox.x0))
    used: set[int] = set()
    blocks: list[NameBlock] = []

    start_x = 0.0

    def below(prev: Item) -> Item | None:
        best = None
        for cand in lines:
            if id(cand) in used or cand is prev:
                continue
            gap = cand.bbox.y0 - prev.bbox.y1
            dx = cand.bbox.x0 - start_x
            if -4 <= dx <= (12 if cand.bullet else 4) and -3 <= gap <= 6:
                if best is None or cand.bbox.y0 < best.bbox.y0:
                    best = cand
        return best

    for start in sorted(titles, key=lambda i: (i.bbox.y0, i.bbox.x0)):
        if id(start) in used:
            continue
        start_x = start.bbox.x0
        used.add(id(start))
        tl, dl = [start], []
        cur = start
        while True:
            nxt = below(cur)
            if nxt is None:
                break
            if nxt.role == "title":
                if dl:  # a new title after a description starts the next product
                    break
                tl.append(nxt)
            else:
                dl.append(nxt)
            used.add(id(nxt))
            cur = nxt
        blocks.append(NameBlock(tl, dl))
    return blocks


# --- price clusters ------------------------------------------------------------------


def _gap(a: fitz.Rect, b: fitz.Rect) -> tuple[float, float]:
    dx = max(0.0, b.x0 - a.x1, a.x0 - b.x1)
    dy = max(0.0, b.y0 - a.y1, a.y0 - b.y1)
    return dx, dy


def _region(p: fitz.Rect) -> fitz.Rect:
    return fitz.Rect(p.x0 - 14, p.y0 - 42, p.x1 + 52, p.y1 + 16)


def is_variant_label(it: Item, p: fitz.Rect) -> bool:
    if it.role != "desc" or it.size > 8.2 or it.rotated:
        return False
    gap = p.y0 - it.bbox.y1
    if not (-6 <= gap <= 30):
        return False
    if not (p.x0 - 8 <= it.bbox.x0 <= p.x1 - 10):
        return False
    t = it.text.strip()
    if (
        fields.parse_price(t) is not None
        or "=" in t
        or len(t) < 3
        or re.search(r"UVP|Lidl Plus|%", t)
    ):
        return False
    return True


def _dominates(q: Item, p: Item) -> bool:
    """q is the headline price and p a smaller extra price of the same tile, stacked above it
    (Lidl Plus tiles: regular promo price above the app price)."""
    return (
        q.size >= 1.45 * p.size
        and abs(q.cx - p.cx) < 50
        and p.cy < q.cy
        and math.hypot(q.cx - p.cx, q.cy - p.cy) < 110
    )


def build_clusters(lay: PageLayout, used_desc: set[int]) -> list[Cluster]:
    prices = lay.role("price")
    if not prices:
        return []

    def dominated(p: Item) -> bool:
        # a price is "secondary" when a clearly larger price sits right next to it
        return any(q is not p and _dominates(q, p) for q in prices)

    small_prices = [p for p in prices if dominated(p)]
    big = [p for p in prices if not dominated(p)]
    clusters = [Cluster(price=p) for p in big]

    def regions(c: Cluster) -> list[fitz.Rect]:
        return [_region(c.price.bbox)] + [
            fitz.Rect(sp.bbox.x0 - 10, sp.bbox.y0 - 20, sp.bbox.x1 + 30, sp.bbox.y1 + 4)
            for sp in c.secondary
        ]

    def nearest(it: Item, limit_region: bool = True) -> Cluster | None:
        best, bd = None, 1e9
        pt = fitz.Point(it.cx, it.cy)
        for c in clusters:
            regs = regions(c)
            if limit_region and not any(r.contains(pt) for r in regs):
                continue
            d = min(
                [math.hypot(it.cx - c.price.cx, it.cy - c.price.cy)]
                + [math.hypot(it.cx - sp.cx, it.cy - sp.cy) for sp in c.secondary]
            )
            if d < bd:
                best, bd = c, d
        return best

    for sp in small_prices:
        doms = [c for c in clusters if _dominates(c.price, sp)]
        c = min(
            doms,
            key=lambda c: math.hypot(sp.cx - c.price.cx, sp.cy - c.price.cy),
            default=None,
        )
        if c is not None and math.hypot(sp.cx - c.price.cx, sp.cy - c.price.cy) < 110:
            c.secondary.append(sp)
        else:  # a small price alone is still an offer
            clusters.append(Cluster(price=sp))
    for it in lay.items:
        if it.role not in ("small",) and not (
            it.role == "desc" and id(it) not in used_desc
        ):
            continue
        # variant labels: loose small text right above a price ("ca. Ø 24 cm", "Strickschal")
        vc = [c for c in clusters if is_variant_label(it, c.price.bbox)]
        if vc:
            c = min(vc, key=lambda c: c.price.bbox.y0 - it.bbox.y1)
            if c.variant_label is None or it.bbox.y1 > c.variant_label.bbox.y1:
                if c.variant_label is not None:
                    c.members.append(c.variant_label)
                c.variant_label = it
                continue
        c = nearest(it)
        if c is None:
            continue
        c.members.append(it)
    # two-line variant labels ("Warm" over "ca. 135 x 200 cm")
    for c in clusters:
        vl = c.variant_label
        if vl is None:
            continue
        for it in lay.items:
            if it is vl or it.role not in ("desc", "small") or it.size > 8.2:
                continue
            if abs(it.bbox.x0 - vl.bbox.x0) <= 3 and -2 <= vl.bbox.y0 - it.bbox.y1 <= 3:
                c.variant_label = Item(
                    text=f"{it.text} {vl.text}",
                    bbox=it.bbox | vl.bbox,
                    role="desc",
                    size=vl.size,
                    font=vl.font,
                    source=vl.source,
                )
                for other in clusters:
                    if it in other.members:
                        other.members.remove(it)
                break
    # labels around a secondary price (its UVP, its discount) belong to the same tile
    for c in clusters:
        for sp in c.secondary:
            reg = fitz.Rect(
                sp.bbox.x0 - 10, sp.bbox.y0 - 20, sp.bbox.x1 + 30, sp.bbox.y1 + 4
            )
            for other in clusters:
                if other is c:
                    continue
                moved = [
                    m for m in other.members if reg.contains(fitz.Point(m.cx, m.cy))
                ]
                for m in moved:
                    other.members.remove(m)
                    c.members.append(m)
    return clusters


# --- pairing -------------------------------------------------------------------------


def pair(
    blocks: list[NameBlock], clusters: list[Cluster]
) -> tuple[list[tuple[NameBlock, Cluster, float]], list[Cluster], list[NameBlock]]:
    cands = []
    for bi, b in enumerate(blocks):
        bb = b.bbox
        for ci, c in enumerate(clusters):
            dx, dy = _gap(bb, c.price.bbox)
            cost = math.hypot(dx, 1.25 * dy)
            # a name block normally sits left of or above its price
            if bb.x0 > c.price.bbox.x1 - 10:
                cost += 60  # block entirely right of the price
            if bb.y0 > c.price.bbox.y1 - 5:
                cost += 80  # block entirely below the price (rare in Lidl layouts)
            if cost <= MAX_PAIR_COST:
                cands.append((cost, bi, ci))
    cands.sort()
    block_of: dict[int, int] = {}
    prices_of: dict[int, list[int]] = {}
    for cost, bi, ci in cands:
        if ci in block_of:
            continue
        taken = prices_of.get(bi, [])
        if taken:
            # one name block may carry several prices only when they are labelled variants
            if clusters[ci].variant_label is None or any(
                clusters[t].variant_label is None for t in taken
            ):
                continue
        block_of[ci] = bi
        prices_of.setdefault(bi, []).append(ci)
    for bi, cis in prices_of.items():
        if len(cis) > 1:
            for ci in cis:
                clusters[ci].is_variant = True
    pairs = []
    for ci, bi in block_of.items():
        dx, dy = _gap(blocks[bi].bbox, clusters[ci].price.bbox)
        pairs.append((blocks[bi], clusters[ci], math.hypot(dx, 1.25 * dy)))
    orphans = [c for i, c in enumerate(clusters) if i not in block_of]
    unpaired = [b for i, b in enumerate(blocks) if i not in prices_of]
    return pairs, orphans, unpaired


# --- field assembly ------------------------------------------------------------------

_CATEGORY_RULES = [
    (
        "Pflanzen & Blumen",
        r"pflanze|blume|weihnachtsstern|tanne\b|tannenbaum|orchidee|phalaenopsis|amaryllis|konifere|bäumchen|picea|kranz|rosen\b|tulpen",
    ),
    (
        "Fisch & Meeresfrüchte",
        r"lachs|fisch|hering|thunfisch|garnele|forelle|kabeljau|matjes",
    ),
    (
        "Elektro & Technik",
        r"akku|led\b|lampe|leuchte|kabel|ladegerät|heizlüfter|heiz|wärmeunterbett|wärmezudecke|fußwärmer|lautsprecher|kopfhörer|mikrowelle",
    ),
    (
        "Fleisch & Geflügel",
        r"fleisch|filet|steak|hack|schnitzel|braten|\bente\b|\bpute|hähnchen|lamm|\brind|schwein|keule|gans|rouladen|speck|wurst|schinken|salami|bratwurst",
    ),
    (
        "Obst & Gemüse",
        r"apfel|äpfel|banane|tomate|gurke|paprika|kartoffel|zwiebel|orange|mandarine|clementine|traube|salat|beeren|möhre|karotte|zitrone|kiwi|ananas|pilze|champignon|kohl",
    ),
    (
        "Milchprodukte & Käse",
        r"milch|käse|joghurt|butter|sahne|quark|mozzarella|gouda|camembert|margarine|sanella",
    ),
    (
        "Vorrat & Konserven",
        r"olivenöl|\böl\b|antipasti|nudeln|pasta|reis\b|mehl|zucker|konserve|sauce|soße|essig|gewürz",
    ),
    (
        "Getränke",
        r"wein|bier\b|whisky|\brum\b|wasser\b|\bsaft\b|sekt|likör|gin\b|vodka|wodka|prosecco|cola|limonade|kaffee|caffè|espresso|\btee\b|glühwein|% vol|spirituose",
    ),
    (
        "Süßwaren & Snacks",
        r"schoko|weihnachtsmann|pralinen|keks|lebkuchen|praline|bonbon|fruchtgummi|torte|lollies|stollen|marzipan|chips|nüsse|erdnüsse|kekse|tafel|riegel|spekulatius|dominosteine|balls",
    ),
    ("Backwaren", r"brot|brötchen|croissant|baguette|berliner|kuchen|toast"),
    ("Tiefkühlung", r"tiefgefroren|pizza|\beis\b"),
    (
        "Kleidung & Schuhe",
        r"jacke|hose|pullover|socke|shirt|mütze|schal|jeans|stiefel|overall|unterwäsche|handschuh|kleid|pyjama|nickianzug|strick|schuh",
    ),
    (
        "Haushalt & Küche",
        r"pfanne|topf|kochgeschirr|mikrowelle|messer|teller|glas|besteck|herd|backform|wasserkocher|toaster|küchen",
    ),
    (
        "Drogerie",
        r"shampoo|duschgel|zahnpasta|handcreme|gesichtscreme|\bdeo|windeln|waschmittel|spülmittel|toilettenpapier|taschentücher",
    ),
    ("Spielzeug", r"spielzeug|plüsch|puzzle|lego|puppe|spiel\b"),
    ("Baumarkt & Garten", r"parkside|bohrer|säge|werkzeug|holz|lasur|schrauber"),
]


def category_hint(name: str, desc: str) -> str | None:
    text = f"{name} {desc}".lower()
    for cat, rx in _CATEGORY_RULES:
        if re.search(rx, text):
            return cat
    return None


def split_brand(title_lines: list[str]) -> tuple[str | None, str]:
    lines = [re.sub(r"^\[\s*\d+\s*\]\s*", "", l).strip() for l in title_lines]
    lines = [l for l in lines if l]
    brand_lines = []
    for l in lines:
        if fields.is_brand_line(l):
            brand_lines.append(l)
        else:
            break
    if brand_lines and len(brand_lines) < len(lines):
        return fields.join_title_lines(brand_lines), fields.join_title_lines(
            lines[len(brand_lines) :]
        )
    return None, fields.join_title_lines(lines)


_OCR_DESC_SPLIT = re.compile(
    r"\s(?=Versch\.|Je\s|Ca\.|ca\.|Gekühlt|Tiefge|Mit\s|Teilstück|Höhe|Weihnachtlich|\d+\s?(?:kg|g|l)\b|1\s?kg|1\s?l\b)"
    r"|^(?=Versch\.|Je\s|Ca\.|ca\.|\d|1\s?kg)"
)
_SIZE_LIKE = re.compile(r"Ø|\d\s*(?:cm|mm|l|ml|g|kg)\b|Größe|\bGr\.")


def _marker_letters(c: Cluster) -> set[str]:
    p = c.price.bbox
    zone = fitz.Rect(p.x1 - 4, p.y0 - 2, p.x1 + 16, p.y0 + 22)
    near = sorted(
        (
            m
            for m in c.members
            if zone.contains(fitz.Point(m.cx, m.cy)) and len(m.text) <= 4
        ),
        key=lambda m: m.bbox.x0,
    )
    text = "".join(m.text for m in near)
    # price text itself may carry the marker ("4.99*d)")
    text += re.sub(r"^[\d.,\s]+\*?", "", c.price.text)
    return set(re.findall(r"([A-Za-z])\)?", text.replace("*", "")))


@dataclass
class Product:
    data: dict
    block: NameBlock | None
    cluster: Cluster


def assemble(
    lay: PageLayout,
    block: NameBlock | None,
    c: Cluster,
    pair_cost: float,
    fmap: dict[str, str],
    plus_letters: set[str],
    page_validity,
    warnings: list,
    pid: str,
    name_override: tuple | None = None,
) -> dict:
    w_local: list[str] = []
    price = fields.parse_price(c.price.text)
    if name_override is not None:
        brand, name, name_source = name_override
        title_lines, desc = [], ""
    else:
        title_lines = block.title_lines
        brand, name = split_brand(title_lines)
        desc = block.desc_text
    if c.price.source == "ocr" and name:
        # OCR merges name and description lines; cut at the first description keyword
        parts = _OCR_DESC_SPLIT.split(name, maxsplit=1)
        if len(parts) > 1 and parts[0].strip():
            name, desc = (
                parts[0].strip(" ,|"),
                (name[len(parts[0]) :] + " " + desc).strip(),
            )
        elif len(parts) > 1:
            name, desc = None, (name + " " + desc).strip()
    variant_label = c.variant_label.text if c.variant_label is not None else None
    if variant_label and not c.is_variant and _SIZE_LIKE.search(variant_label):
        name = f"{name} ({variant_label})"  # single printed size: keep it in the name

    members = c.members
    texts = [m.text for m in members]
    joined = " ".join(texts)

    # discount: biggest "-NN%" label in the cluster (Lidl Plus tiles may have two)
    discounts = sorted(
        (
            (m.size, fields.parse_discount(m.text))
            for m in members
            if fields.parse_discount(m.text) is not None
        ),
        reverse=True,
    )
    discount = discounts[0][1] if discounts else None

    # Lidl Plus
    letters = _marker_letters(c)
    plus = bool(re.search(r"Mit\s+Lidl\s+Plus", joined)) or bool(letters & plus_letters)

    # old price: plain numbers in the cluster right of / above-right of the price
    p = c.price.bbox
    old_candidates = []
    for m in members:
        if m.rotated or "=" in m.text or fields.parse_discount(m.text) is not None:
            continue
        txt = m.text.replace("UVP", "").strip()
        val = fields.parse_price(txt.rstrip("F").strip())
        if val is None:
            continue
        if m.cx < p.x0 + (p.width * 0.5) and m.bbox.y0 > p.y0:
            continue  # left-bottom: not where Lidl prints reference prices
        old_candidates.append((math.hypot(m.cx - p.x1, m.cy - p.y0), val, m))
    old_price = old_label = None
    if old_candidates:
        old_candidates.sort(key=lambda t: t[0])
        _, old_price, om = old_candidates[0]
        uvp_near = (
            any(
                "UVP" in i.text
                and abs(i.bbox.x0 - om.bbox.x0) <= 8
                and om.bbox.y0 - 14 <= i.bbox.y1 <= om.bbox.y0 + 8
                for i in lay.items
            )
            or "UVP" in om.text
        )
        if uvp_near:
            old_label = "UVP"
        elif om.text.strip().endswith("F") or "F" in letters:
            old_label = "letzter Preis lidl.de"
        else:
            old_label = "Streichpreis"
    normal = re.search(r"Normalpreis:?\s*(\d+[.,]\d{2})", desc)
    if normal:
        normal_val = fields.find_prices(normal.group(1))[0]
        if old_price is None:
            old_price, old_label = normal_val, "Normalpreis"
        elif plus and abs(normal_val - old_price) < 0.005:
            old_label = "Normalpreis"

    # secondary price (Lidl Plus tile with an extra regular promo price)
    price_without_plus = None
    if c.secondary:
        sec = fields.parse_price(c.secondary[0].text)
        if plus and sec and price and sec > price:
            price_without_plus = sec
        else:
            w_local.append(
                f"extra price {c.secondary[0].text!r} in tile not interpreted"
            )

    if old_price is not None and price is not None and old_price <= price:
        w_local.append(f"old price {old_price} is not above price {price}; dropped")
        old_price = old_label = None
    if (
        discount is not None
        and old_price
        and price
        and not fields.discount_matches(price, old_price, discount, 2)
    ):
        w_local.append(f"discount -{discount}% does not match {old_price} -> {price}")

    # unit price
    rotated_up = next(
        (
            fields.parse_unit_price(m.text)
            for m in members
            if m.rotated and fields.parse_unit_price(m.text)
        ),
        None,
    )
    desc_up = fields.parse_unit_price(desc)
    per_kg_label = any(m.rotated and m.text.strip() == "kg-Preis" for m in members)
    example = next(
        (
            m.text.strip()
            for m in members
            if m.rotated and m.text.strip().startswith("z.B.")
        ),
        None,
    )
    if per_kg_label and price is not None:
        unit_price = f"1 kg = {price:.2f}"
    elif rotated_up and plus:
        unit_price = (
            rotated_up  # Lidl Plus tiles print the app unit price next to the price
        )
    else:
        unit_price = desc_up or rotated_up

    # loose description lines inside the price cluster ("Je 0,75 l; 1 l = 6.65" above wine prices)
    loose = " ".join(m.text for m in members if m.role == "desc")
    if desc_up is None and not (rotated_up and plus) and not per_kg_label:
        unit_price = unit_price or fields.parse_unit_price(loose)
    package = fields.parse_package_size(desc) or fields.parse_package_size(loose)
    if package is None and c.variant_label is not None:
        package = fields.parse_package_size("Je " + c.variant_label.text) or None

    # per-tile validity ("Gültig vom 3.12.–9.12.") overrides the page header
    valid_from, valid_to = page_validity(c.price.bbox)
    for m in members:
        v = fields.parse_validity(m.text, valid_from or date.today())
        if v and m.text.lower().startswith("gültig"):
            valid_from, valid_to = v

    conf = 0.95 if c.price.source == "text" else 0.55
    if name_override is not None:
        conf = min(conf, 0.45 if name_source == "ocr" else 0.7)
    if pair_cost > 70:
        conf -= 0.15
    if package is None and unit_price is None:
        conf -= 0.1
    if w_local:
        conf -= 0.1
    if price is None:
        conf -= 0.3
    if not name:
        conf -= 0.3

    bbox = c.bbox
    if block is not None:
        bbox |= block.bbox

    for wmsg in w_local:
        warnings.append(
            {"page": lay.number, "id": pid, "code": "field_check", "message": wmsg}
        )

    notes = []
    if example:
        notes.append(f"Preis gilt für {example}")
    if per_kg_label:
        notes.append("Preis je kg")
    label = next(
        (
            m.text
            for m in members
            if m.text
            in ("Aktion", "1 kg", "Tiefpreis", "Neu", "3 für 2", "Super Kombi")
        ),
        None,
    )

    # one price, several pack sizes ("Je 400/420 g", "1 kg = 11.10/10.57"): split when arithmetic proves it
    variants = []
    split = fields.split_unit_price_variants(price, package, unit_price)
    if split:
        variants = [
            {
                "kind": "package",
                "label": v["package_size"],
                "package_size": v["package_size"],
                "price": price,
                "unit_price": v["unit_price"],
            }
            for v in split
        ]

    return {
        "_variant_label": variant_label if c.is_variant else None,
        "_is_variant": c.is_variant,
        "_block": id(block) if block is not None else None,
        "_cluster_bbox": [round(v, 1) for v in c.bbox],
        "id": pid,
        "name": name or None,
        "brand": brand,
        "package_size": package,
        "price": price,
        "old_price": old_price,
        "old_price_type": old_label,
        "unit_price": unit_price,
        "discount_percent": discount,
        "lidl_plus_required": plus,
        "price_without_lidl_plus": price_without_plus,
        "valid_from": valid_from.isoformat() if valid_from else None,
        "valid_to": valid_to.isoformat() if valid_to else None,
        "category_hint": category_hint(name or "", desc),
        "description": desc or None,
        "price_label": label,
        "notes": notes,
        "variants": variants,
        "bbox": [round(v, 1) for v in bbox],
        "extraction_method": "ocr"
        if (
            c.price.source == "ocr"
            or (name_override is not None and name_source == "ocr")
        )
        else "text",
        "confidence": round(max(0.05, conf), 2),
    }
