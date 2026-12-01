"""Automatic checks of an AI bridge drawing (issue #95). They run when the bridge drawing is made; a failure blocks issue until
the drawing is made again. The engine's own checks (no clashes, true-view isometric) run as for any drawing.

  - overall sizes add up: the size written on the sheet (L x D x H) is the size of the parts drawn;
  - the bill of material matches the drawing: every board part of the drawing is a cut panel in the BOM, and nothing else;
  - the sheet is Encore's landscape sheet with a filled title block (product, size, client, revision, status);
  - every size the user gave appears on the drawing (as a part's size or a distance between parts).
Each check -> dict(title, ok, note)."""
import itertools, re

TOL = 1.0
ACC_NAME = re.compile(r"led|light|profile|glass|lock|handle|knob|hinge|channel|runner|basket|rail|bracket|support|stud|pin|driver|strip|clip|cleat", re.I)
FRONTS = re.compile(r"shutter|door|drawer|handle|knob", re.I)          # counted from the fronts (hinges, channels, handles)


def _stem(name):
    """"glass_shelf", "glass_support_3", "support_L" -> the item it is ("glass support", "support")."""
    s = re.sub(r"[_\s-]*(\d+|l|r|left|right|front|back|top|bottom|a|b)$", "", name.strip().lower())
    s = re.sub(r"[_\s-]*(\d+|l|r|left|right|front|back|top|bottom)$", "", s)
    return " ".join(s.replace("_", " ").split())


def drawn_items(blocks, base=()):
    """Every part of the bridge drawing that is new or changed against the engine's own parts (base) and is not cut from board:
    glass, LED / light profiles, supports, studs, locks, brackets ... (fronts are counted separately). -> [dict(stem, n, dims,
    label)] grouped by what it is, so 4 glass supports are one line "x4". (Kushal's retest 30-Nov-2026: a glass shelf that
    replaced a base shelf, or parts named "support", were missed.)"""
    was = {b["name"]: (tuple(round(v) for v in b["box"]), b.get("mat", "board")) for b in base}
    groups = {}
    for b in blocks:
        if FRONTS.search(b["name"]):
            continue
        if was.get(b["name"]) == (tuple(round(v) for v in b["box"]), b.get("mat", "board")):
            continue                                                   # the engine's own part, unchanged
        if not (b.get("mat") in ("acc", "ms") or ACC_NAME.search(b["name"])):
            continue                                                   # a board part: on the cut list, not here
        d = sorted((round(b["box"][i + 3] - b["box"][i]) for i in range(3)), reverse=True)
        st = _stem(b["name"]) or b["name"]
        g = groups.setdefault(st, dict(stem=st, n=0, dims=d))
        g["n"] += 1
    out = []
    for st, g in groups.items():
        L, W, T = g["dims"]
        if "glass" in st and "support" not in st and "stud" not in st:
            label = "%s %d x %d, %d mm thick" % (st.capitalize(), L, W, T)
        elif re.search(r"led|light|profile|strip", st):
            label = "%s %d x %d, length %d mm" % (st.capitalize().replace("Led", "LED"), W, T, L)
        else:
            label = "%s %d x %d x %d" % (st.capitalize(), L, W, T)
        out.append(dict(g, label=label))
    if any(re.search(r"led|light", g["stem"]) for g in out):
        out.append(dict(stem="led driver", n=1, dims=[0, 0, 0], label="LED driver (to suit the LED profile)", needed_by="LED"))
    return out


def _listed(stem, words):
    w = _words(stem)
    return bool(w) and w <= words


def hinges_for(height):
    """Hinges per shutter by its height (the engine's rule): 2 up to 900, 3 up to 1200, 4 up to 2400, 5 above."""
    return next(k for hmax, k in ((900, 2), (1200, 3), (2400, 4), (99999, 5)) if height <= hmax)


def _words(s):
    return {w for w in re.findall(r"[a-z]{3,}", (s or "").lower()) if w not in ("the", "and", "with", "mm", "shelf", "side", "top", "front", "back")}





def _bbox(blocks):
    bs = [b["box"] for b in blocks if b.get("overall", True)] or [b["box"] for b in blocks]   # the engine's overall size: feet in, handles out
    return [round(max(b[i + 3] for b in bs) - min(b[i] for b in bs)) for i in range(3)]


def sizes_add_up(blocks, product_code):
    if not blocks:
        return dict(title="Overall sizes add up", ok=False, note="The drawing has no parts")
    got = _bbox(blocks)
    want = [int(x) for x in re.findall(r"\d+", product_code or "")[:3]]
    ok = len(want) == 3 and all(abs(a - b) <= TOL for a, b in zip(got, want))
    return dict(title="Overall sizes add up", ok=ok,
                note="" if ok else "The sheet says %s but the parts measure %d x %d x %d" % (product_code or "no size", *got))


def boards(blocks):
    """The board parts that are cut from board: their thickness is 8 to 40 mm."""
    out = []
    for b in blocks:
        if b.get("mat") != "board":
            continue
        d = sorted(b["box"][i + 3] - b["box"][i] for i in range(3))
        if d[0] > 0:
            out.append((b["name"], round(d[0]), round(d[2]), round(d[1])))
    return out


def bom_matches(blocks, bom_panels):
    """bom_panels = number of panel pieces for one product in the BOM (None when no BOM could be made)."""
    want = len([b for b in boards(blocks) if 8 <= b[1] <= 40])
    if bom_panels is None:
        return dict(title="Bill of material matches the drawing", ok=False, note="The bill of material could not be made")
    ok = bom_panels == want
    return dict(title="Bill of material matches the drawing", ok=ok,
                note="" if ok else "The drawing has %d board parts, the bill of material %d" % (want, bom_panels))


def sheet_format(pdf, spec):
    """Encore's sheet (A3 / A4 landscape, as the engine draws it) with a filled title block: product name, size, client,
    revision and status. The engine writes the sheet's text as outlines, so the title block is read from the product file."""
    why = []
    try:
        import pymupdf
        with pymupdf.open(pdf) as doc:
            r = doc[0].rect
            if not (len(doc) >= 1 and r.width > r.height and abs(r.width / r.height - 1.414) < 0.02):
                why.append("the sheet is not Encore's landscape sheet")
    except Exception:
        why.append("the sheet could not be opened")
    it, dr, cl = spec.get("item") or {}, spec.get("drawing") or {}, spec.get("client") or {}
    for label, v in (("product name", it.get("product_name")), ("size", it.get("product_code")), ("client", cl.get("company")),
                     ("revision", dr.get("rev")), ("status", dr.get("status"))):
        if not str(v or "").strip():
            why.append("no %s in the title block" % label)
    return dict(title="Sheet format and title block", ok=not why, note="; ".join(why))


def _distances(blocks):
    out = set()
    for i in range(3):
        edges = sorted({round(v, 1) for b in blocks for v in (b["box"][i], b["box"][i + 3])})
        for a, c in itertools.combinations(edges, 2):
            out.add(round(c - a))
    return out


def dimensions(dxf):
    """The lengths (mm, at full size) of the dimension lines on the engine's DXF. None when it can't be read."""
    try:
        import ezdxf
        doc = ezdxf.readfile(dxf)
        return {round(e.get_measurement() * e.override().get("dimlfac", 1.0)) for e in doc.modelspace().query("DIMENSION")}
    except Exception:
        return None


def user_sizes(blocks, sizes, dxf=None):
    """Every size the user gave is drawn AND has a dimension line on the sheet (Kushal 30-Nov-2026): until the engine's blocks
    dimensions (encore-engines #50) are approved, a size that is only drawn fails, so the hand check adds it."""
    have = _distances(blocks)
    sizes = [s for s in dict.fromkeys(sizes) if s >= 10]
    missing = [s for s in sizes if not any(abs(s - h) <= TOL for h in have)]
    dims = dimensions(dxf) if dxf else None
    undim = [s for s in sizes if s not in missing and dims is not None and not any(abs(s - h) <= TOL for h in dims)]
    why = (["Not found on the drawing: %s mm" % ", ".join("%g" % s for s in missing)] if missing else []) + \
          (["%s drawn but not dimensioned: add it by hand or wait for engine #50" % ", ".join("%g" % s for s in undim)] if undim else [])
    if dxf and dims is None:
        why.append("the drawing's dimension lines could not be read")
    return dict(title="Every size you gave is drawn and dimensioned", ok=not why, note="; ".join(why))


def hardware_listed(blocks, spec, base=()):
    """The hardware list follows the drawing (Kushal 30-Nov-2026): the hinge count is the count for the shutters drawn, and
    every non-board part the AI drew or changed (glass shelf, supports, LED profile and its driver, lock ...) is on the list."""
    hw = " ".join((h.get("desc") or "") for h in spec.get("hardware") or [])
    why = []
    shutters = [b for b in blocks if re.search(r"shutter|door", b["name"], re.I) and b.get("mat", "board") == "board"]
    want = sum(hinges_for(b["box"][5] - b["box"][2]) for b in shutters)
    got = sum(int(n) for n in re.findall(r"hinges?\s*x\s*(\d+)", hw, re.I))
    if want != got:
        why.append("%d shutter%s need %d hinges, the list says %d" % (len(shutters), "" if len(shutters) == 1 else "s", want, got))
    words = _words(hw)
    for g in drawn_items(blocks, base):
        if not _listed(g["stem"], words):
            why.append("%s is drawn but not on the hardware list" % g["label"])
    return dict(title="Hardware list follows the drawing", ok=not why, note="; ".join(why))


def run(blocks, spec, pdf, bom_panels, sizes, dxf=None, base=()):
    return [sizes_add_up(blocks, (spec.get("item") or {}).get("product_code")), bom_matches(blocks, bom_panels), sheet_format(pdf, spec),
            user_sizes(blocks, sizes, dxf), hardware_listed(blocks, spec, base)]


def passed(checks):
    return bool(checks) and all(c["ok"] for c in checks)
