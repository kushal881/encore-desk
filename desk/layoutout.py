"""Layout tool (issues #102 / #103), step 5 outputs: the layout plan as DXF (written by the desk with ezdxf: the plan and the
furniture on their own layers) and as a PDF on an A3 sheet with Encore's title block and a furniture schedule. This is the
layout plan, not a product drawing: product drawings are still made only by the engine (hard rule 2)."""
import datetime, math, os
import ezdxf
import pymupdf
from . import furniture as F, layoutfurn as LF, layoutrooms as LR

COMPANY = "Encore Prime Furniture"


def schedule(lay, rows):
    """-> [dict(room, item, size, qty, std)] one row per brief line placed."""
    out = []
    its = LF.items(lay)
    for r in rows:
        lines = {}
        for i in its:
            if i.room_id == r.id:
                lines.setdefault(i.line, []).append(i)
        for k in sorted(lines):
            li = lines[k]
            out.append(dict(room=r.name, item=li[0].name, size="%d x %d%s" % (li[0].L, li[0].D, " x %d" % li[0].H if li[0].H else ""),
                            qty=len(li), std="custom" if li[0].custom else "standard"))
    return out


def odoo_list(lay, rows):
    """Products from the layout (Kushal 01-Dec-2026, #102 option A): the desk does NOT create products; it lists the placed
    furniture for sales to add to the Odoo quotation, so Odoo stays the one source. Same item and size in several rooms is one
    line. -> [dict(item, size, qty, std, rooms)] in schedule order."""
    out = {}
    for r in schedule(lay, rows):
        k = (r["item"], r["size"], r["std"])
        e = out.setdefault(k, dict(item=r["item"], size=r["size"], std=r["std"], qty=0, rooms=[]))
        e["qty"] += r["qty"]
        if r["room"] not in e["rooms"]:
            e["rooms"].append(r["room"])
    return list(out.values())


def dxf(lay, rows, path):
    """Writes the layout as a .dxf (mm): walls, glass, doors, windows, columns, room names and sizes, furniture with labels."""
    plan = lay.plan or {}
    doc = ezdxf.new("R2010"); doc.header["$INSUNITS"] = 4
    for name, col in (("A-WALL", 7), ("A-GLAZ", 5), ("A-DOOR", 30), ("A-WIND", 4), ("A-COLS", 8), ("A-BEAM", 30), ("A-ANNO", 7),
                      ("E-FURN", 3), ("E-FURN-ZONE", 9), ("E-FURN-TEXT", 3)):
        doc.layers.add(name, color=col)
    m = doc.modelspace()
    for w in plan.get("walls") or []:
        m.add_line(w["a"], w["b"], dxfattribs={"layer": "A-GLAZ" if w["kind"] == "glass" else "A-WALL"})
    for w in plan.get("windows") or []:
        m.add_line(w["a"], w["b"], dxfattribs={"layer": "A-WIND"})
    for b in plan.get("beams") or []:
        m.add_line(b["a"], b["b"], dxfattribs={"layer": "A-BEAM", "linetype": "DASHED"} if "DASHED" in doc.linetypes else {"layer": "A-BEAM"})
    for c in plan.get("columns") or []:
        m.add_lwpolyline(c, close=True, dxfattribs={"layer": "A-COLS"})
    for d in plan.get("doors") or []:
        if d.get("swing"):
            cx, cy, r, a0, a1 = d["swing"]
            m.add_arc((cx, cy), r, a0, a1, dxfattribs={"layer": "A-DOOR"})
    by = {r.room: r for r in rows}
    for pr in plan.get("rooms") or []:
        r = by.get(pr["id"])
        z = LR.size(r) if r else None
        cx = sum(p[0] for p in pr["poly"]) / len(pr["poly"]); cy = sum(p[1] for p in pr["poly"]) / len(pr["poly"])
        m.add_text((r.name if r else pr["name"]), height=200, dxfattribs={"layer": "A-ANNO"}).set_placement((cx, cy), align=ezdxf.enums.TextEntityAlignment.MIDDLE_CENTER)
        if z:
            m.add_text("%d x %d%s" % (z[0], z[1], "" if r.verified else " (not site-verified)"), height=120,
                       dxfattribs={"layer": "A-ANNO"}).set_placement((cx, cy - 300), align=ezdxf.enums.TextEntityAlignment.MIDDLE_CENTER)
    clear = F.clearances()
    for i in LF.items(lay):
        if not i.placed or i.kind == "under":
            continue
        sh = F.shapes(i.kind, i.x, i.y, i.L, i.D, i.rot, clear)
        f = sh["F"]
        m.add_lwpolyline([(f[0], f[1]), (f[2], f[1]), (f[2], f[3]), (f[0], f[3])], close=True, dxfattribs={"layer": "E-FURN"})
        for z in sh["Z"]:
            m.add_lwpolyline([(z[0], z[1]), (z[2], z[1]), (z[2], z[3]), (z[0], z[3])], close=True, dxfattribs={"layer": "E-FURN-ZONE"})
        m.add_text(i.name, height=min(100, (f[3] - f[1]) * 0.2), dxfattribs={"layer": "E-FURN-TEXT"}).set_placement(
            ((f[0] + f[2]) / 2, (f[1] + f[3]) / 2), align=ezdxf.enums.TextEntityAlignment.MIDDLE_CENTER)
    from . import layoutcheck as LC
    if LC.future_seats(lay, rows, LF.items(lay), clear)[0]:
        doc.layers.add("E-FURN-FUTURE", color=8)
        for b in LC.future_seats(lay, rows, LF.items(lay), clear)[0]:
            m.add_lwpolyline([(b[0], b[1]), (b[2], b[1]), (b[2], b[3]), (b[0], b[3])], close=True, dxfattribs={"layer": "E-FURN-FUTURE"})
    for i in LF.items(lay):
        if i.placed and i.kind == "storage" and (i.H or 0) > 1200:
            f = F.shapes(i.kind, i.x, i.y, i.L, i.D, i.rot, clear)["F"]
            m.add_text("FIX TO WALL", height=60, dxfattribs={"layer": "E-FURN-TEXT"}).set_placement(((f[0] + f[2]) / 2, f[1] + 80), align=ezdxf.enums.TextEntityAlignment.MIDDLE_CENTER)
    doc.saveas(path)
    return path


def pdf(o, lay, rows, path, approved=False):
    """The layout plan on an A3 landscape sheet: the plan to scale (scale written), furniture schedule, title block."""
    plan = lay.plan or {}
    W, H = 1190.55, 841.89                                                # A3 landscape in points
    doc = pymupdf.open(); pg = doc.new_page(width=W, height=H)
    M = 28
    pg.draw_rect(pymupdf.Rect(M, M, W - M, H - M), color=(0, 0, 0), width=1.2)
    side = 300                                                            # the schedule and title block on the right
    area = pymupdf.Rect(M + 14, M + 14, W - M - side - 14, H - M - 14)
    x0, y0, x1, y1 = plan.get("bbox") or [0, 0, 1000, 1000]
    for r in rows:                                                        # a site size larger than the plan widens the frame
        pr = next((p for p in plan.get("rooms") or [] if p["id"] == r.room), None)
        if pr:
            b = F.room_box(pr, r); x1, y1 = max(x1, b[2]), max(y1, b[3])
    s = min(area.width / max(x1 - x0, 1), area.height / max(y1 - y0, 1))
    scales = [20, 25, 50, 75, 100, 125, 150, 200, 250, 300, 400, 500]
    pts_per_mm = 72 / 25.4
    scale = next((n for n in scales if pts_per_mm / n <= s), scales[-1])
    s = pts_per_mm / scale
    ox = area.x0 + (area.width - (x1 - x0) * s) / 2; oy = area.y0 + (area.height - (y1 - y0) * s) / 2
    P = lambda p: pymupdf.Point(ox + (p[0] - x0) * s, oy + (y1 - p[1]) * s)
    for w in plan.get("walls") or []:
        pg.draw_line(P(w["a"]), P(w["b"]), color=(0.11, 0.31, 0.85) if w["kind"] == "glass" else (0, 0, 0), width=2.2 if w["kind"] == "wall" else 1.4)
    for w in plan.get("windows") or []:
        pg.draw_line(P(w["a"]), P(w["b"]), color=(0.05, 0.42, 0.36), width=1.2)
    for c in plan.get("columns") or []:
        pg.draw_polyline([P(p) for p in c] + [P(c[0])], color=(0.3, 0.3, 0.3), fill=(0.35, 0.36, 0.4), width=0.5)
    for d in plan.get("doors") or []:
        if d.get("swing"):
            cx, cy, r, a0, a1 = d["swing"]
            a1 = a1 if a1 > a0 else a1 + 360
            pts = [P((cx + r * math.cos(math.radians(a)), cy + r * math.sin(math.radians(a)))) for a in [a0 + (a1 - a0) * t / 16 for t in range(17)]]
            pg.draw_polyline(pts, color=(0.6, 0.27, 0.03), width=0.7)
    clear = F.clearances()
    for i in LF.items(lay):
        if not i.placed or i.kind == "under":
            continue
        sh = F.shapes(i.kind, i.x, i.y, i.L, i.D, i.rot, clear)
        f = sh["F"]
        for z in sh["Z"]:
            pg.draw_rect(pymupdf.Rect(P((z[0], z[3])), P((z[2], z[1]))), color=None, fill=(0.05, 0.42, 0.36), fill_opacity=0.06, width=0)
        rect = pymupdf.Rect(P((f[0], f[3])), P((f[2], f[1])))
        pg.draw_rect(rect, color=(0.05, 0.42, 0.36), fill=(1, 1, 1), width=0.8)
        tag = "".join(w[0] for w in i.name.split()[:3] if w[0].isalpha()).upper()
        fs = max(3.5, min(7, rect.height * 0.4, rect.width * 0.3))
        pg.insert_text(pymupdf.Point(rect.x0 + 2, rect.y0 + rect.height / 2 + fs / 3), tag, fontsize=fs, fontname="helv", color=(0.05, 0.42, 0.36))
    from . import layoutcheck as LC
    for b in LC.future_seats(lay, rows, LF.items(lay), clear)[0]:          # room for more seats, when the client asks (dotted)
        pg.draw_rect(pymupdf.Rect(P((b[0], b[3])), P((b[2], b[1]))), color=(0.42, 0.42, 0.4), width=0.6, dashes="[2 2] 0")
    tall = [i for i in LF.items(lay) if i.placed and i.kind == "storage" and (i.H or 0) > 1200]
    for i in tall:                                                       # tall storage: "FIX" on it (fixed to the wall / back to back)
        f = F.shapes(i.kind, i.x, i.y, i.L, i.D, i.rot, clear)["F"]
        rect = pymupdf.Rect(P((f[0], f[3])), P((f[2], f[1])))
        pg.insert_text(pymupdf.Point(rect.x1 - 14, rect.y0 + 6), "FIX", fontsize=4.5, fontname="hebo", color=(0.73, 0.11, 0.11))
    by = {r.room: r for r in rows}
    for pr in plan.get("rooms") or []:
        r = by.get(pr["id"])
        c = P((min(p[0] for p in pr["poly"]), max(p[1] for p in pr["poly"])))   # the room's top-left corner, clear of the furniture
        z = LR.size(r) if r else None
        pg.insert_text(pymupdf.Point(c.x + 6, c.y + 12), (r.name if r else pr["name"])[:30], fontsize=8, fontname="hebo", color=(0.2, 0.2, 0.2))
        if z:
            pg.insert_text(pymupdf.Point(c.x + 6, c.y + 21), "%d x %d%s" % (z[0], z[1], "" if r.verified else " (not site-verified)"), fontsize=6, fontname="helv", color=(0.35, 0.35, 0.35))
    # right column: schedule, then the title block
    X = W - M - side
    pg.draw_line(pymupdf.Point(X, M), pymupdf.Point(X, H - M), color=(0, 0, 0), width=0.8)
    y = M + 22
    pg.insert_text(pymupdf.Point(X + 10, y), "FURNITURE SCHEDULE", fontsize=9, fontname="hebo"); y += 14
    for row in schedule(lay, rows)[:40]:
        tag = "".join(w[0] for w in row["item"].split()[:3] if w[0].isalpha()).upper()
        pg.insert_text(pymupdf.Point(X + 10, y), "%-4s %s" % (tag, row["item"][:28]), fontsize=6.5, fontname="helv")
        pg.insert_text(pymupdf.Point(X + 10, y + 8), "     %s · %d no. · %s · %s" % (row["size"], row["qty"], row["std"], row["room"][:18]), fontsize=5.8, fontname="helv", color=(0.35, 0.35, 0.35))
        y += 18
    tb = pymupdf.Rect(X, H - M - 190, W - M, H - M)
    pg.draw_line(tb.tl, tb.tr, color=(0, 0, 0), width=0.8)
    lines = [("hebo", 13, COMPANY), ("helv", 8, "Furniture layout plan"),
             ("helv", 8, "Project %s · %s" % (o.source_ref, o.client.name[:40])),
             ("helv", 8, "Layout Rev %s · scale 1:%d (A3)" % (lay.rev, scale)),
             ("helv", 8, "Date %s" % datetime.date.today().strftime("%d %b %Y")),
             ("helv", 8, "Designer: %s" % (lay.designer_ok or "not approved yet")),
             ("helv", 8, "Approved: %s" % (lay.kushal_ok or "not approved yet")),
             ("helv", 6.5, "All sizes in mm. Check site sizes before production."),
             ("helv", 6.5, "Rooms marked 'not site-verified' use the client's sizes.")]
    if tall:
        lines.append(("hebo", 6.5, "FIX: tall storage fixed to the wall or back to back (no toppling)."))
    if (lay.site or {}).get("growth"):
        lines.append(("helv", 6.5, "Dotted: room for %s%% more seats (future)." % lay.site["growth"]))
    y = tb.y0 + 20
    for font, size, text in lines:
        pg.insert_text(pymupdf.Point(X + 10, y), text, fontsize=size, fontname=font); y += size + 7
    if not approved:
        pg.insert_text(pymupdf.Point(M + 30, H - M - 20), "DRAFT: NOT APPROVED", fontsize=22, fontname="hebo", color=(0.73, 0.11, 0.11))
    doc.save(path); doc.close()
    return path
