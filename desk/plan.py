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
import math, os, re, shutil, subprocess, tempfile

MM = {0: 1.0, 1: 25.4, 2: 304.8, 4: 1.0, 5: 10.0, 6: 1000.0}          # $INSUNITS -> mm (0 = unitless: taken as mm)
PATTERNS = dict(
    glass=r"glass|glaz|curtain",
    partition=r"partition|ptn|drywall|gyps",
    wall=r"wall|wal\b|a-wall|masonry|brick|structure",
    door=r"door|\bdr\b|dr_|a-door",
    window=r"window|win\b|win_|a-glaz|opening",
    column=r"column|col\b|col_|a-cols|pillar",
    beam=r"beam|bm\b|bm_",
    text=r"text|anno|room|name|label",
)
MIN_ROOM_M2 = 1.5


def kind_of_layer(name):
    n = (name or "").lower()
    for k in ("glass", "partition", "wall", "door", "window", "column", "beam", "text"):
        if re.search(PATTERNS[k], n):
            return k
    return ""


# ---- .dwg -> .dxf ---------------------------------------------------------------------------------------------------------

def converter():
    """The LibreDWG converter on this server, or None."""
    return shutil.which("dwg2dxf")


def dwg_to_dxf(dwg_path, out_dir):
    """Converts a client's .dwg to .dxf with LibreDWG. -> path of the .dxf, or raises RuntimeError in plain words."""
    exe = converter()
    if not exe:
        raise RuntimeError("The .dwg converter is not installed on this server yet. Upload the plan as a .dxf instead.")
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, os.path.splitext(os.path.basename(dwg_path))[0] + ".dxf")
    try:
        r = subprocess.run([exe, "-y", "-o", out, dwg_path], capture_output=True, text=True, timeout=180)
    except subprocess.TimeoutExpired:
        raise RuntimeError("The .dwg took too long to convert. Upload the plan as a .dxf instead.")
    if not os.path.exists(out) or os.path.getsize(out) < 100:
        raise RuntimeError("This .dwg could not be converted (%s). Upload the plan as a .dxf instead." % ((r.stderr or r.stdout).strip().splitlines() or ["no output"])[-1][:200])
    return out


def dxf_to_dwg(dxf_path, out_dir):
    """A .dwg from our .dxf, when a client asks for one (LibreDWG dxf2dwg). -> path, or raises RuntimeError."""
    exe = shutil.which("dxf2dwg")
    if not exe:
        raise RuntimeError("The .dwg converter is not installed on this server yet; send the .dxf, or convert it by hand.")
    out = os.path.join(out_dir, os.path.splitext(os.path.basename(dxf_path))[0] + ".dwg")
    subprocess.run([exe, "-y", "-o", out, dxf_path], capture_output=True, text=True, timeout=180)
    if not os.path.exists(out):
        raise RuntimeError("The .dwg could not be made from the .dxf.")
    return out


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


READER_KEYS = ("wall_layers", "rooms", "room_names", "wall_layers_done")   # questions the reader writes; a new read replaces them


def read_dxf(path, wall_layers=None):
    """-> (plan, questions). Raises ValueError("...") when the file is not a usable plan (said plainly)."""
    import ezdxf
    from shapely.geometry import LineString, Polygon, Point
    from shapely.ops import polygonize, unary_union
    try:
        doc = ezdxf.readfile(path)
    except (IOError, ezdxf.DXFStructureError) as e:
        raise ValueError("This file could not be read as a .dxf drawing (%s)." % str(e)[:120])
    k = MM.get(int(doc.header.get("$INSUNITS", 0) or 0), 1.0)
    msp = doc.modelspace()
    layers, by_kind = {}, {x: [] for x in PATTERNS}
    wanted = {l.lower() for l in (wall_layers or [])}
    for e in msp:
        lay = e.dxf.layer if e.dxf.hasattr("layer") else "0"
        layers[lay] = layers.get(lay, 0) + 1
        kind = "wall" if lay.lower() in wanted else kind_of_layer(lay)
        if e.dxftype() == "INSERT" and not kind:
            kind = kind_of_layer(e.dxf.name)                             # a door / window block on any layer
        if kind:
            by_kind[kind].append(e)
        elif e.dxftype() in ("TEXT", "MTEXT"):
            by_kind["text"].append(e)
    questions = []
    walls = []
    for kind in ("wall", "partition", "glass"):
        for e in by_kind[kind]:
            for a, b in _segments(e, k):
                if a != b:
                    walls.append(dict(a=a, b=b, kind=kind))
    if not any(w["kind"] == "wall" for w in walls):                  # no outer walls on a known layer: ask which layer holds them
        lined = sorted(((n, c) for n, c in layers.items() if not kind_of_layer(n) and c >= 1), key=lambda x: -x[1])[:6]
        if not lined and not walls:
            raise ValueError("This .dxf has no plan we could read: no walls or lines were found in it.")
        if lined:
            questions.append(dict(key="wall_layers", text="Which layer of the drawing holds the walls?", options=[n for n, _ in lined]))
    doors, windows, columns, beams, leaves = [], [], [], [], []      # leaves: door leaf lines that close the door gaps into rooms

    def arc_door(a, at=None):
        c = _pt(a.dxf.center, k); r = a.dxf.radius * k
        ends = [[c[0] + r * math.cos(math.radians(x)), c[1] + r * math.sin(math.radians(x))] for x in (a.dxf.start_angle, a.dxf.end_angle)]
        leaves.extend([(c, ends[0]), (c, ends[1])])
        return dict(at=at or c, width=round(r), angle=round(a.dxf.start_angle, 1), swing=[c[0], c[1], round(r), round(a.dxf.start_angle, 1), round(a.dxf.end_angle, 1)])

    for e in by_kind["door"]:
        if e.dxftype() == "INSERT":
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
        elif e.dxftype() == "ARC":
            doors.append(arc_door(e))
        elif e.dxftype() == "LINE":
            leaves.append((_pt(e.dxf.start, k), _pt(e.dxf.end, k)))
    for e in by_kind["window"]:
        if e.dxftype() == "INSERT":
            try:
                bb = ezdxf.bbox.extents([e])
                windows.append(dict(a=_pt(bb.extmin, k), b=_pt(bb.extmax, k)))
            except Exception:
                pass
        else:
            windows += [dict(a=a, b=b) for a, b in _segments(e, k)]
    for e in by_kind["column"] + [h for h in msp.query("HATCH")]:
        poly = _closed_poly(e, k) if e.dxftype() != "HATCH" else None
        if e.dxftype() == "HATCH":
            try:
                p0 = e.paths[0]
                poly = [_pt(v, k) for v in p0.vertices] if hasattr(p0, "vertices") else None
            except Exception:
                poly = None
        if poly and len(poly) >= 3:
            P = Polygon(poly)
            if P.is_valid and P.area <= 1500 * 1500 and (e.dxftype() != "HATCH" or kind_of_layer(e.dxf.layer) == "column"):
                columns.append(poly)
    for e in by_kind["beam"]:
        beams += [dict(a=a, b=b) for a, b in _segments(e, k)]
    # rooms: the closed spaces the walls (and closed door gaps) make
    rooms = []
    if walls:
        lines = [LineString([w["a"], w["b"]]) for w in walls]
        lines += [LineString([a, b]) for a, b in leaves if a != b]     # door leaves close the door gaps (a loose leaf only pokes into a room)
        lines += [LineString([w["a"], w["b"]]) for w in windows if w["a"] != w["b"]]
        polys = [p for p in polygonize(unary_union(lines)) if p.area / 1e6 >= MIN_ROOM_M2]
        # a polygon inside another (a cupboard, a column outline) is not a room on its own
        polys = [p for p in polys if not any(q is not p and q.contains(p.representative_point()) and q.area > p.area and p.area / 1e6 < 4 for q in polys)]
        texts = []
        for e in by_kind["text"]:
            try:
                txt = e.plain_text() if e.dxftype() == "MTEXT" else e.dxf.text
                ins = _pt(e.dxf.insert, k)
            except Exception:
                continue
            if txt and txt.strip() and not re.fullmatch(r"[\d.,x X×'\"\-]+", txt.strip()):
                texts.append((Point(ins), " ".join(txt.split())[:60]))
        for i, p in enumerate(sorted(polys, key=lambda q: (-q.bounds[3], q.bounds[0])), 1):
            names = [t for pt, t in texts if p.contains(pt)]
            x0, y0, x1, y1 = p.bounds
            rooms.append(dict(id=i, name=names[0] if names else "", poly=[[round(x, 1), round(y, 1)] for x, y in list(p.exterior.coords)[:-1]],
                              area_m2=round(p.area / 1e6, 2), w=round(x1 - x0), l=round(y1 - y0)))
        unnamed = [r for r in rooms if not r["name"]]
        for r in unnamed:
            r["name"] = "Room %d" % r["id"]
        if unnamed:
            questions.append(dict(key="room_names", text="%d room%s had no name on the drawing (shown as Room 1, 2 ...). Name them on the Rooms step."
                                  % (len(unnamed), "s" if len(unnamed) != 1 else ""), options=[]))
        if not rooms:
            questions.append(dict(key="rooms", text="The walls do not close into rooms (gaps at doors or openings). Check the plan: are some walls missing?", options=[]))
    pts = [p for w in walls for p in (w["a"], w["b"])] or [[0, 0], [1000, 1000]]
    bbox = [min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)]
    plan = dict(units="mm", bbox=bbox, walls=walls, doors=doors, windows=windows, columns=columns, beams=beams, rooms=rooms, layers=layers)
    return plan, questions


def summary(plan):
    """"6 rooms, 2 columns, 14 doors / windows" for the thumbnail line."""
    n = lambda k: len(plan.get(k) or [])
    return "%d room%s, %d column%s, %d doors / windows" % (n("rooms"), "" if n("rooms") == 1 else "s", n("columns"), "" if n("columns") == 1 else "s",
                                                           n("doors") + n("windows"))


def svg(plan, selected=0, width=None, items=None, outlines=None):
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
                   % (r["id"], " ".join(f(p) for p in r["poly"]), "#DCEFEA" if on else "#F7F6F2", r["name"].replace("<", ""), r["area_m2"]))
        cx = sum(p[0] for p in r["poly"]) / len(r["poly"]); cy = sum(p[1] for p in r["poly"]) / len(r["poly"])
        anchor = "middle"
        if items:                                                        # with furniture on it: the name in the room's top-left corner
            cx, cy, anchor = min(p[0] for p in r["poly"]) + sw * 6, max(p[1] for p in r["poly"]) - sw * 16, "start"
        labels.append('<text x="%s" y="%s" font-size="%.0f" text-anchor="%s" fill="#17191C" style="pointer-events:none">%s</text>'
                      % (*f([cx, cy]).split(","), sw * (11 if items else 14), anchor, r["name"].replace("<", "").replace("&", "and")))
    for c in plan.get("columns") or []:
        out.append('<polygon points="%s" fill="#5B5F66"/>' % " ".join(f(p) for p in c))
    style = dict(wall=("#17191C", 4), partition=("#17191C", 2.5), glass=("#1D4ED8", 2))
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
    for it in items or []:                                               # furniture: chair / front space faint, footprint, name
        for z in it["Z"]:
            out.append('<rect x="%s" y="%s" width="%.0f" height="%.0f" fill="#0E6B5C" fill-opacity=".07" stroke="none" style="pointer-events:none"/>'
                       % (*f([z[0], z[3]]).split(","), z[2] - z[0], z[3] - z[1]))
        F = it["F"]
        col = "#B91C1C" if it["red"] else "#0E6B5C" if it["sel"] else "#17191C"
        out.append('<g class="item" data-item="%d" style="cursor:move"><rect x="%s" y="%s" width="%.0f" height="%.0f" fill="%s" stroke="%s" stroke-width="%.1f"/>'
                   '<title>%s</title><text x="%s" y="%s" font-size="%.0f" text-anchor="middle" dominant-baseline="middle" fill="%s" style="pointer-events:none">%s</text></g>'
                   % (it["id"], *f([F[0], F[3]]).split(","), F[2] - F[0], F[3] - F[1], "#FEE2E2" if it["red"] else "#DCEFEA" if it["sel"] else "#fff", col,
                      sw * (2.5 if it["red"] or it["sel"] else 1.2), it["name"].replace("<", ""),
                      *f([(F[0] + F[2]) / 2, (F[1] + F[3]) / 2]).split(","), min(sw * 10, (F[3] - F[1]) * 0.3, (F[2] - F[0]) * 0.18), col,
                      re.sub(r"[^A-Za-z]", "", "".join(w[0] for w in it["name"].split()[:3])).upper()))
    out += labels
    out.append("</svg>")
    return "\n".join(out)
