"""Layout tool (issues #102 / #103), step 4: furniture, placed by rules from the brief only.

- Each brief line is matched to a standard item on the Standards page (desk/standards.py). An item the rules can't match is
  asked about (pick the standard item), never guessed. Nothing is added that the brief doesn't ask for.
- Standard sizes first: a size given in the brief that is a standard size stays standard; another size is custom, with the
  reason. With no size in the brief, the first standard size with which every item of the line fits is chosen, and shown.
- Clearances come from Standards: the chair zone (700) in front of a desk is never inside an aisle; a secondary aisle (900)
  is kept beyond the chair zones; a main aisle (1200) runs along the wall with the room's door in larger rooms; door swings
  are kept clear (+150); columns are worked round; storage keeps 900 in front; tables keep their chairs' space all round.
- Strength check on every size (spans, boards, wall fixing): an unsafe size is blocked, with the nearest safe size.
- What doesn't fit is a red flag ("only 18 of 24 fit"); nothing is squeezed.
All sizes in mm, in the plan's drawing coordinates (y up). A room's site size, when measured, replaces its client size."""
import re
from . import db, standards

# (pattern on the brief line's item, standard key, kind)
MATCH = [
    (r"\bl[- ]?shape", "ws_l", "desk"),
    (r"work ?stations?|\bws\b|linear desk|work ?desk", "ws_linear", "desk"),
    (r"manager", "manager_table", "desk"),
    (r"director|\bmd\b|ceo|chairman", "director_table", "desk"),
    (r"conference|board ?room", "conference", "conference"),
    (r"meeting|discussion|round table", "meeting_round", "round"),
    (r"side unit", "side_unit", "storage"),
    (r"pedestal", "pedestal", "under"),
    (r"credenza|low (height )?storage", "low_storage", "storage"),
    (r"mid (height )?storage", "mid_storage", "storage"),
    (r"tall (height )?storage|full height storage|almirah|cupboard", "tall_storage", "storage"),
    (r"locker", "locker", "storage"),
    (r"book ?(shelf|shelves|case)", "bookshelf", "storage"),
    (r"planter", "planter", "storage"),
    (r"reception", "reception", "desk"),
    (r"caf[eé] table", "cafe_table", "round"),
    (r"pantry counter", "pantry_counter", "storage"),
    (r"high table|bar table", "high_table", "round"),
    (r"training", "training_table", "desk"),
    (r"podium|lectern", "podium", "chair"),
    (r"\btv\b|media unit", "media_unit", "storage"),
    (r"wardrobe", "wardrobe", "storage"),
    (r"l[- ]?shape(d)? sofa", "sofa_l", "seat"),
    (r"(3|three)[- ]?seat", "sofa_3", "seat"),
    (r"(2|two)[- ]?seat", "sofa_2", "seat"),
    (r"(1|one|single)[- ]?seat", "sofa_1", "seat"),
    (r"cent(re|er) table|coffee table", "centre_table", "chair"),
    (r"side table|corner table", "side_table", "chair"),
    (r"lounge chair|accent chair", "lounge_chair", "chair"),
    (r"visitor chair", "visitor_chair", "chair"),
    (r"bench|waiting", "bench", "seat"),
]
KIND = {key: kind for _, key, kind in MATCH}
KIND["ws_l"] = "desk"


def match(what):
    """-> the standard key of a brief item, or "" when the rules can't tell (then the designer is asked)."""
    w = (what or "").lower()
    if re.search(r"\bsofa\b", w) and not re.search(r"seat|l[- ]?shape", w):
        return ""                                                        # a sofa: 1, 2 or 3 seats? asked
    for pat, key, _ in MATCH:
        if re.search(pat, w):
            return key
    return ""


def options(key):
    """-> standard (L, D, H) sizes of an item, smallest first ([] when the table gives no length, e.g. "L as the desk")."""
    z = standards.size(key)
    Ls, Ds, Hs = z["L"], z["D"] or z["L"], z["H"] or [0]
    if not Ls:
        return []
    if key in ("meeting_round", "cafe_table"):                           # round: diameter (and a square café table)
        return [(d, d, Hs[0]) for d in Ls]
    return [(l, d, Hs[0]) for l in Ls for d in Ds][:12]


# ---- strength check -------------------------------------------------------------------------------------------------------

def check(kind, L, D, H):
    """-> [dict(level, text, safe)] for a size: level "block" (can't be made safely; safe = the nearest safe size) or "note"."""
    out = []
    bl, bw = standards.value("board_length"), standards.value("board_width")
    if kind in ("desk", "conference", "round") and min(L, D) > bw:
        out.append(dict(level="block", text="A top of %d x %d is deeper than a board (%d): it can't be made in one piece" % (L, D, bw),
                        safe=[L, bw, H] if L >= D else [bw, D, H]))
    if kind in ("desk", "conference", "round"):
        if max(L, D) > bl:
            out.append(dict(level="note", text="Top longer than a board (%d): in 2 pieces, joint in the middle" % bl, safe=None))
        if max(L, D) > standards.value("top_span_25"):
            out.append(dict(level="note", text="Top span over %d: needs a middle leg or support" % standards.value("top_span_25"), safe=None))
    if kind == "storage":
        if H and H > bl:
            out.append(dict(level="block", text="Height %d is more than a board (%d): the side panel can't be made in one piece" % (H, bl), safe=[L, D, bl]))
        if D > standards.value("drawer_depth") + 300:
            out.append(dict(level="block", text="Storage %d deep is past what shutters and shelves carry safely" % D, safe=[L, standards.value("drawer_depth"), H]))
        if L > standards.value("shelf_span_18"):
            out.append(dict(level="note", text="Wider than an 18 mm shelf spans (%d): needs a vertical divider" % standards.value("shelf_span_18"), safe=None))
        if H and H > standards.value("tall_unit_wall_fix"):
            out.append(dict(level="note", text="Taller than %d: wall fixing required" % standards.value("tall_unit_wall_fix"), safe=None))
    return out


# ---- rectangles -------------------------------------------------------------------------------------------------------------

def _hit(a, b):
    """Two rectangles (x0, y0, x1, y1) overlap (touching is not overlapping)."""
    return a[0] < b[2] - 1 and b[0] < a[2] - 1 and a[1] < b[3] - 1 and b[1] < a[3] - 1


def _inside(a, room):
    return a[0] >= room[0] - 1 and a[1] >= room[1] - 1 and a[2] <= room[2] + 1 and a[3] <= room[3] + 1


def shapes(kind, x, y, L, D, rot, clear):
    """An item at (x, y) (its footprint's lower-left corner) facing rot (where its front / chair side is: 0 = +y, 90 = +x,
    180 = -y, 270 = -x). -> dict(F=footprint, Z=[zones], A=[aisle strips], W=[free space], S=[storage fronts]).
    Kushal 06-Dec-2026: behind a user 1000 to a wall / storage / column / other furniture (W) and 1500 back to back (two Z of
    750 meet); 600 in front of storage (S), which may open into a passage; 1200 between cafeteria tables (600 round each)."""
    w, d = (L, D) if rot in (0, 180) else (D, L)
    F = (x, y, x + w, y + d)
    b2b = clear.get("back_to_back") or 2 * clear["chair_zone"]
    zd, ad, around = {"desk": (b2b / 2, 0, False), "seat": (clear["seating_path"], 0, False), "conference": (clear["conference_wall"], 0, True),
                      "round": ((clear.get("cafe_gap") or 2 * clear["chair_zone"]) / 2, 0, True)}.get(kind, (0, 0, False))

    def front(depth, off=0):
        if rot == 0:
            return (F[0], F[3] + off, F[2], F[3] + off + depth)
        if rot == 180:
            return (F[0], F[1] - off - depth, F[2], F[1] - off)
        if rot == 90:
            return (F[2] + off, F[1], F[2] + off + depth, F[3])
        return (F[0] - off - depth, F[1], F[0] - off, F[3])
    if around:
        Z = [(F[0] - zd, F[1] - zd, F[2] + zd, F[1]), (F[0] - zd, F[3], F[2] + zd, F[3] + zd), (F[0] - zd, F[1], F[0], F[3]), (F[2], F[1], F[2] + zd, F[3])]
    else:
        Z = [front(zd)] if zd else []
    A = [front(ad, zd)] if ad else []
    W = [front(clear["chair_zone"])] if kind == "desk" else []
    S = [front(clear["storage_front"])] if kind == "storage" else []
    return dict(F=F, Z=Z, A=A, W=W, S=S)


def fits(sh, room, taken, hard):
    """The item's shapes against the room and what is there. taken: [(kind, rect)] kinds F (footprint) / Z (chair zone) /
    A (aisle) / M (main aisle) / W (free space behind a user) / S (storage front); hard: columns and door swings.
    A chair zone is never inside an aisle; aisles share with aisles; free space (W) keeps out furniture only; a storage front
    keeps out furniture and chair zones but may open into a passage."""
    W, S = sh.get("W", []), sh.get("S", [])
    if not _inside(sh["F"], room) or not all(_inside(z, room) for z in sh["Z"] + sh["A"] + W + S):
        return False
    if any(_hit(sh["F"], h) for h in hard) or any(_hit(sh["F"], t) for k, t in taken):
        return False
    for r in sh["Z"]:
        if any(_hit(r, h) for h in hard) or any(_hit(r, t) for k, t in taken if k not in ("W",)):
            return False
    for a in sh["A"]:
        if any(_hit(a, h) for h in hard) or any(_hit(a, t) for k, t in taken if k in ("F", "Z", "S")):
            return False
    for r in W:
        if any(_hit(r, h) for h in hard) or any(_hit(r, t) for k, t in taken if k == "F"):
            return False
    for r in S:
        if any(_hit(r, h) for h in hard) or any(_hit(r, t) for k, t in taken if k in ("F", "Z")):
            return False
    return True


def _cands(room, taken, w, d):
    xs = {room[0], room[2] - w} | {t[2] for _, t in taken} | {t[0] - w for _, t in taken}
    ys = {room[1], room[3] - d} | {t[3] for _, t in taken} | {t[1] - d for _, t in taken}
    return sorted(((x, y) for x in xs for y in ys if room[0] - 1 <= x <= room[2] - w + 1 and room[1] - 1 <= y <= room[3] - d + 1),
                  key=lambda p: (round(p[1]), round(p[0])))


def place_one(kind, L, D, room, taken, hard, clear):
    """-> (x, y, rot, shapes) of the first place the item fits (bottom-left first), or None."""
    for rot in (0, 180, 90, 270):
        w, d = (L, D) if rot in (0, 180) else (D, L)
        zd = max(clear["chair_zone"], clear["storage_front"], clear["conference_wall"])
        for x, y in _cands(room, taken, w, d):
            for dx, dy in ((0, 0), (0, zd), (zd, 0), (0, -zd), (-zd, 0)) if kind in ("conference", "round") else ((0, 0),):
                sh = shapes(kind, x + dx, y + dy, L, D, rot, clear)
                if fits(sh, room, taken, hard):
                    return x + dx, y + dy, rot, sh
    return None


def grid_desks(box, taken, hard, clear, L, D, qty, door=None):
    """Workstations in straight rows (Kushal 06-Dec-2026): desks back to back in pairs of rows, 1500 between the desk edges of
    users sitting back to back, 1000 from a user to a wall, a 900 passage at the end of the rows (the end nearer the door).
    Tries rows across and along the room and both ways of starting at the wall; keeps the one that seats the most.
    -> [(x, y, rot, shapes)] (at most qty)."""
    b2b = clear.get("back_to_back") or 1500
    cz = clear["chair_zone"]
    pw = clear["secondary_aisle"]
    best = []
    for axis in ("x", "y"):
        u0, u1, v0, v1 = (box[0], box[2], box[1], box[3]) if axis == "x" else (box[1], box[3], box[0], box[2])
        for start in ("desk", "chair"):
            rows, v, d = [], (v0 if start == "desk" else v0 + cz), ("+" if start == "desk" else "-")
            while v + D <= v1 + 1:
                rows.append((v, d))
                v, d = (v + D + b2b, "-") if d == "+" else (v + D, "+")
            for pass_at in ("lo", "hi"):
                if door is not None:
                    du = door[0] if axis == "x" else door[1]
                    if (pass_at == "lo") != (abs(du - u0) <= abs(du - u1)):
                        continue
                us, u = [], (u0 + pw if pass_at == "lo" else u0)
                while u + L <= (u1 if pass_at == "lo" else u1 - pw) + 1:
                    us.append(u); u += L
                t2, got = list(taken), []
                for v, d in rows:
                    for u in us:
                        if len(got) >= qty:
                            break
                        if axis == "x":
                            x, y, rot = u, v, (0 if d == "+" else 180)
                        else:
                            x, y, rot = v, u, (90 if d == "+" else 270)
                        sh = shapes("desk", x, y, L, D, rot, clear)
                        if fits(sh, box, t2, hard):
                            got.append((x, y, rot, sh)); take(t2, sh)
                if len(got) > len(best):
                    best = got
                if len(best) >= qty:
                    return best
    return best


def take(taken, sh):
    taken.append(("F", sh["F"]))
    taken += [("Z", z) for z in sh["Z"]] + [("A", a) for a in sh["A"]] + [("W", w) for w in sh.get("W", [])] + [("S", x) for x in sh.get("S", [])]


# ---- a room ---------------------------------------------------------------------------------------------------------------

def clearances():
    return {k: standards.value(k) for k in ("chair_zone", "main_aisle", "secondary_aisle", "conference_wall", "storage_front",
                                            "door_swing", "column_passage", "seating_path", "back_to_back", "cafe_gap")}


def room_box(plan_room, r):
    """The room's rectangle: from the plan's room (lower-left corner), at the site size when measured."""
    xs = [p[0] for p in plan_room["poly"]]; ys = [p[1] for p in plan_room["poly"]]
    x0, y0 = min(xs), min(ys)
    w, l = (r.site_w, r.site_l) if r.site_w and r.site_l else (max(xs) - x0, max(ys) - y0)
    return (x0, y0, x0 + w, y0 + l)


def obstacles(plan, box, clear):
    """Columns (with passage room for chairs only where the column is free-standing) and door swings (+ the door clearance)."""
    hard = []
    for c in plan.get("columns") or []:
        xs = [p[0] for p in c]; ys = [p[1] for p in c]
        hard.append((min(xs), min(ys), max(xs), max(ys)))
    for d in plan.get("doors") or []:
        if d.get("swing"):
            import math
            cx, cy, rr, a0, a1 = d["swing"]
            pts = [(cx, cy)] + [(cx + rr * math.cos(math.radians(a)), cy + rr * math.sin(math.radians(a))) for a in (a0, (a0 + a1) / 2 if a1 > a0 else (a0 + a1 + 360) / 2, a1)]
            m = clear["door_swing"]
            hard.append((min(p[0] for p in pts) - m, min(p[1] for p in pts) - m, max(p[0] for p in pts) + m, max(p[1] for p in pts) + m))
    return [h for h in hard if _hit(h, box)]


def main_aisle(plan, box, clear, n_desks):
    """A main aisle (1200) along the wall nearest the room's door, in a room with 6 or more desks; else None."""
    if n_desks < 6:
        return None
    doors = [d["at"] for d in plan.get("doors") or [] if box[0] - 300 <= d["at"][0] <= box[2] + 300 and box[1] - 300 <= d["at"][1] <= box[3] + 300]
    if not doors:
        return None
    x, y = doors[0]
    m = clear["main_aisle"]
    side = min((abs(y - box[1]), "s"), (abs(y - box[3]), "n"), (abs(x - box[0]), "w"), (abs(x - box[2]), "e"))[1]
    return {"s": (box[0], box[1], box[2], box[1] + m), "n": (box[0], box[3] - m, box[2], box[3]),
            "w": (box[0], box[1], box[0] + m, box[3]), "e": (box[2] - m, box[1], box[2], box[3])}[side]


def lines_of(r):
    """The room's brief lines with their standard item and size. -> [dict(k, b, key, kind, L, D, H, custom, reason, ask, opts)]"""
    out = []
    for k, b in enumerate(r.brief or []):
        key = b.get("std") or match(b.get("what"))
        x = dict(k=k, b=b, key=key, kind=KIND.get(key, ""), L=0, D=0, H=0, custom=False, reason="", ask="", opts=[])
        if not key:
            x["ask"] = "Which standard item is \"%s\"?" % b.get("what")
            out.append(x); continue
        opts = options(key)
        x["opts"] = opts
        s = b.get("sizes") or []
        if len(s) >= 2:
            L, D = s[0], s[1]
            H = s[2] if len(s) > 2 else (opts[0][2] if opts else 0)
            x.update(L=L, D=D, H=H)
            if not any((L, D) in ((o[0], o[1]), (o[1], o[0])) for o in opts):
                x.update(custom=True, reason="size in the brief is not a standard size")
        elif b.get("pick"):
            x.update(L=b["pick"][0], D=b["pick"][1], H=b["pick"][2])
        elif not opts:
            x["ask"] = "What size is \"%s\"? The standard gives no length: add it to the brief line (e.g. 1200 x 350)." % b.get("what")
        out.append(x)
    return out


def plan_room(plan, r, lines, clear, fixed=()):
    """Places the room's lines. -> (items, flags). Items: dict(k, n, key, kind, name, L, D, H, custom, reason, x, y, rot, placed,
    flags). With no size in the brief, the first standard size with which all of the line fits is chosen."""
    pr = next((p for p in plan.get("rooms") or [] if p["id"] == r.room), None)
    if pr is None:
        return [], ["The room is no longer on the plan"]
    box = room_box(pr, r)
    hard = obstacles(plan, box, clear)
    n_desks = sum(int(x["b"].get("qty") or 0) for x in lines if x["kind"] == "desk")
    taken = [("M", m) for m in [main_aisle(plan, box, clear, n_desks)] if m]
    items, flags = [], []
    order = sorted(lines, key=lambda x: ({"conference": 0, "desk": 1, "round": 2, "seat": 3, "storage": 4}.get(x["kind"], 5), x["k"]))
    for x in order:
        if x["ask"]:
            continue
        name = standards.item_name(x["key"])
        qty = int(x["b"].get("qty") or 0)
        if x["kind"] == "under":                                         # pedestals go under the desks: no floor space of their own
            for n in range(qty):
                items.append(dict(k=x["k"], n=n + 1, key=x["key"], kind="under", name=name, L=x["L"] or x["opts"][0][0], D=x["D"] or x["opts"][0][1],
                                  H=x["H"] or x["opts"][0][2], custom=x["custom"], reason=x["reason"], x=0, y=0, rot=0, placed=False, flags=["under the desks"]))
            continue
        tries = [(x["L"], x["D"], x["H"])] if x["L"] else x["opts"]
        best = None
        for L, D, H in tries:
            t2 = list(taken); got = []
            if x["kind"] == "desk" and qty >= 2:                      # workstations: straight rows with the passages Kushal set
                doors = [d["at"] for d in plan.get("doors") or [] if box[0] - 300 <= d["at"][0] <= box[2] + 300 and box[1] - 300 <= d["at"][1] <= box[3] + 300]
                for p in grid_desks(box, t2, hard, clear, L, D, qty, doors[0] if doors else None):
                    got.append(p); take(t2, p[3])
            for n in range(len(got), qty):
                p = place_one(x["kind"], L, D, box, t2, hard, clear)
                if p is None:
                    break
                got.append(p); take(t2, p[3])
            if best is None or len(got) > len(best[1]):
                best = ((L, D, H), got, t2)
            if len(got) == qty:
                break
        (L, D, H), got, taken = best
        chk = check(x["kind"], L, D, H) if x["custom"] else []
        for n in range(qty):
            p = got[n] if n < len(got) else None
            it = dict(k=x["k"], n=n + 1, key=x["key"], kind=x["kind"], name=name, L=L, D=D, H=H, custom=x["custom"], reason=x["reason"],
                      x=p[0] if p else 0, y=p[1] if p else 0, rot=p[2] if p else 0, placed=bool(p),
                      flags=[c["text"] for c in chk], block=[c for c in chk if c["level"] == "block"])
            items.append(it)
        if len(got) < qty:
            flags.append("Only %d of %d %s fit in %s with the clearances" % (len(got), qty, x["b"].get("what") or name, r.name))
        for c in chk:
            if c["level"] == "block":
                flags.append("%s: %s. Nearest safe size: %s" % (x["b"]["text"], c["text"], " x ".join(str(v) for v in c["safe"] if v)))
    return items, flags


def conflicts(plan, r, items, clear):
    """For items moved by hand: which overlap another item, a zone, a column or a door swing, or leave the room. -> {id: text}"""
    pr = next((p for p in plan.get("rooms") or [] if p["id"] == r.room), None)
    if pr is None:
        return {}
    box = room_box(pr, r)
    hard = obstacles(plan, box, clear)
    out = {}
    sh = {i.id: shapes(i.kind, i.x, i.y, i.L, i.D, i.rot, clear) for i in items if i.placed and i.kind != "under"}
    for i in items:
        if i.id not in sh:
            continue
        taken = []
        for j, s in sh.items():
            if j != i.id:
                take(taken, s)
        if not fits(sh[i.id], box, taken, hard):
            out[i.id] = "clashes with a wall, a column, a door swing, another item or its chair / aisle space"
    return out
