"""Reads one order line as Encore writes it ("Label : value" lines) and lists what must be asked before drawing.
Deterministic: no AI here. Claude is added later only for free text this cannot read."""
import re

SIZE = re.compile(r"L\s*(\d+)\s*[xX*,]?\s*D\s*(\d+)\s*[xX*,]?\s*H\s*(\d+)", re.I)
# product type from the line's name, first match wins (a conference table is checked before "Vertex" means a director table)
FAMILIES = (("kitchen", (r"kitchen",)),                                  # modular kitchen (engines v17, Encore kitchen standard)
            ("conference", (r"conference", r"meeting\s+table", r"board\s*room")),
            ("pedestal", (r"pedestal",)), ("workstation", (r"workstation", r"work\s+station")),
            ("planter", (r"planter",)),                                   # planter storage ESP 02 (engines #46): before storage
            ("storage", (r"storage", r"cabinet", r"almirah")),
            ("manager_table", (r"director", r"manager", r"executive\s+table", r"vertex")),
            ("centre_table", (r"cent(?:re|er)\s+table", r"coffee\s+table")), ("side_table", (r"side\s+table",)),
            ("desk", (r"\bdesk\b", r"office\s+table")))
# the product-type question: what the user sees -> the type (only types with an approved template, plus conference tables)
TYPE_OPTIONS = (("Workstation", "workstation"), ("Storage", "storage"), ("Pedestal", "pedestal"),
                ("Planter storage", "planter"), ("Director / manager table (Vertex, with side unit)", "manager_table"), ("Desk (panel legs)", "desk"),
                ("Centre table", "centre_table"), ("Side table", "side_table"), ("Conference table", "conference"),
                ("Modular kitchen (straight wall)", "kitchen"))
UNIT_DEFAULT = "L900 D400 H750"
# the frame of a table (issue #122): read from the Frame / under structure / legs lines and the name, never guessed
FRAME_KEYS = ("frame", "under structure", "understructure", "legs", "leg", "base", "metal frame", "ms frame")
METAL = re.compile(r"\bm\.?s\b|metal|steel|powder[\s-]*coat|\bpipe\b|[cu][\s-]*leg|loop[\s-]*leg|tilted", re.I)
LEGS = (("tilted", r"tilted"), ("loop", r"loop[\s-]*leg"), ("c", r"\bc[\s-]*legs?\b"))
LEG_NAMES = {"c": "C leg", "loop": "loop leg", "tilted": "tilted leg"}


ROUND_SIZE = (re.compile(r"(?:dia(?:meter)?|ø|Ø)\s*\.?\s*(\d{3,4})\s*(?:mm)?\s*[x×*,]?\s*(?:h(?:eight)?\s*)?(\d{3,4})", re.I),
              re.compile(r"(\d{3,4})\s*(?:mm)?\s*(?:dia(?:meter)?|ø|Ø)\s*[x×*,]?\s*(?:h(?:eight)?\s*)?(\d{3,4})", re.I),
              re.compile(r"(?<![\w])D\s*(\d{3,4})\s*(?:mm)?\s*[x×*,]?\s*H\s*(\d{3,4})(?![\d])", re.I))


def size_of(text):
    """(L, D, H) in mm, or None. A round top given by its diameter and height ("Dia 1050 x H750", "1050 dia x 750",
    "D1050 H750" with no L) reads as (dia, dia, H) (engines #64, round meeting tables)."""
    m = SIZE.search(text or "")
    if m:
        return tuple(int(v) for v in m.groups())
    for rx in ROUND_SIZE:
        r = rx.search(text or "")
        if r and not re.search(r"(?<![\w])L\s*\d{3,4}", text or "", re.I):
            d, h = int(r.group(1)), int(r.group(2))
            return (d, d, h)
    return None


PLANTER_STYLES = ("Straight", "Curved ends", "Open shelf in the middle")


def planter_style(name, description=""):
    """engines #46 style: "straight" | "curved" | "open_shelf", or "" when the line does not say."""
    low = ("%s %s" % (name or "", description or "")).lower()
    if re.search(r"curved|round(ed)?\s+ends?|half[\s-]*round", low):
        return "curved"
    if re.search(r"open\s+(shelf|bay|centre|center|middle)", low):
        return "open_shelf"
    if re.search(r"straight|rectangular", low):
        return "straight"
    return ""


def planter_plants(name, description=""):
    low = ("%s %s" % (name or "", description or "")).lower()
    return "artificial" if re.search(r"artificial|faux", low) else "live" if re.search(r"\blive\b|real\s+plants?|natural\s+plants?", low) else ""


SIZE_ANY = re.compile(r"(\d{2,5})\s*(?:mm)?\s*(?:[xX*×,]|by)\s*(\d{2,5})\s*(?:mm)?\s*(?:[xX*×,]|by)\s*(\d{2,5})", re.I)
SIZE_RANGE = (150, 6000)                                                 # mm: a size outside this is a typing slip, asked again


def size_answer(text):
    """A typed size -> (L, D, H) or None. Reads "L2400 D1000 H750", "2400x1000x750mm", "2400 x 1000 x 750", "600*600*1200".
    None when no size is in it ("standard size") or a value is outside SIZE_RANGE ("120 D400 H900": 120 is a slip): the
    size question is then asked again, never guessed (issue: size answers not read, 2 Dec 2026)."""
    m = SIZE.search(text or "") or SIZE_ANY.search(text or "")
    if not m:
        return None
    v = tuple(int(x) for x in m.groups())
    return v if all(SIZE_RANGE[0] <= x <= SIZE_RANGE[1] for x in v) else None


SIZE_KEYS = ("size", "unit")                                             # questions whose answer must be a size


def fmt(size):
    return "L%d D%d H%d" % size


def kitchen_run(fields, run):
    """The run of modules a kitchen line gives ("base units: 600 sink, 800, 800, 800"), as written; "" when not given."""
    return next((v for k, v in fields.items() if re.fullmatch(r"%s(\s+(units?|run|cabinets?))?" % run, k)), "")


def frame(name, fields):
    """-> dict(text, metal, leg, pipe, coat) for the table's frame, or {} when the line says nothing about a frame (panel legs
    as before). leg: "c" | "loop" | "tilted" | "" (a metal frame whose leg type is not one the engines know); pipe: (a, b) mm."""
    text = "; ".join(fields[k] for k in FRAME_KEYS if fields.get(k))
    coat = fields.get("powder coating") or fields.get("powder coat") or fields.get("frame colour") or fields.get("frame color") or ""
    both = "%s %s" % (name or "", text)
    if re.search(r"panel[\s-]*legs?", both, re.I) or not (METAL.search(both) or coat):
        return {}
    leg = next((k for k, rx in LEGS if re.search(rx, both, re.I)), "")
    p = re.search(r"(\d{2,3})\s*(?:mm)?\s*[xX*×]\s*(\d{2,3})\s*(?:mm)?", text)
    return dict(text=text or name, metal=True, leg=leg, pipe=tuple(sorted(int(v) for v in p.groups())) if p else None, coat=coat)


def frame_text(fr):
    """What the Specify page shows as read, e.g. "C leg, MS pipe 40 x 40, powder coated White 9010 Satin"."""
    if not fr:
        return ""
    out = [LEG_NAMES.get(fr["leg"], "metal frame, leg type not known")]
    if fr.get("pipe"):
        out.append("MS pipe %d x %d" % tuple(fr["pipe"]))
    if fr.get("coat"):
        out.append("powder coated %s" % fr["coat"])
    return ", ".join(out)


# ---- every line of the description gets a status (issue #129) ----------------------------------------------------------
# read: the desk uses it (said = what it was read as) | set_aside: not for the drawing (said = the reason) |
# unclear: not understood; asked back in its own words ("What does this line mean?") unless another question covers it.
LINE_OPTIONS = ["Frame", "Finish", "Hardware", "Size", "Something else", "Ignore this line"]
NOTED = ("Frame", "Finish", "Hardware", "Size")                          # answers that go into the drawing notes as they are
IGNORE = "Ignore this line"
SET_ASIDE = ((r"deliver|dispatch", "delivery"), (r"install", "installation"), (r"transport|freight|shipping|cartage|carriage", "transport"),
             (r"\bgst\b|\btax|\bhsn\b|\bsac\b", "tax"), (r"\bprice|\brate\b|\bamount\b|\bcost\b|\brs\.?\s|₹|discount", "price"),
             (r"warrant|guarant", "warranty"), (r"payment|advance|validity|\bterms\b", "terms"), (r"packing|packaging", "packing"))
NUMS = {"no": 0, "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8}
_N = r"(?<![\w.])(\d{1,2}|no|zero|one|two|three|four|five|six|seven|eight)"        # a count on the same line, never a size (H750)
DRAWERS_N = re.compile(_N + r"[ \t]*(?:nos?\.?[ \t]*)?(?:equal[ \t]+|deep[ \t]+|shallow[ \t]+)?drawers?\b", re.I)
SHUTTERS_N = re.compile(_N + r"[ \t]*(?:nos?\.?[ \t]*)?(?:equal[ \t]+)?(?:shutters?|doors?)\b", re.I)
# drawers above / below the shutters in one bay: storage_combo puts bays side by side only (issue #144)
STACKED = re.compile(r"(drawers?|shutters?|doors?)\s+(over|above|below|under|beneath|on\s+top\s+of)\b", re.I)
SHELVES_N = re.compile(_N + r"[ \t]*(?:nos?\.?[ \t]*)?(?:adjustable[ \t]+|fixed[ \t]+)?shel(?:f|ves)\b", re.I)
# words that make a line part of the product, so it is never taken as the area
PRODUCT_WORDS = re.compile(r"\b(drawers?|shel(?:f|ves)|shutters?|doors?|hinges?|handles?|locks?|legs?|frame|top|glass|colou?r|finish|laminate|"
                           r"veneer|fabric|edge\s*band|board|ply|mdf|wood(?:en)?|metal|steel|ms|powder|grommet|cable|wire|socket|lights?|"
                           r"mirror|castors?|wheels?|mm)\b", re.I)
SHUTTERS = re.compile(r"shutter|\bdoors?\b|hinge", re.I)
OPEN = re.compile(r"\bopen\s+(?:shel|bay|unit|niche|compartment)", re.I)


def _num(word):
    w = word.lower()
    return int(w) if w.isdigit() else NUMS.get(w)


def set_aside_reason(text):
    """'delivery' | 'installation' | ... when a line or label is not for the drawing, else ''."""
    return next((why for rx, why in SET_ASIDE if re.search(rx, text or "", re.I)), "")


def storage_parts(name, description, fields=None):
    """What a storage is made of, from its name and every line of its description:
    dict(drawers: n | None (drawers, count not given) | 0 (no drawers), shutters: bool, open: bool, shelves: n | None,
    shutter_n: n | None (count not given), first: "drawers" | "shutters" (named first), stacked: bool (one above the other))."""
    fields = fields or {}
    text = "%s\n%s" % (name or "", description or "")
    dn = [_num(m.group(1)) for m in DRAWERS_N.finditer(text)]
    has_dr = bool(re.search(r"drawer", text, re.I))
    sh = fields.get("shelves", "")
    sn = [_num(m.group(1)) for m in SHELVES_N.finditer(text)]
    shelves = int(re.search(r"\d+", sh).group()) if re.search(r"\d+", sh) else (_num(sh.split()[0]) if sh.split() and _num(sh.split()[0]) is not None else None)
    if shelves is None and sn:
        shelves = sn[0]
    if shelves is None and re.search(r"(without|no)\s+shel", text, re.I):
        shelves = 0
    drawers = (dn[0] if dn else None) if has_dr else 0
    if re.search(r"drawers?\s+only|all\s+drawers?|only\s+drawers?", text, re.I) and drawers == 0:
        drawers = None
    shn = [_num(m.group(1)) for m in SHUTTERS_N.finditer(text)]
    d_at, s_at = re.search(r"drawer", text, re.I), re.search(r"shutter|\bdoors?\b", text, re.I)
    first = "shutters" if s_at and (not d_at or s_at.start() < d_at.start()) else "drawers"
    # issue #144: a hinge in the hardware list alone does not add shutters to a storage whose fronts are named as drawers
    shutters = bool(re.search(r"shutter|\bdoors?\b", text, re.I)) or (bool(SHUTTERS.search(text)) and drawers == 0)
    return dict(drawers=drawers, shutters=shutters, open=bool(OPEN.search(text)), shelves=shelves,
                shutter_n=shn[0] if shn else None, first=first, stacked=bool(STACKED.search(text)))


def all_drawers(parts):
    """A storage that is only drawers: no shutters, no open bay."""
    return parts["drawers"] != 0 and not parts["shutters"] and not parts["open"]


def line_key(text):
    import hashlib
    return "line:" + hashlib.sha1(" ".join(text.lower().split()).encode()).hexdigest()[:10]


HW_ITEMS = (("channels", r"channel|slide|runner"), ("hinges", r"hinge"), ("handles", r"handle"), ("lock", r"\block"),
            ("buffers", r"buffer"))


def hardware_items(v):
    """"Telescopic channel Normal, Hinges (Soft close), Handle (Aluminium), Lock" -> [("channels", "telescopic, normal"),
    ("hinges", "soft close"), ("handles", "aluminium"), ("lock", "")]: each item keeps its own words (issue #144)."""
    out = []
    for item in re.split(r"[,;\n]|\s+and\s+|\s+&\s+", v or ""):
        item = item.strip(" .")
        w = next(((w, rx) for w, rx in HW_ITEMS if re.search(rx, item, re.I)), None)
        if not w:
            continue
        rest = re.sub(r"\b(%s)\w*" % w[1], " ", item, flags=re.I)
        rest = ", ".join(x.lower() for x in re.split(r"[()\s]*\s[()\s]*|[()]", rest.strip(" ()")) if x.strip(" ()"))
        rest = re.sub(r"\bsoft, (clos\w*)", r"soft \1", rest)
        out.append((w[0], rest))
    return out


def _hardware_said(v, name, description):
    items = hardware_items(v)
    words = ["%s (%s)" % (w, a) if a else w for w, a in items]
    out = "hardware" + (": %s" % "; ".join(words) if words else "") + ". The approved hardware list of this product is drawn"
    from .spec import soft_close_channels
    if soft_close_channels(name, description) and not any(w == "channels" for w, _ in items):
        out += "; soft-close channels"
    return out


def _field_status(k, v, family, name, description, fr, sp):
    """-> (status, said, ask) for one 'Label : value' line. ask: the line is asked back when not understood."""
    unused = ("set_aside", "not used on this product's drawing", False)
    if k in ("note", "custom"):
        return "read", "a note: asked below what it means for the drawing", False
    why = set_aside_reason(k)
    if why:
        return "set_aside", "%s: not part of the drawing" % why, False
    if k == "size":
        s = size_of(v)
        return ("read", "size %s" % fmt(s), False) if s else ("unclear", "no size found in it (the size is asked below)", False)
    if k in ("area", "location"):
        return "read", "area: %s" % v, False
    if k in ("laminate",):
        return "read", "laminate: %s" % v, False
    if k == "fabric":
        return ("read", "fabric: %s" % v, False) if family == "workstation" else unused
    if k in ("edge band", "edgeband"):
        return "read", "edge band: %s" % v, False
    if k == "material":
        if family in ("storage", "pedestal", "planter"):
            t = re.search(r"(\d+)\s*mm", v, re.I)
            return "read", "board %s" % ("%s mm thick" % t.group(1) if t else "(the template's thickness)"), False
        return unused
    if k in ("table top", "top"):
        if family in ("workstation", "manager_table", "desk", "kitchen"):
            t = re.search(r"(\d+)\s*mm", v, re.I)
            return "read", "top %s" % ("%s mm thick" % t.group(1) if t else "(the template's thickness)"), False
        return unused
    if k in FRAME_KEYS or k in ("powder coating", "powder coat", "frame colour", "frame color"):
        if family == "desk" and fr:
            return "read", "frame: %s" % frame_text(fr), False
        if family in ("workstation", "manager_table") and k == "under structure":
            p = re.search(r"(\d+)\s*[*xX]\s*(\d+)", v)
            return "read", "frame pipe %s x %s" % p.groups() if p else "frame (the template's pipe)", False
        if family in ("workstation", "manager_table") and k in ("powder coating", "powder coat"):
            if re.search(r"black", v, re.I):                              # every approved template draws black powder coat
                return "read", "frame powder coat: %s" % v, False
            return "unclear", "the approved template draws black powder coat; this line says %s" % v, True
        return unused
    if k == "raceway length":
        return ("read", "raceway length %s" % v, False) if family == "workstation" else unused
    if k in ("electrical provision", "electrical"):
        return ("read", "electrical: %s (the approved template's cable manager)" % v, False) if family in ("workstation", "manager_table") else unused
    if k == "side unit":
        if family != "manager_table":
            return unused
        return ("read", "side unit %s" % fmt(size_of(v)), False) if size_of(v) else ("unclear", "no side unit size in it (asked below)", False)
    if k in ("hardware", "fittings"):
        return "read", _hardware_said(v, name, description), False
    if k in ("shelves", "shelf"):
        if family != "storage":
            return unused
        return ("read", "%s shel%s" % (sp["shelves"], "f" if sp["shelves"] == 1 else "ves"), False) if sp and sp["shelves"] is not None \
            else ("unclear", "no shelf count in it (asked below)", False)
    if k in ("drawers", "drawer"):
        if family in ("storage", "pedestal"):
            n = sp["drawers"] if sp else None
            return "read", "%s drawer%s" % (n, "" if n == 1 else "s") if n else "drawers", False
        return unused
    if k in ("shutters", "shutter", "doors"):
        return ("read", "shutters", False) if family in ("storage", "pedestal") else unused
    if k == "hinge":
        return ("read", "hinge side: %s" % v, False) if family in ("pedestal", "manager_table") else unused
    if family == "kitchen" and (k in ("handles", "accessories") or re.fullmatch(r"(base|wall)(\s+(units?|run|cabinets?))?", k)):
        return "read", "%s: %s" % (k, v), False
    return "unclear", "the desk does not know this label", True


def _loose_status(s, name, family, size, sp):
    """-> (status, said, ask) for a line with no 'Label :'; None when it may be the area."""
    if " ".join(s.lower().split()) in " ".join((name or "").lower().split()):
        return "read", "the product name", False
    why = set_aside_reason(s)
    if why:
        return "set_aside", "%s: not part of the drawing" % why, False
    if size_of(s):
        return "read", "size %s" % fmt(size_of(s)), False
    if family == "storage" and (DRAWERS_N.search(s) or SHELVES_N.search(s) or re.fullmatch(r"(all\s+)?drawers?(\s+only)?", s.strip(" ."), re.I)):
        bits = []
        if sp["drawers"]:
            bits.append("%d drawer%s" % (sp["drawers"], "" if sp["drawers"] == 1 else "s"))
        elif sp["drawers"] is None:
            bits.append("drawers")
        if SHELVES_N.search(s) and sp["shelves"] is not None:
            bits.append("%d shel%s" % (sp["shelves"], "f" if sp["shelves"] == 1 else "ves"))
        if SHUTTERS.search(s):
            bits.insert(0, "shutters")
        return "read", ", ".join(bits) or "storage layout", False
    if family == "pedestal" and re.search(r"hinge", s, re.I) and re.search(r"\b(left|right)\b", s, re.I):
        return "read", "hinge side: %s" % re.search(r"\b(left|right)\b", s, re.I).group(1).lower(), False
    from .spec import soft_close_channels
    if soft_close_channels(s):
        return "read", "soft-close channels", False
    if re.fullmatch(r"(handle[\s-]*less|no\s+handles?|gola(\s+profile)?)(\s+(design|shutters?|fronts?))?", s.strip(" ."), re.I):
        return "read", "handleless fronts (a note, not the area)", False      # Kushal 8-Dec-2026: "Handleless" is not an area
    return None


def read_line(name, description):
    """-> dict(family, size, fields {label: value}, area, notes [..], questions [dict(key, text, options)], frame,
    lines [dict(text, status, said, key)], storage)"""
    fields, raw_lines = {}, []
    for raw in (description or "").splitlines():
        s = raw.strip()
        if not s:
            continue
        if ":" in s:
            k, v = s.split(":", 1)
            k = " ".join(k.split()).lower()
            fields[k] = v.strip().rstrip(".")
            raw_lines.append((s, k, fields[k]))
        else:
            raw_lines.append((s, None, None))
    low = name.lower()
    family = next((f for f, keys in FAMILIES if any(re.search(k, low) for k in keys)), "other")
    sp = storage_parts(name, description, fields) if family == "storage" else None
    fr = frame(name, fields) if family == "desk" else {}
    lines, area, loose_size = [], "", None
    for s, k, v in raw_lines:
        if k is not None:
            st, said, ask = _field_status(k, v, family, name, description, fr, sp)
            if k in ("area", "location") and not area:
                area = v
        else:
            got = _loose_status(s, name, family, None, sp)
            if got is None and not area and not PRODUCT_WORDS.search(s):
                area, got = s, ("read", "area: %s" % s, False)
            elif got is None:
                got = ("unclear", "the desk could not read this line", True)
            st, said, ask = got
            if st == "read" and size_of(s) and loose_size is None:
                loose_size = size_of(s)
        lines.append(dict(text=s, status=st, said=said, key=line_key(s) if ask else ""))
    title_size, body_size = size_of(name), size_of(fields.get("size", "")) or loose_size
    size = body_size or title_size
    qs = []
    if title_size and body_size and title_size != body_size:
        diff = [("L", "D", "H")[i] for i in range(3) if title_size[i] != body_size[i]]
        qs.append(dict(key="size", text="The title says %s and the size line says %s (%s differs). Which is correct?" % (fmt(title_size), fmt(body_size), ", ".join(diff)),
                       options=[fmt(title_size), fmt(body_size)]))
    if not size and family != "kitchen":                                  # a kitchen's size comes from its module runs
        qs.append(dict(key="size", text="No size found on this line. What is the size (L, D, H in mm)?", options=[]))
    note = fields.get("note") or fields.get("custom")
    if note:
        qs.append(dict(key="note", text='The note says "%s". What does it mean for the drawing?' % note, options=[]))
    if family == "storage":                                              # issue #129: shelves only where there are shutters or open bays
        if all_drawers(sp):
            if not sp["drawers"]:
                qs.append(dict(key="drawers", text="This storage is all drawers. How many drawers?", options=["2", "3", "4"]))
        else:
            if sp["drawers"] is None and sp["shutters"]:                 # issue #144: drawers and shutters, drawer count not given
                qs.append(dict(key="drawers", text="This storage has drawers and shutters. How many drawers?", options=["1", "2", "3", "4"]))
            if sp["shelves"] is None:
                qs.append(dict(key="shelves", text="How many shelves inside?", options=["0", "1", "2"]))
    if family == "planter":                                              # engines #46: style from the line, plants asked on every job
        if not planter_style(name, description):
            qs.append(dict(key="style", text="Which planter storage?", options=list(PLANTER_STYLES)))
        if not planter_plants(name, description):
            qs.append(dict(key="plants", text="Artificial or live plants? (live: water-resistant planter board)", options=["Artificial", "Live"]))
    if family == "pedestal" and "shutter" in low and not _hinge_side(fields, description):
        qs.append(dict(key="hinge", text="Which side is the shutter hinged?", options=["Left", "Right"]))
    if family == "manager_table" and not size_of(fields.get("side unit", "")):
        qs.append(dict(key="unit", text="What is the size of the side unit (L, D, H in mm)?", options=[UNIT_DEFAULT]))
    if family == "kitchen":                                              # only what the Encore kitchen standard doesn't decide
        if not kitchen_run(fields, "base"):
            qs.append(dict(key="base_run", text="Base units, left to right, in mm (300 / 450 / 600 / 800 / 900; write \"sink\" after the sink unit), "
                           "for example: 600 sink, 800, 800, 800", options=[]))
        if not kitchen_run(fields, "wall"):
            qs.append(dict(key="wall_run", text="Wall (overhead) units, left to right, in mm, for example: 600, 800, 800, 800. Or none.", options=["None"]))
        if not fields.get("handles"):                                     # Kushal: handles as per client, ask every order
            qs.append(dict(key="handles", text="Handles on which units?", options=["Base and wall", "Base only", "Wall only", "None"]))
    if family == "other":
        qs.append(dict(key="family", text="I could not tell the product type from the name. Which product is this?", options=[t for t, _ in TYPE_OPTIONS] + ["None of these"]))
    seen = set()
    for x in lines:                                                      # a line not understood: asked back in its own words
        if x["key"] and x["key"] not in seen:
            seen.add(x["key"])
            qs.append(dict(key=x["key"], text='What does this line mean? "%s"' % x["text"], options=list(LINE_OPTIONS)))
    hinge = _hinge_side(fields, description) if family == "pedestal" else ""
    return dict(family=family, size=size, fields=fields, area=area, notes=[note] if note else [], questions=qs, frame=fr, lines=lines, storage=sp,
                hinge=hinge)


def _hinge_side(fields, description):
    """'left' | 'right' | '' from a Hinge line or a line that says which side is hinged."""
    for text in [fields.get("hinge", "")] + [l for l in (description or "").splitlines() if re.search(r"hinge", l, re.I)]:
        m = re.search(r"\b(left|right)\b", text or "", re.I)
        if m:
            return m.group(1).lower()
    return ""


def account(read, questions):
    """The lines for the "Description: what the desk understood" box, with the answers to the line questions applied.
    questions = the product's Question rows (or objects with key, answer, answered_by, checked_by, id).
    -> [dict(text, status, said, q)]: status read | set_aside | unclear; q = the line's question, if any."""
    by = {q.key: q for q in questions or []}
    out = []
    for x in (read or {}).get("lines") or []:
        q = by.get(x.get("key") or "")
        st, said = x["status"], x["said"]
        if q is not None and q.answer:
            if q.answer == IGNORE:
                st, said = "set_aside", "ignored by %s" % (q.answered_by or "the desk")
            elif q.answer in NOTED:
                st, said = "read", "%s, by %s: in the drawing notes" % (q.answer.lower(), q.answered_by or "the desk")
            else:
                st, said = "read", "%s, by %s: in the drawing notes, to be checked by hand before issue" % (
                    q.answer if q.answer != "Something else" else "something else", q.answered_by or "the desk")
        elif x["status"] == "unclear" and x.get("key") and q is None:
            said += " (not asked: this product is issued)" if x["key"] else ""
        out.append(dict(x, status=st, said=said, q=q))
    return out


def line_notes(read, answers):
    """The drawing notes from the description (issue #129): the Note line with its answer, and every line asked back and
    answered (not ignored). Production sees them on the sheet. -> [str]"""
    out = []
    note = (read.get("notes") or [""])[0] if read else ""
    if note:
        a = (answers.get("note") or "").strip()
        out.append("NOTE: %s%s" % (note, " - %s" % a if a and a.lower() != note.lower() else ""))
    for x in (read or {}).get("lines") or []:
        a = (answers.get(x.get("key") or "") or "").strip()
        if not a or a == IGNORE:
            continue
        out.append("%s: %s" % (a.upper(), x["text"]) if a in NOTED else x["text"] if a == "Something else" else "%s (%s)" % (x["text"], a))
    return out


def needs_hand_check(read, questions):
    """Lines answered "Something else" (or with a typed meaning) that nobody has checked by hand yet. -> [Question]"""
    keys = {x["key"] for x in (read or {}).get("lines") or [] if x.get("key")}
    return [q for q in questions or [] if q.key in keys and q.answer and q.answer not in NOTED and q.answer != IGNORE
            and not getattr(q, "checked_by", "")]
