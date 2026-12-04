"""Which part a numbered marker sits on. The engine writes where every part is on the sheet (its optional part map,
<drawing>.parts.json); the desk only reads that file and puts the engine's part names into plain words.
No drawing is made or changed here."""
import json, os, re

VIEWS = dict(front="front view", side="side view", top="top view", iso="isometric")
SKIP = ("hole", "bore", "drill", "opening")                # holes and pipe ends: point at the part they are in

# engine part name (start) -> plain words. The first rule that matches wins; a name with no rule is shown as written.
WORDS = [
    (r"uj_", "Beam joint"), (r"screen_bolt", "Screen bolt"), (r"screen_al|screen_panel|screen\d*$", "Screen"),
    (r"bracket", "Screen bracket"), (r"grommet", "Cable grommet"), (r"raceway", "Raceway"), (r"modesty", "Modesty panel"),
    (r"top\d*$|unit_top", "Top"), (r"loop\d+_adj\d+", "Adjustor"), (r"loop\d+_rail", "Leg rail"), (r"loop\d+_endplate", "Leg end plate"),
    (r"loop\d+", "Leg"), (r"leg", "Leg"), (r"foot|unit_foot", "Foot"), (r"castor", "Castor"),
    (r"front_support", "Front support"), (r"rear_support", "Rear support"), (r"beam_front", "Front beam"), (r"beam_rear", "Rear beam"),
    (r"rail_", "Rail"), (r"apron", "Apron"), (r"column", "Column"), (r"weight_plate", "Weight plate"), (r"base$", "Base"),
    (r"(unit_b\d+_)?d\d+_slide|slide", "Drawer channel"), (r"(unit_b\d+_)?(d\d+_|drawer\d*_)(bottom|box|side)", "Drawer box"),
    (r"(unit_b\d+_)?drawer_front", "Drawer front"), (r"(unit_b\d+_)?handle", "Handle"), (r"(unit_b\d+_)?lock", "Lock"),
    (r"(unit_b\d+_)?shutter", "Shutter"), (r"(unit_b\d+_)?shelf", "Shelf"), (r"(unit_b\d+_)?divider", "Divider"), (r"partition", "Partition"),
    (r"(unit_)?skirting", "Skirting"), (r"unit_side|side_[LR]$|left$|right$", "Side panel"), (r"(unit_)?back\d*$", "Back panel"),
    (r"(unit_)?bottom$", "Bottom panel"), (r"arm|tarm", "Arm"), (r"seat_deck|cushion", "Seat"), (r"tback|back", "Back"),
    (r"stud", "Stud"), (r"button|crease|pleat|stitch|tside", "Upholstery detail"),
]


def plain_name(part):
    """'loop0_front' -> 'Leg'; 'screen' -> 'Screen'. Left and right are added where the engine says so."""
    for pat, words in WORDS:
        if re.match(pat, part):
            side = " (left)" if re.search(r"_L$", part) else " (right)" if re.search(r"_R$", part) else ""
            return words + side
    return part.replace("_", " ").strip().capitalize()


def load(path):
    """The part map of a drawing, or None (engines without the part map, or a drawing made before it)."""
    if not path or not os.path.exists(path):
        return None
    try:
        return json.load(open(path, encoding="utf-8"))["parts"]
    except (ValueError, KeyError):
        return None


def _inside(x, y, poly):
    """Point in polygon (even-odd), for outlines given as [[x, y], ...]."""
    hit, n = False, len(poly)
    for i in range(n):
        (x0, y0), (x1, y1) = poly[i], poly[(i + 1) % n]
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
            hit = not hit
    return hit


def _near(x, y, b, pad):
    return b[0] - pad <= x <= b[2] + pad and b[1] - pad <= y <= b[3] + pad


def part_at(parts, x, y, pad=0.004):
    """The part under a point of the sheet (x, y: fractions of the sheet from its top-left corner, as markers are kept).
    The part seen in front wins: drawn solid before dashed, then the one drawn last in that view. A point just beside a
    thin part (a line, a pipe drawn as a line) still finds it. -> dict(part, view, name, where) or None."""
    if not parts:
        return None
    hits = []
    for q in parts:
        if q.get("kind") in SKIP or not _near(x, y, q["box"], pad):
            continue
        poly = q["outline"]
        exact = len(poly) >= 3 and _inside(x, y, poly)
        thin = (q["box"][2] - q["box"][0]) < 2 * pad or (q["box"][3] - q["box"][1]) < 2 * pad
        if exact or thin:
            hits.append((exact, not q.get("hidden"), q.get("order", 0), q))
    if not hits:
        return None
    _, _, _, q = max(hits, key=lambda h: (h[1], h[0], h[2]))
    name = plain_name(q["part"])
    return dict(part=q["part"], view=q["view"], name=name, where="%s (%s)" % (name, VIEWS.get(q["view"], q["view"])))


# ---- v5 N17: where a question's pin goes on the sheet (the other direction: question -> part -> spot) ----------------------
# question key -> the engine part names it is about (regular expressions on the part name). The first that is on the sheet wins.
# None = the product as a whole (its outline in the view).
TOPICS = {
    "size": None, "note": None, "family": None, "style": None,
    "drawers": [r"(unit_b\d+_)?drawer_front", r"drawer\d*_box_front", r"(unit_b\d+_)?d\d+_"],
    "shelves": [r"(unit_b\d+_)?shelf"],
    "hinge": [r"(unit_b\d+_)?shutter"],
    "handles": [r"(unit_b\d+_)?handle"],
    "unit": [r"unit_b\d+_", r"unit_"],
    "plants": [r"planter_wall", r"planter"],
    "base_run": [r"(unit_)?b\d+_", r"base"],
    "wall_run": [r"(unit_)?w\d+_", r"wall"],
}
PIN_VIEWS = ("front", "iso", "side", "top")
GROUPS = {"base_run": "Base units", "wall_run": "Wall units", "unit": "Side unit"}   # these point at the whole group of parts


def _centre(boxes):
    x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
    x1, y1 = max(b[2] for b in boxes), max(b[3] for b in boxes)
    return round((x0 + x1) / 2, 4), round((y0 + y1) / 2, 4)


def _clear_spot(parts, q):
    """A point on part q that reads back as q (not a handle or lock drawn over its middle): the middle first, then points
    a quarter and a third in from its edges. -> (x, y)."""
    b, own = q["box"], plain_name(q["part"]).split(" (")[0]
    for fx, fy in ((.5, .5), (.25, .5), (.75, .5), (.5, .25), (.5, .75), (.25, .25), (.75, .25), (.25, .75), (.75, .75), (.33, .5), (.67, .5)):
        x, y = round(b[0] + (b[2] - b[0]) * fx, 4), round(b[1] + (b[3] - b[1]) * fy, 4)
        hit = part_at(parts, x, y)
        if hit and hit["name"].split(" (")[0] == own:
            return x, y
    return _centre([b])


def pin_spot(parts, key):
    """Where the pin for question `key` goes on sheet 1: the middle of the parts it is about, in the front view (else
    isometric, side, top); for a question about the whole product, the middle of the product. Parts drawn solid are
    preferred to dashed ones. -> dict(x, y, view, part, name) as fractions of the sheet from its top-left corner (the same
    way markers are kept; hidden = the part is drawn dashed there, behind another), or None: no part map (a drawing made before it), an unknown question, or nothing of it on the sheet."""
    if not parts or not key:
        return None
    key = str(key).split(":")[0].strip().lower()
    if key not in TOPICS:
        return None
    seen = [q for q in parts if q.get("kind") not in SKIP and q.get("box")]
    pats = TOPICS[key]
    for view in PIN_VIEWS:
        here = [q for q in seen if q.get("view") == view]
        if not here:
            continue
        if pats is None:
            hit = [q for q in here if not q.get("hidden")] or here
            x, y = _centre([q["box"] for q in hit])
            return dict(x=x, y=y, view=view, part="", hidden=False, name="The product (%s)" % VIEWS.get(view, view))
        for pat in pats:
            hit = [q for q in here if re.match(pat, q["part"])]
            if not hit:
                continue
            solid = [q for q in hit if not q.get("hidden")] or hit
            if key in GROUPS:
                x, y = _centre([q["box"] for q in solid])
                return dict(x=x, y=y, view=view, part="", hidden=False, name="%s (%s)" % (GROUPS[key], VIEWS.get(view, view)))
            # one pin for the group, on its first member (the first drawer, the first shutter ...), not between two
            first = min(solid, key=lambda q: (q["box"][1], q["box"][0]))
            x, y = _clear_spot(parts, first)
            return dict(x=x, y=y, view=view, part=first["part"], hidden=bool(first.get("hidden")), name="%s (%s)" % (plain_name(first["part"]), VIEWS.get(view, view)))
    return None
