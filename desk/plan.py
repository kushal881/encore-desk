"""Reading a client's floor plan (issue #102): a .dwg is converted to .dxf on the server (LibreDWG dwg2dxf); the .dxf is read
into plan data the layout tool works on. Nothing is guessed: what cannot be read becomes a question for the designer.

read_dxf(path) -> (plan, questions)
  plan = dict(units "mm", bbox [x0, y0, x1, y1],
              walls [dict(a [x, y], b [x, y], kind wall | partition | glass)],
              doors [dict(at [x, y], width, angle, swing [cx, cy, r, a0, a1] or None)], windows [dict(a, b)],
              columns [[[x, y], ...]], beams [dict(a, b)], rooms [dict(id, name, poly [[x, y], ...], area_m2, w, l)],
              layers {name: entity count})
  questions = [dict(key, text, options)]
Layers are recognised by name (wall, partition, glass, door, window, column, beam ...). Architects name layers differently;
when the walls cannot be found by name, the designer is asked which layer holds them (the answer is passed back as
wall_layers=[...])."""
import html, math, os, re, shutil, subprocess, tempfile

MM = {0: 1.0, 1: 25.4, 2: 304.8, 4: 1.0, 5: 10.0, 6: 1000.0}          # $INSUNITS -> mm (0 = unitless: taken as mm)
MIN_ROOM_M2 = 1.5
# ---- .dwg -> .dxf ---------------------------------------------------------------------------------------------------------

NO_CONVERTER = "DWG can't be read here, upload a DXF or PDF."
# The AutoCAD version written in the first 6 bytes of every .dwg (said in messages, so Kushal knows which files fail)
DWG_VERSIONS = {"AC1012": "AutoCAD R13", "AC1014": "AutoCAD R14", "AC1015": "AutoCAD 2000", "AC1018": "AutoCAD 2004",
                "AC1021": "AutoCAD 2007", "AC1024": "AutoCAD 2010", "AC1027": "AutoCAD 2013", "AC1032": "AutoCAD 2018"}


def converter():
    """The LibreDWG converter on this server (path of dwg2dxf), or None. Installed in the Railway image by the Dockerfile
    (scripts/install_libredwg.sh)."""
    return shutil.which("dwg2dxf")


def dwg_version(path):
    """-> "AutoCAD 2000" etc. from the file's first bytes, "" when it is not a .dwg at all."""
    try:
        with open(path, "rb") as f:
            head = f.read(6).decode("ascii", "replace")
    except OSError:
        return ""
    if not re.fullmatch(r"AC\d{4}", head):
        return ""
    return DWG_VERSIONS.get(head, "AutoCAD (%s)" % head)


def _last_line(r):
    lines = [x for x in ((r.stderr or "") + "\n" + (r.stdout or "")).strip().splitlines() if x.strip()]
    return lines[-1][:200] if lines else "no output"


def dwg_to_dxf(dwg_path, out_dir, name=None):
    """Converts a client's .dwg to .dxf with LibreDWG (dwg2dxf). -> path of the .dxf, or raises RuntimeError in plain words.
    name: the .dxf's file name (default: the .dwg's name), so two uploads never share one output file."""
    exe = converter()
    if not exe:
        raise RuntimeError(NO_CONVERTER)
    ver = dwg_version(dwg_path)
    if not ver:
        raise RuntimeError("This file is not a .dwg drawing (it may be damaged or renamed). Upload a DXF or PDF instead.")
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, name or os.path.splitext(os.path.basename(dwg_path))[0] + ".dxf")
    if os.path.exists(out):
        os.remove(out)                                       # never mistake an older conversion for this one
    try:
        r = subprocess.run([exe, "-y", "-o", out, dwg_path], capture_output=True, text=True, timeout=180)
    except subprocess.TimeoutExpired:
        raise RuntimeError("The .dwg (%s) took too long to convert. Upload a DXF or PDF instead." % ver)
    except OSError:
        raise RuntimeError(NO_CONVERTER)
    # LibreDWG often ends with a warning code on files it converts well: the file it writes is what counts; read_dxf then
    # says plainly if no plan could be read from it.
    if not os.path.exists(out) or os.path.getsize(out) < 100:
        raise RuntimeError("This .dwg (%s) could not be converted (%s). Upload a DXF or PDF instead." % (ver, _last_line(r)))
    return out


def _open_dxf(path):
    """The .dxf as an ezdxf drawing. A .dxf converted from a .dwg can carry small faults (repeated handles and the like):
    when the normal reader refuses it, ezdxf's repair reader is tried. -> doc, or raises ValueError in plain words."""
    import ezdxf
    from ezdxf import recover
    try:
        return ezdxf.readfile(path)
    except Exception as first:
        try:
            doc, _ = recover.readfile(path)
            return doc
        except Exception:
            raise ValueError("This file could not be read as a .dxf drawing (%s)." % (str(first) or type(first).__name__)[:120])


def _dxf_layers(path):
    """{layer name: entity count} of a .dxf's model space (to check a conversion lost nothing)."""
    doc = _open_dxf(path)
    out = {}
    for e in doc.modelspace():
        lay = e.dxf.layer if e.dxf.hasattr("layer") else "0"
        out[lay] = out.get(lay, 0) + 1
    return out


def dwg_out_ready():
    """A .dwg is offered for the layout only when the LibreDWG writer is installed AND Railway's DWG_OUT is "on".
    Off by default: in our tests LibreDWG's writer (dxf2dwg) did not give back the same drawing (it copies block contents
    into the plan, and some .dwg it writes cannot be read again), and no .dwg it wrote has been opened in AutoCAD yet.
    Until Kushal has checked one in AutoCAD and set DWG_OUT=on, the desk says "send the DXF"."""
    return bool(shutil.which("dxf2dwg") and converter()) and os.environ.get("DWG_OUT", "").strip().lower() == "on"


def dxf_to_dwg(dxf_path, out_dir):
    """A .dwg from our .dxf, when a client asks for one (LibreDWG dxf2dwg). -> path, or raises RuntimeError in plain words.
    LibreDWG writes the AutoCAD 2000 format reliably, newer formats not: the .dxf is saved as AutoCAD 2000 first. The .dwg
    is then read back and refused unless every layer holds the same items as the DXF (zero-error rule)."""
    exe = shutil.which("dxf2dwg")
    if not exe or not converter():
        raise RuntimeError("The .dwg can't be made here: send the DXF.")
    import ezdxf
    os.makedirs(out_dir, exist_ok=True)
    stem = os.path.splitext(os.path.basename(dxf_path))[0]
    out = os.path.join(out_dir, stem + ".dwg")
    work = tempfile.mkdtemp(prefix="dwgout-")
    try:
        doc = ezdxf.readfile(dxf_path)
        r2000 = os.path.join(work, stem + ".dxf")
        doc.dxfversion = "AC1015"                            # AutoCAD 2000
        doc.saveas(r2000)
        if os.path.exists(out):
            os.remove(out)
        try:
            subprocess.run([exe, "-y", "-o", out, r2000], capture_output=True, text=True, timeout=180)
        except (subprocess.TimeoutExpired, OSError):
            raise RuntimeError("The .dwg could not be made from the DXF: send the DXF.")
        if not os.path.exists(out) or os.path.getsize(out) < 100:
            raise RuntimeError("The .dwg could not be made from the DXF: send the DXF.")
        try:
            back = dwg_to_dxf(out, work, name="check.dxf")
            want, got = _dxf_layers(r2000), _dxf_layers(back)
        except (RuntimeError, ValueError):
            os.remove(out)
            raise RuntimeError("The .dwg could not be checked after it was made: send the DXF.")
        wrong = sorted(n for n in set(want) | set(got) if want.get(n, 0) != got.get(n, 0))
        if wrong:                                            # lost items, or stray ones (LibreDWG copies block contents)
            os.remove(out)
            raise RuntimeError("The .dwg did not come out the same as the DXF (layer %s): send the DXF." % ", ".join(wrong[:6]))
        return out
    finally:
        shutil.rmtree(work, ignore_errors=True)



# ---- reading the .dxf -----------------------------------------------------------------------------------------------------

def _pt(v, k):
    return [round(v[0] * k, 1), round(v[1] * k, 1)]


def _segments(e, k):
    """Straight segments of a LINE or (LW)POLYLINE, in mm."""
    t = e.dxftype()
    if t == "LINE":
        return [(_pt(e.dxf.start, k), _pt(e.dxf.end, k))]
    if t in ("LWPOLYLINE", "POLYLINE"):
        pts = [_pt(p, k) for p in (e.get_points("xy") if t == "LWPOLYLINE" else [v.dxf.location for v in e.vertices])]
        segs = list(zip(pts, pts[1:]))
        if e.is_closed and len(pts) > 2:
            segs.append((pts[-1], pts[0]))
        return segs
    return []


def _closed_poly(e, k):
    t = e.dxftype()
    if t == "LWPOLYLINE" and e.is_closed:
        return [_pt(p, k) for p in e.get_points("xy")]
    if t == "POLYLINE" and e.is_closed:
        return [_pt(v.dxf.location, k) for v in e.vertices]
    return None


READER_KEYS = ("wall_layers", "rooms", "room_names", "wall_layers_done", "plan_area")   # questions the reader writes; a new read replaces them
ROLES = (("wall", "Walls"), ("partition", "Partitions (prefab, drywall)"), ("glass", "Glass"), ("door", "Doors"), ("window", "Windows"),
         ("column", "Columns"), ("beam", "Beams"), ("power", "Floor power / data points"), ("panel", "Electrical panels and fire equipment"), ("trench", "Floor trenches"), ("room_name", "Room names"), ("room_size", "Room sizes"), ("label", "Room labels (name and size)"),
         ("ignore", "Nothing to read (furniture, dimensions, title, notes)"))
ROLE_NAMES = dict(ROLES)
# The plan-layer table (Kushal 30-Nov-2026, #106): a layer is what the first row whose words its name contains says. Seeds the
# "Plan layers" table on the Standards page, where it is edited; this list is used only when the table is not given.
# A word starting with "=" must be the whole layer name. Partitions come before walls ("prefab wall" is a partition).
LAYER_SEED = [
    ("prefab, drywall, gypsum, partition, ptn", "partition"),
    ("glass, glaz, curtain", "glass"),
    ("a-door, door, pfd", "door"),
    ("window, a-wind", "window"),
    ("(col), column, a-cols, pillar, =col", "column"),
    ("beam", "beam"),
    ("room-tag, room tag, room name, room-name", "room_name"),
    ("room size, room-size, room area", "room_size"),
    ("room no, eqp, chair, furn, electric, dim, frame, titl, stair, defpoints, hatch, tile, ceiling, light, hvac, plumb, sanitary", "ignore"),
    ("wall, masonry, brick, structure", "wall"),
    ("=text, anno, label, room", "label"),
    ("floor box, floorbox, flr box, fbox, power point, data point, floor socket, =power, =e-power", "power"),   # Kushal 06-Dec-2026: checked
    ("distribution board, =db, e-db, elec panel, electrical panel, fire hose, hose reel, extinguisher, =fhc, fire panel, =panel", "panel"),   # 1000 clear in front
    ("trench, floor trench, raceway, =e-trench", "trench"),                                                                 # legs never stand on one
]
SIZE_RE = re.compile(r"(\d{3,5}(?:\.\d+)?)\s*(?:mm)?\s*[xX×*]\s*(\d{3,5}(?:\.\d+)?)")
NOT_A_NAME = re.compile(r"[\"':;]|\d\s*/\s*\d|\bltrs?\b|\bcapacity\b|\bcut\s*-?out\b|\bdrain\b|\bht\.?\s*=|^[A-Z]{0,3}\s*-\s*\d+$|\bfloor\b|\bplan\b|\bscale\b|\bnote|\blevel\b|^\W*$|^[\d\s.,x×X\-+=:]+$", re.I)


def role_of(name, table=None):
    """The plan-layer table: -> role (wall, partition, ... ignore) of a layer name, or "" when no row matches. Power / data rows
    are looked at first (an "electrical floor box" layer is power, not ignored as electrical)."""
    n = (name or "").strip().lower()
    rows = list(table or LAYER_SEED)
    for words, role in [x for x in rows if x[1] in ("power", "panel", "trench")] + [x for x in rows if x[1] not in ("power", "panel", "trench")]:
        for w in (x.strip().lower() for x in (words or "").split(",")):
            if w and ((w[1:] == n) if w.startswith("=") else (w in n)):
                return role
    return ""


def kind_of_layer(name):
    """Old name kept for callers: the role of a layer by the default table ("" for unknown / ignore / labels)."""
    r = role_of(name)
    return r if r in ("wall", "partition", "glass", "door", "window", "column", "beam") else ""


def _text_of(e):
    try:
        t = e.plain_text() if e.dxftype() == "MTEXT" else e.dxf.text
    except Exception:
        return []
    t = (t or "").replace("\\P", "\n")
    return [" ".join(x.split()) for x in re.split(r"[\n|]", t) if x.strip()]


def _label(lines):
    """A text's lines -> (name, (w, l) or None). "M.D.-2 ROOM / 3600X4311" -> ("M.D.-2 ROOM", (3600, 4311))."""
    size, names = None, []
    for x in lines:
        m = SIZE_RE.search(x)
        if m and size is None and len(SIZE_RE.sub("", x).strip(" :-")) <= 3:
            size = (round(float(m.group(1))), round(float(m.group(2))))
        else:
            names.append(x)
    name = ""
    for x in names:                                                    # "DOCUMEN-" + "TATION" -> "DOCUMENTATION"
        name = name[:-1] + x if name.endswith("-") and x[:1].isalpha() else (name + " " + x).strip()
    return name.strip(" :-"), size


def _good_name(name):
    return bool(name) and 2 <= len(name) <= 48 and not NOT_A_NAME.search(name) and sum(ch.isalpha() for ch in name) >= 2


def read_dxf(path, wall_layers=None, layers=None, area=None, table=None):
    """-> (plan, questions). Raises ValueError("...") when the file is not a usable plan (said plainly).
    layers: {layer name: role} answered by the designer; wall_layers: layers that hold the walls (older answer);
    area: the name of the plan area to read when the sheet holds several plans; table: the plan-layer table [(words, role)]."""
    import ezdxf
    from shapely.geometry import LineString, Polygon, Point, box
    from shapely.ops import polygonize, unary_union
    doc = _open_dxf(path)
    k = MM.get(int(doc.header.get("$INSUNITS", 0) or 0), 1.0)
    msp = doc.modelspace()
    given = {n.lower(): r for n, r in (layers or {}).items()}
    given.update({n.lower(): "wall" for n in (wall_layers or [])})

    def role(lay):
        return given.get((lay or "").lower()) or role_of(lay, table)

    counts, ents, linear = {}, [], {}
    for e in msp:
        lay = e.dxf.layer if e.dxf.hasattr("layer") else "0"
        counts[lay] = counts.get(lay, 0) + 1
        r = role(lay)
        if r == "ignore":
            continue
        if e.dxftype() == "INSERT" and r in ("wall", "partition", "glass", "column", ""):
            if r == "" and role_of(e.dxf.name, LAYER_SEED) in ("door", "window"):
                ents.append((role_of(e.dxf.name, LAYER_SEED), e)); continue
            try:
                for v in e.virtual_entities():                         # walls drawn inside blocks (and blocks of columns)
                    ents.append((r, v))
            except Exception:
                pass
            continue
        ents.append((r, e))
        if r == "" and e.dxftype() in ("LINE", "LWPOLYLINE", "POLYLINE"):
            linear[lay] = linear.get(lay, 0) + 1
    questions = []
    walls = []
    for r, e in ents:
        if r in ("wall", "partition", "glass"):
            for a, b in _segments(e, k):
                if a != b:
                    walls.append(dict(a=a, b=b, kind=r))
    if not any(w["kind"] == "wall" for w in walls):                  # no outer walls on a known layer: ask which layer holds them
        lined = sorted(((n, c) for n, c in counts.items() if not role(n) and c >= 1), key=lambda x: -x[1])[:6]
        if not lined and not walls:
            raise ValueError("This .dxf has no plan we could read: no walls or lines were found in it.")
        if lined:
            questions.append(dict(key="wall_layers", text="Which layer of the drawing holds the walls?", options=[n for n, _ in lined]))
    # ---- the plan areas: one sheet often holds several plans (ground floor, first floor, a part copy, details) ----
    texts = []
    for r, e in ents:
        if e.dxftype() in ("TEXT", "MTEXT"):
            try:
                texts.append((r, _pt(e.dxf.insert, k), _text_of(e)))
            except Exception:
                pass
    region, area_name = None, ""
    if walls:
        blobs = unary_union([LineString([w["a"], w["b"]]).buffer(1500) for w in walls if w["kind"] in ("wall", "partition")] or
                            [LineString([w["a"], w["b"]]).buffer(1500) for w in walls])
        blobs = sorted([Polygon(g.exterior) for g in getattr(blobs, "geoms", [blobs])], key=lambda g: -sum(LineString([w["a"], w["b"]]).length for w in walls
                                                                             if g.contains(Point(w["a"]))))
        weight = [sum(LineString([w["a"], w["b"]]).length for w in walls if g.contains(Point(w["a"]))) for g in blobs]
        big = [g for g, wt in zip(blobs, weight) if wt >= 0.35 * weight[0]]
        titles = [(Point(p), " ".join(ln)) for r, p, ln in texts if len(" ".join(ln)) <= 40 and re.search(
            r"\b(ground|first|second|third|fourth|fifth|top|typical|basement|terrace|mezzanine|stilt|upper|lower|\d+(st|nd|rd|th))\s+floor\b|\bfloor\s+plan\b|"
            r"\blevel\s*[-\d]|\b(block|wing|tower)\s+\w+\s*(plan)?$", " ".join(ln), re.I)]

        def name_of(i, g):
            near = sorted(((g.distance(pt), t) for pt, t in titles if g.buffer(4000).contains(pt)), key=lambda x: x[0])
            return (near[0][1].title() if near else "Plan %d" % (i + 1))[:40]
        names = []
        for i, g in enumerate(big):
            n = name_of(i, g)
            names.append(n if n not in names else "%s (%d)" % (n, i + 1))
        pick = 0
        if len(big) > 1:
            if area and area in names:
                pick = names.index(area)
            else:
                questions.append(dict(key="plan_area", text="This file has %d plans. Which of these is the floor plan for this layout?" % len(big),
                                      options=names, thumbs=[_thumb(walls, g) for g in big]))
        region, area_name = (big[pick] if big else blobs[0]), (names[pick] if big else "")
        walls = [w for w in walls if region.contains(Point(w["a"])) and region.contains(Point(w["b"]))]
    inside = (lambda p: region.contains(Point(p))) if region is not None else (lambda p: True)
    # ---- doors: door blocks, and door swings (arcs of a door's size) on any layer that is read ----
    doors, windows, columns, beams, leaves = [], [], [], [], []

    def arc_door(a, at=None):
        c = _pt(a.dxf.center, k); r = a.dxf.radius * k
        ends = [[c[0] + r * math.cos(math.radians(x)), c[1] + r * math.sin(math.radians(x))] for x in (a.dxf.start_angle, a.dxf.end_angle)]
        leaves.extend([(c, ends[0]), (c, ends[1])])
        return dict(at=at or c, width=round(r), angle=round(a.dxf.start_angle, 1), swing=[c[0], c[1], round(r), round(a.dxf.start_angle, 1), round(a.dxf.end_angle, 1)])

    def door_arc(a):
        sweep = (a.dxf.end_angle - a.dxf.start_angle) % 360
        return 450 <= a.dxf.radius * k <= 1300 and 60 <= sweep <= 100

    for r, e in ents:
        t = e.dxftype()
        if r == "door" and t == "INSERT":
            if not inside(_pt(e.dxf.insert, k)):
                continue
            d = dict(at=_pt(e.dxf.insert, k), width=0, angle=round(e.dxf.rotation or 0, 1), swing=None)
            try:
                for v in e.virtual_entities():                         # the block's own lines and arc, placed in the plan
                    if v.dxftype() == "ARC":
                        d = dict(arc_door(v), at=d["at"])
                    elif v.dxftype() == "LINE":
                        leaves.append((_pt(v.dxf.start, k), _pt(v.dxf.end, k)))
                        d["width"] = d["width"] or round(math.dist(v.dxf.start, v.dxf.end) * k)
            except Exception:
                pass
            doors.append(d)
        elif t == "ARC" and (r == "door" or (r in ("", "wall", "partition") and door_arc(e))):
            if inside(_pt(e.dxf.center, k)):
                doors.append(arc_door(e))
        elif r == "door" and t == "LINE":
            leaves.append((_pt(e.dxf.start, k), _pt(e.dxf.end, k)))
    keep = []
    for d in doors:                                                    # one door drawn twice (a block and its arc) counts once
        c = d["swing"][:2] if d.get("swing") else d["at"]
        if all(math.dist(c, (x["swing"][:2] if x.get("swing") else x["at"])) > 300 for x in keep):
            keep.append(d)
    doors = keep
    for r, e in ents:
        if r != "window":
            continue
        if e.dxftype() == "INSERT":
            try:
                bb = ezdxf.bbox.extents([e])
                if inside(_pt(bb.extmin, k)):
                    windows.append(dict(a=_pt(bb.extmin, k), b=_pt(bb.extmax, k)))
            except Exception:
                pass
        elif e.dxftype() == "MLINE":
            try:
                pts = [_pt(v.location, k) for v in e.vertices]
                windows += [dict(a=a, b=b) for a, b in zip(pts, pts[1:]) if inside(a)]
            except Exception:
                pass
        else:
            windows += [dict(a=a, b=b) for a, b in _segments(e, k) if inside(a)]
    # ---- columns: closed shapes on column layers, and small hatched rectangles inside the wall lines ----
    for r, e in ents:
        t = e.dxftype()
        if r not in ("column", "wall") or t not in ("LWPOLYLINE", "POLYLINE", "HATCH"):
            continue
        poly = None
        if t == "HATCH":
            try:
                p0 = e.paths[0]
                poly = [_pt(v, k) for v in p0.vertices] if hasattr(p0, "vertices") else \
                       [_pt(ed.start, k) for ed in p0.edges if hasattr(ed, "start")]
            except Exception:
                poly = None
        elif r == "column":
            poly = _closed_poly(e, k)
        if not poly or len(poly) < 3 or not inside(poly[0]):
            continue
        P = Polygon(poly)
        if not P.is_valid or P.area > 1500 * 1500 or P.area < 100 * 100:
            continue
        if r == "wall" and not (len(poly) <= 5 and P.area / P.minimum_rotated_rectangle.area > 0.9):
            continue                                                   # on a wall layer only a hatched rectangle is a column
        cx, cy = P.centroid.x, P.centroid.y
        if all(math.dist((cx, cy), Polygon(c).centroid.coords[0]) > 150 for c in columns):
            columns.append(poly)
    for r, e in ents:
        if r == "beam":
            beams += [dict(a=a, b=b) for a, b in _segments(e, k) if inside(a)]
    trenches = [dict(a=a, b=b) for r, e in ents if r == "trench" for a, b in _segments(e, k) if inside(a)]
    power, panels = [], []                                             # floor power / data points; DB and fire panels (Kushal 06-Dec-2026)
    for r, e in ents:
        if r not in ("power", "panel"):
            continue
        dst = power if r == "power" else panels
        t = e.dxftype()
        try:
            p = _pt(e.dxf.insert if t == "INSERT" else e.dxf.center if t == "CIRCLE" else e.dxf.location if t == "POINT" else None, k)
        except Exception:
            continue
        if p and inside(p) and all(math.dist(p, q) > 100 for q in dst):
            dst.append(p)
    # ---- rooms: the room labels are the main source (name and W x L); the walls give the shape where it agrees ----
    rooms, polys = [], []
    if walls:
        lines = [LineString([w["a"], w["b"]]) for w in walls]
        lines += [LineString([a, b]) for a, b in leaves if a != b]     # door leaves close the door gaps (a loose leaf only pokes into a room)
        lines += [LineString([w["a"], w["b"]]) for w in windows if w["a"] != w["b"]]
        polys = [p for p in polygonize(unary_union(lines)) if p.area / 1e6 >= MIN_ROOM_M2 and p.area / (p.length / 2) >= 450]   # not a wall's own strip
        polys = [p for p in polys if not any(q is not p and q.contains(p.representative_point()) and q.area > p.area and p.area / 1e6 < 4 for q in polys)]
    names, sizes = [], []
    for r, p, ln in texts:
        if r not in ("room_name", "room_size", "label", "") or not inside(p):
            continue
        name, size = _label(ln)
        if r == "room_size" and size:
            sizes.append((p, size)); continue
        if name and not _good_name(name):
            continue
        if size and not name:
            sizes.append((p, size)); continue
        if name and (size or r in ("room_name", "label") or any(q.contains(Point(p)) for q in polys)):
            names.append([p, name, size, r])
    for n in names:                                                    # a name without a size takes the size written just below it
        if n[2] is None:
            near = sorted(((abs(sp[0] - n[0][0]) + abs((n[0][1] - sp[1]) - 225) * 0.7, sz) for sp, sz in sizes
                           if -100 <= n[0][1] - sp[1] <= 900 and abs(sp[0] - n[0][0]) <= 1200), key=lambda x: x[0])
            if near:
                n[2] = near[0][1]
    seen, labels = [], []
    for p, name, size, r in names:                                     # the same label twice (copied) counts once
        if any(name == q[1] and math.dist(p, q[0]) < 1500 for q in seen):
            continue
        seen.append((p, name)); labels.append((p, name, size))
    used = {}
    for p, name, size in labels:
        q = next((q for q in polys if q.contains(Point(p))), None)
        shape = None
        if q is not None and sum(q.contains(Point(x[0])) for x in labels) == 1:    # a shape holding several labels is not one room
            fits = 0.6 <= q.area / (size[0] * size[1]) <= 1.6 if size else q.area / 1e6 <= 150
            if fits and used.get(id(q)) is None:
                shape, used[id(q)] = q, name
        if shape is None and size:
            w, l = size
            shape = box(p[0] - w / 2, p[1] - l / 2, p[0] + w / 2, p[1] + l / 2)
        if shape is None:
            continue
        x0, y0, x1, y1 = shape.bounds
        rooms.append(dict(name=name[:60], poly=[[round(x, 1), round(y, 1)] for x, y in list(shape.exterior.coords)[:-1]], area_m2=round(shape.area / 1e6, 2),
                          w=round(size[0] if size else x1 - x0), l=round(size[1] if size else y1 - y0), at=[round(p[0]), round(p[1])],
                          size_from="label" if size else "plan", shape_from="walls" if shape is q else "label"))
    for q in polys:                                                    # rooms the walls close that carry no label
        if used.get(id(q)) is None and 4 <= q.area / 1e6 <= 150 and not any(x[0] for x in labels if q.contains(Point(x[0]))) and not any(Polygon(r["poly"]).contains(q.representative_point()) for r in rooms):
            x0, y0, x1, y1 = q.bounds
            rooms.append(dict(name="", poly=[[round(x, 1), round(y, 1)] for x, y in list(q.exterior.coords)[:-1]], area_m2=round(q.area / 1e6, 2),
                              w=round(x1 - x0), l=round(y1 - y0), size_from="plan", shape_from="walls"))
    rooms.sort(key=lambda r: (-max(p[1] for p in r["poly"]), min(p[0] for p in r["poly"])))
    for i, r in enumerate(rooms, 1):
        r["id"] = i
    unnamed = [r for r in rooms if not r["name"]]
    for r in unnamed:
        r["name"] = "Room %d" % r["id"]
    if unnamed:
        questions.append(dict(key="room_names", text="%d room%s had no name on the drawing (shown as Room 1, 2 ...). Name them on the Rooms step."
                              % (len(unnamed), "s" if len(unnamed) != 1 else ""), options=[]))
    if walls and not rooms:
        questions.append(dict(key="rooms", text="The walls do not close into rooms (gaps at doors or openings). Check the plan: are some walls missing?", options=[]))
    # ---- busy layers nobody knows: ask what is on them (the answer reads the plan again; add it to Standards for next time) ----
    if any(w["kind"] == "wall" for w in walls):
        for lay, n in sorted(linear.items(), key=lambda x: -x[1])[:4]:
            if n >= 30 and lay.lower() not in given:
                questions.append(dict(key="layer:" + lay, text="What is drawn on layer \"%s\" (%d lines)? It is not in the plan-layer table on Standards." % (lay, n),
                                      options=[t for _, t in ROLES]))
    pts = [p for w in walls for p in (w["a"], w["b"])] + [p for r in rooms for p in r["poly"]] or [[0, 0], [1000, 1000]]
    bbox = [min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)]
    plan = dict(units="mm", bbox=bbox, walls=walls, doors=doors, windows=windows, columns=columns, beams=beams, rooms=rooms, layers=counts, power=power, panels=panels, trenches=trenches,
                area=area_name)
    return plan, questions


def _thumb(walls, g, size=220):
    """A small picture of one plan area (its walls) for "Which of these is the floor plan?"."""
    x0, y0, x1, y1 = g.bounds
    from shapely.geometry import Point
    sel = [w for w in walls if g.contains(Point(w["a"]))][:3000]
    s = size / max(x1 - x0, y1 - y0, 1)
    d = " ".join("M%.0f %.0fL%.0f %.0f" % ((w["a"][0] - x0) * s, (y1 - w["a"][1]) * s, (w["b"][0] - x0) * s, (y1 - w["b"][1]) * s) for w in sel)
    return '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %.0f %.0f" width="%d" role="img" aria-hidden="true" style="background:#fff">' \
           '<path d="%s" stroke="#17191C" stroke-width="0.8" fill="none"/></svg>' % ((x1 - x0) * s, (y1 - y0) * s, size, d)


def reader_answers(questions):
    """The designer's answers that change how the plan is read -> dict(layers={layer: role}, area=name or None)."""
    rev = {t: r for r, t in ROLES}
    layers, area = {}, None
    for q in questions or []:
        a = (q.get("answer") or "").strip()
        if not a:
            continue
        if q.get("key") in ("wall_layers", "wall_layers_done"):
            layers[a] = "wall"
        elif (q.get("key") or "").startswith("layer:"):
            layers[q["key"][6:]] = rev.get(a, a if a in ROLE_NAMES else "ignore")
        elif q.get("key") == "plan_area":
            area = a
    return dict(layers=layers, area=area)


def summary(plan):
    """"6 rooms, 2 columns, 14 doors / windows" for the thumbnail line."""
    n = lambda k: len(plan.get(k) or [])
    return "%d room%s, %d column%s, %d doors / windows" % (n("rooms"), "" if n("rooms") == 1 else "s", n("columns"), "" if n("columns") == 1 else "s",
                                                           n("doors") + n("windows"))


def _esc(text):
    """Text inside the SVG: names come from the client's drawing ("CHEMICAL& SOLVENT STORE"), so & < > and quotes are escaped (#115)."""
    return html.escape(str(text or ""), quote=True)


def svg(plan, selected=0, width=None, items=None, outlines=None, future=None):
    """The plan as SVG (y up in the drawing, so the picture is flipped): walls, glass, partitions, doors with swings, windows,
    columns, beams (dashed), rooms you can click (data-room)."""
    x0, y0, x1, y1 = plan["bbox"]
    pad = max(x1 - x0, y1 - y0) * 0.03 + 200
    W, H = (x1 - x0) + 2 * pad, (y1 - y0) + 2 * pad
    sw = max(W, H) / 600
    f = lambda p: "%.1f,%.1f" % (p[0] - x0 + pad, (y1 - p[1]) + pad)
    out = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %.0f %.0f" id="plansvg" role="img" aria-label="Floor plan" style="width:%s;height:100%%;background:#fff">'
           % (W, H, width or "100%")]
    labels = []                                                          # room names, drawn last (above the furniture)
    for r in plan.get("rooms") or []:
        on = r["id"] == selected
        out.append('<polygon class="room" data-room="%d" points="%s" fill="%s" stroke="none" style="cursor:pointer"><title>%s · %.1f m²</title></polygon>'
                   % (r["id"], " ".join(f(p) for p in r["poly"]), "#DCEFEA" if on else "#F7F6F2", _esc(r["name"]), r["area_m2"]))
    shown = set()
    for r in plan.get("rooms") or []:                                  # one name per room, at its label, no larger than the room
        key = (r["name"], round((r.get("at") or [0])[0], -3))
        if key in shown:
            continue
        shown.add(key)
        cx, cy = r.get("at") or [sum(p[0] for p in r["poly"]) / len(r["poly"]), sum(p[1] for p in r["poly"]) / len(r["poly"])]
        rw = max(p[0] for p in r["poly"]) - min(p[0] for p in r["poly"])
        rh = max(p[1] for p in r["poly"]) - min(p[1] for p in r["poly"])
        fs = max(sw * 3, min(sw * (11 if items else 12), rw / max(len(r["name"]), 4) * 1.1, rh * 0.3))
        anchor = "middle"
        if items:                                                        # with furniture on it: the name in the room's top-left corner
            cx, cy, anchor = min(p[0] for p in r["poly"]) + sw * 6, max(p[1] for p in r["poly"]) - fs * 1.2, "start"
        labels.append('<text x="%s" y="%s" font-size="%.0f" text-anchor="%s" fill="#17191C" style="pointer-events:none">%s</text>'
                      % (*f([cx, cy]).split(","), fs, anchor, _esc(r["name"])))
    for c in plan.get("columns") or []:
        out.append('<polygon points="%s" fill="#5B5F66"/>' % " ".join(f(p) for p in c))
    style = dict(wall=("#17191C", 0.9), partition=("#5B5F66", 0.7), glass=("#1D4ED8", 0.9))   # walls are drawn as their two faces: thin lines
    for w in plan.get("walls") or []:
        col, wd = style.get(w["kind"], style["wall"])
        out.append('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="%s" stroke-width="%.1f"/>' % (*f(w["a"]).split(","), *f(w["b"]).split(","), col, sw * wd))
    for w in plan.get("windows") or []:
        out.append('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="#0E6B5C" stroke-width="%.1f"/>' % (*f(w["a"]).split(","), *f(w["b"]).split(","), sw * 2))
    for b in plan.get("beams") or []:
        out.append('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="#9A4508" stroke-width="%.1f" stroke-dasharray="%.0f %.0f"/>'
                   % (*f(b["a"]).split(","), *f(b["b"]).split(","), sw * 1.5, sw * 8, sw * 6))
    for d in plan.get("doors") or []:
        if d.get("swing"):
            cx, cy, r, a0, a1 = d["swing"]
            p0 = [cx + r * math.cos(math.radians(a0)), cy + r * math.sin(math.radians(a0))]
            p1 = [cx + r * math.cos(math.radians(a1)), cy + r * math.sin(math.radians(a1))]
            out.append('<path d="M %s A %.1f %.1f 0 0 0 %s" fill="none" stroke="#9A4508" stroke-width="%.1f"/>' % (f(p0), r, r, f(p1), sw))
        else:
            out.append('<circle cx="%s" cy="%s" r="%.0f" fill="#9A4508"/>' % (*f(d["at"]).split(","), sw * 4))
    for b in outlines or []:                                             # a room's site size where it differs from the plan (dashed red)
        out.append('<rect x="%s" y="%s" width="%.0f" height="%.0f" fill="none" stroke="#B91C1C" stroke-width="%.1f" stroke-dasharray="%.0f %.0f" style="pointer-events:none"/>'
                   % (*f([b[0], b[3]]).split(","), b[2] - b[0], b[3] - b[1], sw * 1.5, sw * 6, sw * 4))
    for b in future or []:                                               # room for more seats, when the client asks (dotted)
        out.append('<rect x="%s" y="%s" width="%.0f" height="%.0f" fill="none" stroke="#6B6B66" stroke-width="%.1f" stroke-dasharray="%.0f %.0f" style="pointer-events:none"><title>Future seat</title></rect>'
                   % (*f([b[0], b[3]]).split(","), b[2] - b[0], b[3] - b[1], sw * 1.2, sw * 3, sw * 3))
    for it in items or []:                                               # furniture: chair / front space faint, footprint, name
        for z in it["Z"]:
            out.append('<rect x="%s" y="%s" width="%.0f" height="%.0f" fill="#0E6B5C" fill-opacity=".07" stroke="none" style="pointer-events:none"/>'
                       % (*f([z[0], z[3]]).split(","), z[2] - z[0], z[3] - z[1]))
        F = it["F"]
        col = "#B91C1C" if it["red"] else "#0E6B5C" if it["sel"] else "#17191C"
        out.append('<g class="item" data-item="%d" style="cursor:move"><rect x="%s" y="%s" width="%.0f" height="%.0f" fill="%s" stroke="%s" stroke-width="%.1f"/>'
                   '<title>%s</title><text x="%s" y="%s" font-size="%.0f" text-anchor="middle" dominant-baseline="middle" fill="%s" style="pointer-events:none">%s</text></g>'
                   % (it["id"], *f([F[0], F[3]]).split(","), F[2] - F[0], F[3] - F[1], "#FEE2E2" if it["red"] else "#DCEFEA" if it["sel"] else "#fff", col,
                      sw * (2.5 if it["red"] or it["sel"] else 1.2), _esc(it["name"]),
                      *f([(F[0] + F[2]) / 2, (F[1] + F[3]) / 2]).split(","), min(sw * 10, (F[3] - F[1]) * 0.3, (F[2] - F[0]) * 0.18), col,
                      re.sub(r"[^A-Za-z]", "", "".join(w[0] for w in it["name"].split()[:3])).upper()))
    out += labels
    out.append("</svg>")
    return "\n".join(out)
