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
    """-> (reached mask, steps from the nearest seed; -1 where not reached)."""
    from collections import deque
    ny, nx = ok.shape
    dist = np.full(ok.shape, -1, dtype=np.int32)
    q = deque()
    for y, x in seeds:
        if 0 <= y < ny and 0 <= x < nx and ok[y, x] and dist[y, x] < 0:
            dist[y, x] = 0; q.append((y, x))
    while q:
        y, x = q.popleft()
        for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            a, b = y + dy, x + dx
            if 0 <= a < ny and 0 <= b < nx and ok[a, b] and dist[a, b] < 0:
                dist[a, b] = dist[y, x] + 1; q.append((a, b))
    return dist >= 0, dist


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
    seen, steps = _flood(walk, seeds)
    seats, unreached, people, travel = 0, [], 0, 0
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
                blk = steps[y0:y1 + 1, x0:x1 + 1]
                travel = max(travel, int(blk[blk >= 0].min()) * CELL + 1000)   # + the walk from the door seed area
                ok = True; break
        if not ok:
            unreached.append(i.id)
    dead = _dead_ends(_thin(seen), [cell(d) for d in doors], int(1500 // CELL)) if seen.any() else 0
    turn = bool((free & (dist >= _v("wheelchair_turn", 1500) / 2)).any())
    area = (box[2] - box[0]) * (box[3] - box[1]) / 1e6
    return dict(seats=seats, unreached=unreached, dead_end=dead, doors=len(doors), turn=turn, people=people, box=box, travel=travel, area=area)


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
    unreached, dead, over, turn_rooms, far_rooms, crowded = [], [], [], [], [], []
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
        far_rooms.append("%s: %.0f m" % (r.name, m["travel"] / 1000))
        nd = sum(1 for i in its if i.kind == "desk" and i.placed and i.std_key in ("ws_linear", "ws_l"))
        if nd >= 4 and m["area"] * 10.764 / nd < _v("sqft_per_seat", 60):
            crowded.append("%s: %.0f sq ft per seat" % (r.name, m["area"] * 10.764 / nd))
    add("bad" if unreached else "ok", "Every seat reaches a door along a passage of %s or more" % _v("exit_path", 900), "; ".join(unreached))
    allx = [i for its in by_room.values() for i in its]
    ft, far_ids = floor_travel(plan, allx, clear, travel_limit(site))
    lim = travel_limit(site) / 1000
    if ft is not None:
        add("bad" if far_ids else "ok", "Furthest seat to an outside door at most %.0f m along the passages%s" % (lim, " (sprinklers)" if site.get("sprinklers") else ""),
            ("%d seat%s farther; furthest %.0f m" % (len(far_ids), "s" if len(far_ids) != 1 else "", ft)) if far_ids else "Furthest %.0f m" % ft)
    else:
        far_rooms = [x for x in far_rooms if float(x.split(": ")[1].split(" ")[0]) > lim]
        add("bad" if far_rooms else "ask", "Furthest seat to an outside door at most %.0f m along the passages" % lim,
            "; ".join(far_rooms) or "No outside door found on the plan: measured to each room's door only")
    add("ask" if crowded else "ok", "Open office at least %s sq ft per seat" % _v("sqft_per_seat", 60), "; ".join(crowded))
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
    rows14(add, lay, rooms, by_room, clear, plan, site)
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


def _front_dir(rot):
    """The direction a user faces (towards the desk): the opposite of the chair side."""
    return {0: (0, -1), 90: (-1, 0), 180: (0, 1), 270: (1, 0)}.get(rot % 360, (0, -1))


def rows14(add, lay, rooms, by_room, clear, plan, site):
    """The 14 rules Kushal took on 06-Dec-2026 (Claude's suggestions)."""
    allits = [i for its in by_room.values() for i in its if i.placed]
    desks = [i for i in allits if i.kind == "desk"]
    stor = [i for i in allits if i.kind == "storage"]
    shp = lambda i: F.shapes(i.kind, i.x, i.y, i.L, i.D, i.rot, clear)
    # 2. panels: 1000 clear in front
    panels = plan.get("panels") or []
    if allits:
        if not panels:
            add("ask", "%s clear in front of electrical panels (DB), extinguishers and hose cabinets" % _v("panel_front", 1000), "None marked on the plan: confirm on site", "?step=plan")
        else:
            near = [i for i in allits if i.kind != "under" and min(_gap(shp(i)["F"], p) for p in panels) < _v("panel_front", 1000)]
            add("bad" if near else "ok", "%s clear in front of electrical panels (DB), extinguishers and hose cabinets" % _v("panel_front", 1000),
                ", ".join(sorted({i.name for i in near})) + " too close" if near else "")
    # 3. storage shutters never open into the main passage
    into = []
    for r in rooms:
        pr = next((p for p in plan.get("rooms") or [] if p["id"] == r.room), None)
        its = by_room.get(r.id) or []
        if pr is None or not its:
            continue
        m = F.main_aisle(plan, F.room_box(pr, r), clear, sum(1 for i in its if i.kind == "desk"))
        if m:
            into += [i for i in its if i.kind == "storage" and i.placed and any(F._hit(s, m) for s in shp(i)["S"])]
    if stor:
        add("bad" if into else "ok", "Storage shutters never open into the main passage", "%d storage%s open into it" % (len(into), "s" if len(into) != 1 else "") if into else "")
    # 4. tall storage fixed to a wall or back to back
    loose = []
    for i in [x for x in stor if (x.H or 0) > 1200]:
        r = next((x for x in rooms if x.id == i.room_id), None)
        pr = next((p for p in plan.get("rooms") or [] if r and p["id"] == r.room), None)
        if pr is None:
            continue
        box, f = F.room_box(pr, r), shp(i)["F"]
        back = {0: (f[0], f[1], f[2], f[1]), 180: (f[0], f[3], f[2], f[3]), 90: (f[0], f[1], f[0], f[3]), 270: (f[2], f[1], f[2], f[3])}[i.rot % 360]
        at_wall = (back[1] == back[3] and min(abs(back[1] - box[1]), abs(back[1] - box[3])) <= 50) or (back[0] == back[2] and min(abs(back[0] - box[0]), abs(back[0] - box[2])) <= 50)
        b2b = any(j is not i and (j.H or 0) > 900 and _gap(shp(j)["F"], ((back[0] + back[2]) / 2, (back[1] + back[3]) / 2)) <= 50 for j in stor)
        if not (at_wall or b2b):
            loose.append(i)
    if any((x.H or 0) > 1200 for x in stor):
        add("bad" if loose else "ok", "Tall storage fixed to a wall or back to back with another storage", "%d free-standing" % len(loose) if loose else "")
    # 5. glare: a window in front of or behind the user (confirm)
    wins, reach = plan.get("windows") or [], _v("glare_reach", 4000)
    glare = 0
    for i in desks:
        f = shp(i)["F"]; c = ((f[0] + f[2]) / 2, (f[1] + f[3]) / 2); dx, dy = _front_dir(i.rot)
        for w in wins:
            (x0, y0), (x1, y1) = w["a"], w["b"]
            horiz = abs(y1 - y0) < abs(x1 - x0)
            if dy and horiz and min(x0, x1) - 300 <= c[0] <= max(x0, x1) + 300 and abs(y0 - c[1]) <= reach:
                glare += 1; break
            if dx and not horiz and min(y0, y1) - 300 <= c[1] <= max(y0, y1) + 300 and abs(x0 - c[0]) <= reach:
                glare += 1; break
    if desks and wins:
        add("ask" if glare else "ok", "Windows at the users' side, not in front of them or behind them", "%d workstation%s face a window or have one behind" % (glare, "s" if glare != 1 else "") if glare else "")
    # 6. cabins: the manager faces the door
    wrong = []
    for r in rooms:
        pr = next((p for p in plan.get("rooms") or [] if p["id"] == r.room), None)
        boss = [i for i in by_room.get(r.id) or [] if i.placed and i.std_key in ("manager_table", "director_table")]
        if pr is None or not boss:
            continue
        doors = _doors(plan, F.room_box(pr, r))
        for i in boss:
            f = shp(i)["F"]; c = ((f[0] + f[2]) / 2, (f[1] + f[3]) / 2); dx, dy = _front_dir(i.rot)
            if doors and not any((d[0] - c[0]) * dx + (d[1] - c[1]) * dy > 0 for d in doors):
                wrong.append(r.name)
    if any(i.std_key in ("manager_table", "director_table") for i in allits):
        add("ask" if wrong else "ok", "Cabins: the manager faces the door, wall or window behind", "Back to the door in " + ", ".join(wrong) if wrong else "")
    # 8. head room: overhead storage only above desks or storage
    over = [i for i in allits if i.std_key == "overhead"]
    hang = [i for i in over if not any(F._hit(shp(i)["F"], shp(j)["F"]) for j in desks + stor if j is not i)]
    if over:
        add("bad" if hang else "ok", "Nothing hangs over a passage below %s (overhead storage only above desks / storage)" % _v("head_room", 2000), "%d overhead unit%s over the floor" % (len(hang), "s" if len(hang) != 1 else "") if hang else "")
    # 9. pedestal space
    ws = [i for i in desks if i.std_key in ("ws_linear", "ws_l")]
    shallow = [i for i in ws if i.D < _v("pedestal_depth", 450) + 150]
    if ws:
        add("ask" if shallow else "ok", "Room under every workstation for a pedestal (%s deep plus pull-out)" % _v("pedestal_depth", 450), "%d workstation%s too shallow" % (len(shallow), "s" if len(shallow) != 1 else "") if shallow else "")
    # 10. legs not on floor boxes
    pts = list(plan.get("power") or [])
    for t in plan.get("trenches") or []:                               # a trench counts as floor boxes every 100 mm along it
        n = max(1, int(math.dist(t["a"], t["b"]) // 100))
        pts += [(t["a"][0] + (t["b"][0] - t["a"][0]) * k / n, t["a"][1] + (t["b"][1] - t["a"][1]) * k / n) for k in range(n + 1)]
    on = []
    for i in ws:
        f = shp(i)["F"]
        ends = [(f[0], f[1], f[0] + 100, f[3]), (f[2] - 100, f[1], f[2], f[3])] if i.rot % 180 == 0 else [(f[0], f[1], f[2], f[1] + 100), (f[0], f[3] - 100, f[2], f[3])]
        if any(e[0] - 75 <= p[0] <= e[2] + 75 and e[1] - 75 <= p[1] <= e[3] + 75 for e in ends for p in pts):
            on.append(i)
    if ws and pts:
        add("bad" if on else "ok", "Workstation legs not on floor boxes or trenches", "%d workstation%s with a leg on a floor box / trench" % (len(on), "s" if len(on) != 1 else "") if on else "")
    # 11. meeting rooms: seats the table holds
    meet = [i for i in allits if i.kind in ("conference", "round") and i.std_key in ("conference", "meeting_round")]
    for i in meet:
        seats = 4 if i.kind == "round" else max(2, 2 * int(max(i.L, i.D) // _v("meeting_seat", 700)))
        add("ok", "Meeting: %s holds %d seats at %s per seat" % (i.name, seats, _v("meeting_seat", 700)))
    # 12. workstation sizes per project
    sizes = sorted({(i.L, i.D) for i in ws})
    if ws:
        add("ask" if len(sizes) > _v("ws_sizes_max", 2) else "ok", "At most %s workstation sizes in the project" % _v("ws_sizes_max", 2),
            "%d sizes: %s (Kushal's OK)" % (len(sizes), ", ".join("%dx%d" % s for s in sizes)) if len(sizes) > _v("ws_sizes_max", 2) else "")
    # 13. one series per area
    mixed = []
    for r in rooms:
        names = {i.name for i in by_room.get(r.id) or [] if i.placed and i.kind == "desk"}
        if len(names) > 1 and len({i.std_key for i in by_room.get(r.id) or [] if i.kind == "desk"}) == 1:
            mixed.append(r.name)
    if ws:
        add("ask" if mixed else "ok", "One series per area", "Mixed in " + ", ".join(mixed) if mixed else "")
    # 14. growth: only when the client asks (drawn dotted on the plan)
    if (site.get("growth") or 0) and ws:
        fut, need = future_seats(lay, rooms, allits, clear)
        add("ok" if len(fut) >= need else "ask", "Room for %s%% more seats (asked by the client)" % site["growth"],
            "Space for %d more, %d asked (dotted on the plan)" % (len(fut), need) if len(fut) < need else "Space for %d more seats, dotted on the plan" % len(fut))



def _seg_cells(a, b, box, ny, nx, mark):
    n = max(1, int(math.dist(a, b) // 50))
    for t in range(n + 1):
        x = a[0] + (b[0] - a[0]) * t / n; y = a[1] + (b[1] - a[1]) * t / n
        cy, cx = int((y - box[1]) // CELL), int((x - box[0]) // CELL)
        if 0 <= cy < ny and 0 <= cx < nx:
            mark[cy, cx] = True


def exits(plan):
    """Doors to outside: doors within 600 of the plan's outer edge (the building outline)."""
    x0, y0, x1, y1 = plan.get("bbox") or [0, 0, 0, 0]
    return [d["at"] for d in plan.get("doors") or [] if min(d["at"][0] - x0, x1 - d["at"][0], d["at"][1] - y0, y1 - d["at"][1]) <= 600]


def floor_travel(plan, items, clear, limit=30000):
    """Kushal 06-Dec-2026: the furthest seat's walk to an outside door, across the whole floor (walls block, doorways open).
    -> (metres or None when the plan shows no outside door, [item ids farther than allowed])."""
    ex = exits(plan)
    if not ex or not plan.get("bbox"):
        return None, []
    box = plan["bbox"]
    blocks = []
    for c in plan.get("columns") or []:
        blocks.append((min(p[0] for p in c), min(p[1] for p in c), max(p[0] for p in c), max(p[1] for p in c)))
    placed = [i for i in items if i.placed and i.kind != "under"]
    for i in placed:
        blocks.append(F.shapes(i.kind, i.x, i.y, i.L, i.D, i.rot, clear)["F"])
    free, dist = _grid(box, blocks)
    ny, nx = free.shape
    wall = np.zeros_like(free)
    for w in plan.get("walls") or []:
        _seg_cells(w["a"], w["b"], box, ny, nx, wall)
    for d in plan.get("doors") or []:                                 # doorways stay open
        cy, cx = int((d["at"][1] - box[1]) // CELL), int((d["at"][0] - box[0]) // CELL)
        r = int(600 // CELL)
        wall[max(0, cy - r):cy + r + 1, max(0, cx - r):cx + r + 1] = False
    walk = free & ~wall & (dist >= 300)
    seeds = []
    for d in ex:
        cy, cx = int((d[1] - box[1]) // CELL), int((d[0] - box[0]) // CELL)
        r = int(900 // CELL)
        seeds += [(y, x) for y in range(cy - r, cy + r + 1) for x in range(cx - r, cx + r + 1)]
    seen, steps = _flood(walk, seeds)
    worst, far = 0, []
    for i in placed:
        if i.kind not in ("desk", "round", "conference", "seat"):
            continue
        for zz in (F.shapes(i.kind, i.x, i.y, i.L, i.D, i.rot, clear)["Z"] or []):
            y0, x0 = int((zz[1] - 600 - box[1]) // CELL), int((zz[0] - 600 - box[0]) // CELL)
            y1, x1 = int((zz[3] + 600 - box[1]) // CELL), int((zz[2] + 600 - box[0]) // CELL)
            blk = steps[max(0, y0):min(ny, y1 + 1), max(0, x0):min(nx, x1 + 1)]
            if (blk >= 0).any():
                t = int(blk[blk >= 0].min()) * CELL + 900
                worst = max(worst, t)
                if t > limit:
                    far.append(i.id)
                break
    return worst / 1000.0, far


def travel_limit(site):
    """30 m to an outside door; 45 m when the building has sprinklers (National Building Code 2016, offices)."""
    return _v("travel_max_sprinklered", 45000) if (site or {}).get("sprinklers") else _v("travel_max", 30000)


def future_seats(lay, rooms, items, clear):
    """Room for more seats when the client asks (site fact "growth" %): -> [footprints] to draw dotted, and how many were asked."""
    pct = (lay.site or {}).get("growth") or 0
    ws = [i for i in items if i.placed and i.kind == "desk" and i.std_key in ("ws_linear", "ws_l")]
    if not pct or not ws:
        return [], 0
    need = max(1, int(math.ceil(len(ws) * pct / 100.0)))
    plan, out = lay.plan or {}, []
    for r in rooms:
        pr = next((p for p in plan.get("rooms") or [] if p["id"] == r.room), None)
        its = [i for i in items if i.room_id == r.id and i.placed]
        w1 = [i for i in its if i.std_key in ("ws_linear", "ws_l")]
        if pr is None or not w1 or len(out) >= need:
            continue
        taken = []
        for i in its:
            F.take(taken, F.shapes(i.kind, i.x, i.y, i.L, i.D, i.rot, clear))
        box = F.room_box(pr, r)
        hard = F.obstacles(plan, box, clear)                              # columns and door swings, as for the real seats
        out += [p[3]["F"] for p in F.grid_desks(box, taken, hard, clear, w1[0].L, w1[0].D, need - len(out))]
    return out, need
