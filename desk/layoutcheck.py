"""v5 (Kushal 06-Dec-2026): the layout check, rule by rule, as Kushal answered them one by one.

Every rule gives a row: ok | ask (confirm, never stops) | bad (fix before the client sees the layout).
Movement is measured on a grid of the room (150 mm): a 900 mm wide person route can pass where a cell is at least 450 mm
from furniture, columns and walls. From the room's doors the reachable routes are found; every seat must reach one, and a
route closed at one end (a dead end) may be at most 6 m long, measured along the middle of the route."""
import math
import numpy as np
from . import furniture as F, standards

CELL = 150


def _v(key, default):
    try:
        return standards.value(key) or default
    except KeyError:
        return default


def _doors(plan, box):
    return [d["at"] for d in plan.get("doors") or [] if box[0] - 300 <= d["at"][0] <= box[2] + 300 and box[1] - 300 <= d["at"][1] <= box[3] + 300]


def _grid(box, blocks):
    """-> (free mask, distance to the nearest block or wall in mm)."""
    nx, ny = max(1, int(math.ceil((box[2] - box[0]) / CELL))), max(1, int(math.ceil((box[3] - box[1]) / CELL)))
    free = np.ones((ny, nx), dtype=bool)
    for b in blocks:
        x0 = max(0, int((b[0] - box[0]) // CELL)); x1 = min(nx, int(math.ceil((b[2] - box[0]) / CELL)))
        y0 = max(0, int((b[1] - box[1]) // CELL)); y1 = min(ny, int(math.ceil((b[3] - box[1]) / CELL)))
        if x1 > x0 and y1 > y0:
            free[y0:y1, x0:x1] = False
    # distance (in cells) to the nearest blocked cell or the room edge, chessboard steps: good enough at 150 mm
    big = nx + ny
    d = np.where(free, big, 0).astype(np.int32)
    pad = np.zeros((ny + 2, nx + 2), dtype=np.int32); pad[1:-1, 1:-1] = d
    for _ in range(big):
        m = pad[1:-1, 1:-1]
        nb = np.minimum.reduce([pad[:-2, 1:-1], pad[2:, 1:-1], pad[1:-1, :-2], pad[1:-1, 2:]]) + 1
        new = np.minimum(m, nb)
        if np.array_equal(new, m):
            break
        pad[1:-1, 1:-1] = new
    dist = pad[1:-1, 1:-1] * CELL - CELL / 2
    return free, dist


def _flood(ok, seeds):
    ny, nx = ok.shape
    seen = np.zeros_like(ok)
    st = [(y, x) for y, x in seeds if 0 <= y < ny and 0 <= x < nx and ok[y, x]]
    for y, x in st:
        seen[y, x] = True
    while st:
        y, x = st.pop()
        for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            a, b = y + dy, x + dx
            if 0 <= a < ny and 0 <= b < nx and ok[a, b] and not seen[a, b]:
                seen[a, b] = True; st.append((a, b))
    return seen


def _thin(m):
    """Zhang-Suen thinning: the middle line of each route."""
    img = np.pad(m.astype(np.uint8), 1)
    changed = True
    while changed:
        changed = False
        for step in (0, 1):
            P = img
            p2, p3, p4, p5 = P[:-2, 1:-1], P[:-2, 2:], P[1:-1, 2:], P[2:, 2:]
            p6, p7, p8, p9 = P[2:, 1:-1], P[2:, :-2], P[1:-1, :-2], P[:-2, :-2]
            nb = [p2, p3, p4, p5, p6, p7, p8, p9]
            B = sum(n.astype(int) for n in nb)
            A = sum(((nb[i] == 0) & (nb[(i + 1) % 8] == 1)).astype(int) for i in range(8))
            c = P[1:-1, 1:-1] == 1
            if step == 0:
                cond = c & (B >= 2) & (B <= 6) & (A == 1) & ((p2 * p4 * p6) == 0) & ((p4 * p6 * p8) == 0)
            else:
                cond = c & (B >= 2) & (B <= 6) & (A == 1) & ((p2 * p4 * p8) == 0) & ((p2 * p6 * p8) == 0)
            if cond.any():
                img[1:-1, 1:-1][cond] = 0
                changed = True
    return img[1:-1, 1:-1].astype(bool)


def _dead_ends(sk, exits_cells, near):
    """Longest route closed at one end, in mm: from each end of the middle line (not at a door) to the first junction."""
    ny, nx = sk.shape
    pts = set(zip(*np.nonzero(sk)))

    def nbs(p):
        y, x = p
        return [(y + a, x + b) for a in (-1, 0, 1) for b in (-1, 0, 1) if (a or b) and (y + a, x + b) in pts]
    worst = 0
    for p in pts:
        if len(nbs(p)) != 1 or any(abs(p[0] - e[0]) + abs(p[1] - e[1]) <= near for e in exits_cells):
            continue
        prev, cur, L = None, p, 0.0
        while True:
            nx_ = [q for q in nbs(cur) if q != prev]
            if len(nx_) != 1:
                break
            q = nx_[0]
            L += CELL * (1.414 if q[0] != cur[0] and q[1] != cur[1] else 1)
            prev, cur = cur, q
            if L > 50000:
                break
        worst = max(worst, L + 450)                                     # the route's half width at its closed end
    return worst


def movement(plan, r, items, clear):
    """One room: -> dict(seats, unreached [item ids], dead_end mm, doors, turn (bool: a 1500 turning space), people)."""
    pr = next((p for p in plan.get("rooms") or [] if p["id"] == r.room), None)
    if pr is None:
        return None
    box = F.room_box(pr, r)
    route = _v("exit_path", 900)
    blocks = []
    for c in plan.get("columns") or []:
        xs = [p[0] for p in c]; ys = [p[1] for p in c]
        blocks.append((min(xs), min(ys), max(xs), max(ys)))
    placed = [i for i in items if i.placed and i.kind != "under"]
    for i in placed:
        blocks.append(F.shapes(i.kind, i.x, i.y, i.L, i.D, i.rot, clear)["F"])
    free, dist = _grid(box, blocks)
    walk = free & (dist >= route / 2)
    doors = _doors(plan, box)
    cell = lambda p: (int((p[1] - box[1]) // CELL), int((p[0] - box[0]) // CELL))
    seeds = []
    for d in doors:
        cy, cx = cell(d)
        reach = int(1000 // CELL)
        seeds += [(y, x) for y in range(cy - reach, cy + reach + 1) for x in range(cx - reach, cx + reach + 1)]
    seen = _flood(walk, seeds)
    seats, unreached, people = 0, [], 0
    for i in placed:
        sh = F.shapes(i.kind, i.x, i.y, i.L, i.D, i.rot, clear)
        n = {"desk": 1, "round": 4, "conference": max(2, int(2 * max(i.L, i.D) // 700)), "seat": max(1, int(max(i.L, i.D) // 600))}.get(i.kind, 0)
        if not n:
            continue
        people += n; seats += 1
        z = (sh["Z"] or [sh["F"]])
        ok = False
        for zz in z:
            y0, x0 = cell((zz[0] - 600, zz[1] - 600)); y1, x1 = cell((zz[2] + 600, zz[3] + 600))
            y0, x0 = max(0, y0), max(0, x0); y1, x1 = min(seen.shape[0] - 1, y1), min(seen.shape[1] - 1, x1)
            if y1 >= y0 and x1 >= x0 and seen[y0:y1 + 1, x0:x1 + 1].any():
                ok = True; break
        if not ok:
            unreached.append(i.id)
    dead = _dead_ends(_thin(seen), [cell(d) for d in doors], int(1500 // CELL)) if seen.any() else 0
    turn = bool((free & (dist >= _v("wheelchair_turn", 1500) / 2)).any())
    return dict(seats=seats, unreached=unreached, dead_end=dead, doors=len(doors), turn=turn, people=people, box=box)


def rows(lay, rooms, fv):
    """Every rule's row for the Check step. -> [dict(st, rule, fix, go)]"""
    out = []

    def add(st, rule, fix="", go="?step=furniture"):
        out.append(dict(st=st, rule=rule, fix=fix, go=go))
    clear = F.clearances()
    plan = lay.plan or {}
    site = dict(lay.site or {})
    by_room = fv["by_room"]
    # the brief and the placing
    add("bad" if fv["stale"] else "ok", "Layout made from the latest rooms and brief", "The rooms or the brief changed: suggest the layout again" if fv["stale"] else "")
    add("bad" if fv["asks"] else "ok", "Every brief line matched to a library product", ("%s: %s" % (fv["asks"][0][0].name, fv["asks"][0][1]["ask"])) if fv["asks"] else "")
    add("bad" if fv["unplaced"] else "ok", "Every item placed", "%d not placed" % len(fv["unplaced"]) if fv["unplaced"] else "")
    for t in fv["flags"]:
        add("bad", t)
    add("bad" if fv["blocked"] else "ok", "Sizes safe for strength (spans, boards, wall fixing)", "%d unsafe size%s" % (len(fv["blocked"]), "s" if len(fv["blocked"]) != 1 else "") if fv["blocked"] else "")
    nc = len(fv["clash"])
    add("bad" if nc else "ok", "Behind a user %s to a wall / storage / column, %s back to back" % (clear["chair_zone"], clear["back_to_back"]),
        "%d item%s moved into a clash (red on the plan)" % (nc, "s" if nc != 1 else "") if nc else "")
    add("bad" if nc else "ok", "Door swings and columns clear; %s in front of storage (900 when it opens into a passage)" % clear["storage_front"])
    # movement, room by room
    unreached, dead, over, turn_rooms = [], [], [], []
    for r in rooms:
        its = by_room.get(r.id) or []
        if not its:
            continue
        m = movement(plan, r, its, clear)
        if not m:
            continue
        if m["unreached"]:
            unreached.append("%s: %d seat%s" % (r.name, len(m["unreached"]), "s" if len(m["unreached"]) != 1 else ""))
        if m["dead_end"] > _v("dead_end", 6000):
            dead.append("%s: %.1f m" % (r.name, m["dead_end"] / 1000))
        if m["people"] > _v("two_exits_over", 50) and m["doors"] < 2:
            over.append("%s: %d people, %d way out" % (r.name, m["people"], m["doors"]))
        if not m["turn"]:
            turn_rooms.append(r.name)
    add("bad" if unreached else "ok", "Every seat reaches a door along a passage of %s or more" % _v("exit_path", 900), "; ".join(unreached))
    add("bad" if dead else "ok", "No dead-end passage longer than %.0f m" % (_v("dead_end", 6000) / 1000), "; ".join(dead))
    add("bad" if over else "ok", "Two ways out of a room for more than %s people" % _v("two_exits_over", 50), "; ".join(over))
    if site.get("wheelchair"):
        add("bad" if turn_rooms else "ok", "Wheelchair: route 900 wide and a 1500 turning space (asked by the client)", "No turning space in " + ", ".join(turn_rooms) if turn_rooms else "")
    # power and data points
    pts = plan.get("power") or []
    desks = [i for its in by_room.values() for i in its if i.kind == "desk" and i.placed]
    if desks:
        if not pts:
            add("ask", "Workstation clusters near floor power / data points", "The plan shows no power points: confirm with the electrician", "?step=plan")
        else:
            reach = _v("power_reach", 1500)
            far = [i for i in desks if min(_gap(F.shapes(i.kind, i.x, i.y, i.L, i.D, i.rot, clear)["F"], p) for p in pts) > reach]
            add("ask" if far else "ok", "Workstation clusters within %s of a floor power / data point" % reach,
                "%d workstation%s farther" % (len(far), "s" if len(far) != 1 else "") if far else "")
    # tall storage, windows, ceiling
    tall = [i for its in by_room.values() for i in its if i.kind == "storage" and i.placed and (i.H or 0) > 900]
    wins = plan.get("windows") or []
    blocked = [i for i in tall if any(_touches(F.shapes(i.kind, i.x, i.y, i.L, i.D, i.rot, clear)["F"], w, 600) for w in wins)]
    add("bad" if blocked else "ok", "Mid / full-height storage not in front of a window (low storage may sit under one)",
        "%d storage%s in front of a window" % (len(blocked), "s" if len(blocked) != 1 else "") if blocked else "")
    full = [i for i in tall if (i.H or 0) >= 2000]
    if full:
        ceil = site.get("ceiling")
        if not ceil:
            add("ask", "Full-height storage under the beam / false ceiling with %s spare" % _v("ceiling_spare", 100), "Give the clear height below (site facts)", "?step=check#site")
        else:
            hi = [i for i in full if i.H + _v("ceiling_spare", 100) > ceil]
            add("bad" if hi else "ok", "Full-height storage under the beam / false ceiling (%s clear) with %s spare" % (ceil, _v("ceiling_spare", 100)),
                "%d storage%s too tall" % (len(hi), "s" if len(hi) != 1 else "") if hi else "")
    # delivery: only a warning (Kushal)
    lift = [site.get(k) for k in ("lift_w", "lift_d", "lift_h")]
    door = site.get("door_w")
    big = max(([i for its in by_room.values() for i in its if i.placed]), key=lambda i: max(i.L, i.D, i.H or 0), default=None)
    if big is None:
        pass
    elif not (all(lift) or door):
        add("ask", "Biggest part fits the lift, stairs and door (else knock-down)", "Give the lift / door size below (site facts)", "?step=check#site")
    else:
        longest = max(big.L, big.D, big.H or 0)
        diag = math.sqrt(sum((v or 0) ** 2 for v in lift)) if all(lift) else 0
        ok = (diag >= longest if diag else True) and (min(big.L, big.D) <= door if door else True)
        add("ok" if ok else "ask", "Biggest part fits the lift, stairs and door (else knock-down)",
            "" if ok else "%s (%d) may not fit: make it knock-down or confirm" % (big.name, longest))
    return out


def _gap(a, p):
    dx = max(a[0] - p[0], 0, p[0] - a[2]); dy = max(a[1] - p[1], 0, p[1] - a[3])
    return math.hypot(dx, dy)


def _touches(a, w, m):
    """A rectangle within m of a window segment dict(a, b)."""
    (x0, y0), (x1, y1) = w["a"], w["b"]
    for t in (0, 0.25, 0.5, 0.75, 1):
        if _gap(a, (x0 + (x1 - x0) * t, y0 + (y1 - y0) * t)) <= m:
            return True
    return False
