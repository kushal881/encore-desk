"""Automatic checks of an AI bridge drawing (issue #95). They run when the bridge drawing is made; a failure blocks issue until
the drawing is made again. The engine's own checks (no clashes, true-view isometric) run as for any drawing.

  - overall sizes add up: the size written on the sheet (L x D x H) is the size of the parts drawn;
  - the bill of material matches the drawing: every board part of the drawing is a cut panel in the BOM, and nothing else;
  - the sheet is Encore's landscape sheet with a filled title block (product, size, client, revision, status);
  - every size the user gave appears on the drawing (as a part's size or a distance between parts) with a dimension line.
Each check -> dict(title, ok, note)."""
import collections, itertools, re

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
        g = groups.setdefault(st, dict(stem=st, n=0, dims=d, names=[]))
        g["n"] += 1
        g["names"].append(b["name"])                                   # issue #142: each piece gets it on its own hardware list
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
        out.append(dict(stem="led driver", n=1, dims=[0, 0, 0], label="LED driver (to suit the LED profile)", needed_by="LED", names=[]))
    return out


def _listed(stem, words):
    w = _words(stem)
    return bool(w) and w <= words


def _on_list(g, words, lines):
    """The drawn item g is on the hardware list: by what it is (its name's words), or - for a part named only by a common word
    such as "shelf" (issue #142: "Shelf 390 x 362 x 6 is drawn but not on the hardware list") - by a line that names it with
    its drawn size."""
    if _listed(g["stem"], words):
        return True
    raw = set(re.findall(r"[a-z]{3,}", g["stem"].lower()))
    size = {d for d in g.get("dims") or [] if d}
    for ln in lines:
        low = (ln or "").lower()
        if raw and raw <= set(re.findall(r"[a-z]{3,}", low)) and size and size <= {int(x) for x in re.findall(r"\d+", low)}:
            return True
    return False


HINGE_RULE = "2 up to 900 high, 3 up to 1600, 4 up to 2000, 5 above"


def hinges_for(height):
    """Hinges per shutter by its height (issue #135, as the engine's wardrobe costing counts them): 2 up to 900, 3 up to
    1600, 4 up to 2000, 5 above."""
    return next(k for hmax, k in ((900, 2), (1600, 3), (2000, 4), (float("inf"), 5)) if (height or 0) <= hmax)


def shutters(blocks):
    """The shutters (doors) of a bridge drawing: board parts named shutter / door."""
    return [b for b in blocks if re.search(r"shutter|door", b["name"], re.I) and b.get("mat", "board") == "board"]


def _words(s):
    return {w for w in re.findall(r"[a-z]{3,}", (s or "").lower()) if w not in ("the", "and", "with", "mm", "shelf", "side", "top", "front", "back")}





OUT_OF_SIZE = re.compile(r"handle|knob|lock", re.I)      # stand out of the fronts: not in the overall size (as the engine counts it)


def counts_in_overall(name):
    """The engine's overall size: feet in; handles, knobs and locks (in front of the fronts) out."""
    return not OUT_OF_SIZE.search(name or "")


def _bbox(blocks):
    bs = [b["box"] for b in blocks if b.get("overall", True)] or [b["box"] for b in blocks]   # the engine's overall size: feet in, handles out
    return [round(max(b[i + 3] for b in bs) - min(b[i] for b in bs)) for i in range(3)]


def stated(product_code):
    """"400 x 450 x 650" -> [400, 450, 650]; None when the sheet gives no full size."""
    want = [int(x) for x in re.findall(r"\d+", product_code or "")[:3]]
    return want if len(want) == 3 else None


def size_off(blocks, product_code):
    """-> None when the parts measure the size on the sheet (or the sheet gives no size), else the parts' size [L, D, H]."""
    want = stated(product_code)
    if not blocks or want is None:
        return None
    got = _bbox(blocks)
    return None if all(abs(a - b) <= TOL for a, b in zip(got, want)) else got


def redraw_note(blocks, product_code):
    """What the desk tells the AI when its parts don't measure the size on the sheet (it is asked once to draw again)."""
    got = _bbox(blocks)
    ax = [n for n, a, b in zip(("width", "depth", "height"), got, stated(product_code) or got) if abs(a - b) > TOL]
    return ("CORRECTION: your parts measure %d x %d x %d but the product is %s (L x D x H). Draw it again keeping the overall size "
            "(wrong: %s). The fronts (shutters, drawer fronts, glass doors) and the back sit INSIDE the depth: y from 0 (the face of "
            "the fronts) to the depth (the outside of the back); no part in front of y = 0 except handles, knobs and locks, none "
            "behind the back." % (got[0], got[1], got[2], product_code, ", ".join(ax) or "none"))


def sizes_add_up(blocks, product_code):
    if not blocks:
        return dict(title="Overall sizes add up", ok=False, note="The drawing has no parts")
    got = _bbox(blocks)
    ok = stated(product_code) is not None and size_off(blocks, product_code) is None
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


def bom_matches(blocks, bom_panels, why=""):
    """bom_panels = number of panel pieces for one product in the BOM (None when no BOM could be made, why = the reason)."""
    want = len([b for b in boards(blocks) if 8 <= b[1] <= 40])
    if bom_panels is None:
        return dict(title="Bill of material matches the drawing", ok=False,
                    note="The bill of material could not be made" + (": " + why if why else ""))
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
    """Every size the user gave is drawn AND has a dimension line on the sheet (Kushal 30-Nov-2026). The desk switches on the
    engine's blocks dimensions (engine #50, approved in v30) for these sizes (dims_for); a size drawn without a dimension line,
    or a drawing whose dimension lines can't be read, fails."""
    have = _distances(blocks)
    sizes = [s for s in dict.fromkeys(sizes) if s >= 10]
    missing = [s for s in sizes if not any(abs(s - h) <= TOL for h in have)]
    dims = dimensions(dxf) if dxf else None
    undim = [s for s in sizes if s not in missing and (dims is None or not any(abs(s - h) <= TOL for h in dims))]
    why = (["Not found on the drawing: %s mm" % ", ".join("%g" % s for s in missing)] if missing else [])
    if sizes and dims is None:
        why.append("the drawing's dimension lines could not be read" if dxf else "the drawing has no DXF to read its dimension lines from")
    elif undim:
        why.append("%s drawn but not dimensioned: add the dimension line by hand, or make it again" % ", ".join("%g" % s for s in undim))
    return dict(title="Every size you gave is drawn and dimensioned", ok=not why, note="; ".join(why))


# The engine's blocks dimensions (engine #50): a size along x shows in the front view (else the top), along y in the side view
# (else the top), along z in the front view (else the side); at most 4 rows a view and direction (the engine's BDIM_MAX_ROWS).
DIM_SLOTS = {0: (("front", "h"), ("top", "h")), 1: (("side", "h"), ("top", "v")), 2: (("front", "v"), ("side", "v"))}
DIM_ROWS = 4


def dims_for(blocks, sizes, base=()):
    """-> the blocks file's "dims" (engine #50) for every size the user gave: the size of a part (its own two edges, parts the
    AI drew or changed first) or else the distance between two parts' edges. Overall sizes are left out (the engine always
    dimensions them); a size not drawn gets none (the check says so). [] when there is nothing to dimension."""
    was = {b["name"]: tuple(round(v) for v in b["box"]) for b in base}
    order = sorted(blocks, key=lambda b: was.get(b["name"]) == tuple(round(v) for v in b["box"]))   # new / changed parts first
    ov = [b for b in blocks if b.get("overall", True)] or list(blocks)
    ext = [max(b["box"][i + 3] for b in ov) - min(b["box"][i] for b in ov) for i in range(3)] if ov else [0, 0, 0]
    used, out = collections.Counter(), []
    for s in dict.fromkeys(sizes or ()):
        if not s or s < 10 or any(abs(s - e) <= TOL for e in ext):
            continue
        pick = next(((i, "%s.%s0" % (b["name"], "xyz"[i]), "%s.%s1" % (b["name"], "xyz"[i]))
                     for b in order for i in (0, 2, 1) if abs(b["box"][i + 3] - b["box"][i] - s) <= TOL), None)
        if pick is None:
            for i in (0, 2, 1):
                edges = [(b["box"][i + k * 3], "%s.%s%d" % (b["name"], "xyz"[i], k)) for b in order for k in (0, 1)]
                pick = next(((i, a[1], c[1]) for a, c in itertools.permutations(edges, 2) if abs(c[0] - a[0] - s) <= TOL), None)
                if pick:
                    break
        if pick is None:
            continue
        slot = next((v for v in DIM_SLOTS[pick[0]] if used[v] < DIM_ROWS), None)
        if slot is None:
            continue
        used[slot] += 1
        out.append({"view": slot[0], "dir": slot[1], "from": pick[1], "to": pick[2]})
    return out


def hardware_listed(blocks, spec, base=()):
    """The hardware list follows the drawing (Kushal 30-Nov-2026): the hinge count is the count for the shutters drawn, and
    every non-board part the AI drew or changed (glass shelf, supports, LED profile and its driver, lock ...) is on the list."""
    lines = [(h.get("desc") or "") for h in spec.get("hardware") or []]
    hw = " ".join(lines)
    why = [x for x in [hinge_reason(blocks, spec)] if x]
    words = _words(hw)
    for g in drawn_items(blocks, base):
        if not _on_list(g, words, lines):
            why.append("%s is drawn but not on the hardware list" % g["label"])
    return dict(title="Hardware list follows the drawing", ok=not why, note="; ".join(why))


def hinge_reason(blocks, spec):
    """'' when the hardware list has the hinges the shutters drawn need, else the reason ("1 shutter needs 2 hinges, ...")."""
    hw = " ".join((h.get("desc") or "") for h in spec.get("hardware") or [])
    sh = shutters(blocks)
    want = sum(hinges_for(b["box"][5] - b["box"][2]) for b in sh)
    got = sum(int(n) for n in re.findall(r"hinges?\s*x\s*(\d+)", hw, re.I))
    return "" if want == got else "%d shutter%s need %d hinges, the list says %d" % (len(sh), "" if len(sh) == 1 else "s", want, got)


def run(blocks, spec, pdf, bom_panels, sizes, dxf=None, base=(), bom_why=""):
    return [sizes_add_up(blocks, (spec.get("item") or {}).get("product_code")), bom_matches(blocks, bom_panels, bom_why), sheet_format(pdf, spec),
            user_sizes(blocks, sizes, dxf), hardware_listed(blocks, spec, base)]


def passed(checks):
    return bool(checks) and all(c["ok"] for c in checks)
