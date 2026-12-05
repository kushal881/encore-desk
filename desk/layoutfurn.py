"""Layout tool (issues #102 / #103), step 4: the furniture screen. "Suggest layout" places the brief room by room by the rules
in desk/furniture.py; the designer answers what the rules can't decide (which standard item, which size), moves and turns
items by hand, and sees red flags (what doesn't fit, an unsafe size, a clash after a move). "Furniture is right" waits until
there are none. Routes are kept here, apart from app.py; app.py includes this router at its end."""
import json, re
from fastapi import APIRouter, Form, HTTPException
from fastapi.responses import RedirectResponse
from sqlalchemy import select, delete
from . import db, furniture as F, layoutrooms as LR, standards
from .app import User

router = APIRouter()


def items(lay):
    if lay is None:
        return []
    with db.Session() as s:
        out = list(s.scalars(select(db.LayoutItem).where(db.LayoutItem.layout_id == lay.id).order_by(db.LayoutItem.room_id, db.LayoutItem.line, db.LayoutItem.n)))
        s.expunge_all()
    return out


def snapshot(rows):
    """What the furniture was suggested from: each room's size and brief. A change after "Suggest layout" shows as stale."""
    return json.dumps([[r.id, LR.size(r), [b.get("text") for b in r.brief or []], [b.get("std", "") for b in r.brief or []],
                        [b.get("pick") for b in r.brief or []]] for r in rows], sort_keys=True)


def view(lay, rows):
    """Everything the furniture step shows. -> dict(lines={room id: [line]}, by_room={room id: [item]}, clash={item id: text},
    flags=[text], asks=[(room, line)], stale, ready)."""
    its = items(lay)
    clear = F.clearances()
    by_room = {r.id: [i for i in its if i.room_id == r.id] for r in rows}
    lines = {r.id: F.lines_of(r) for r in rows}
    clash = {}
    for r in rows:
        if any(i.by_hand for i in by_room[r.id]):
            clash.update(F.conflicts(lay.plan or {}, r, by_room[r.id], clear))
    flags = list((lay.furn_flags or {}).get("flags") or [])
    asks = [(r, x) for r in rows for x in lines[r.id] if x["ask"]]
    stale = bool(its) and (lay.furn_flags or {}).get("snapshot") != snapshot(rows)
    unplaced = [i for i in its if not i.placed and i.kind != "under"]
    blocked = [i for i in its if i.block]
    ready = bool(its) and not (asks or stale or unplaced or blocked or clash or flags)
    return dict(lines=lines, by_room=by_room, clash=clash, flags=flags, asks=asks, stale=stale, ready=ready, unplaced=unplaced, blocked=blocked,
                std_items=standards.items(), n=len(its))


def checks(fv):
    """v5 N29: the Check step. Each rule with its result: ok | ask (confirm by eye) | bad (fix before the client sees it)."""
    out = []

    def add(st, rule, fix="", go=""):
        out.append(dict(st=st, rule=rule, fix=fix, go=go))
    add("bad" if fv["stale"] else "ok", "Layout made from the latest rooms and brief", "The rooms or the brief changed: suggest the layout again" if fv["stale"] else "", "?step=furniture")
    add("bad" if fv["asks"] else "ok", "Every brief line matched to a library product", ("%s: %s" % (fv["asks"][0][0].name, fv["asks"][0][1]["ask"])) if fv["asks"] else "", "?step=furniture")
    add("bad" if fv["unplaced"] else "ok", "Every item placed", "%d not placed" % len(fv["unplaced"]) if fv["unplaced"] else "", "?step=furniture")
    for t in fv["flags"]:
        add("bad", t, "", "?step=furniture")
    add("bad" if fv["blocked"] else "ok", "Sizes safe for strength (spans, boards, wall fixing)", "%d unsafe size%s" % (len(fv["blocked"]), "s" if len(fv["blocked"]) != 1 else "") if fv["blocked"] else "", "?step=furniture")
    cz, ma, sa, sf, ds = (standards_value(k) for k in ("chair_zone", "main_aisle", "secondary_aisle", "storage_front", "door_swing"))
    nc = len(fv["clash"])
    add("bad" if nc else "ok", "Chair space %s behind every user; main passage %s, secondary %s after the chair space" % (cz, ma, sa),
        "%d item%s moved into a clash (red on the plan)" % (nc, "s" if nc != 1 else "") if nc else "", "?step=furniture")
    add("bad" if nc else "ok", "Door swings (+%s), columns and %s in front of storage kept clear" % (ds, sf), "", "?step=furniture")
    add("ask", "Every seat reaches an exit along a passage of 900 or more; no long dead end", "Look at the plan: not checked by the desk yet")
    add("ask", "Biggest part fits the lift, stairs and door; full-height storage under the beam / false ceiling", "Confirm with the site")
    return out


def standards_value(key):
    try:
        return standards.value(key)
    except KeyError:
        return "—"


def photos():
    """{standard key: library photo url} for the furniture step (the first library product with a photo)."""
    out = {}
    with db.Session() as s:
        for p in s.scalars(select(db.LibraryProduct).where(db.LibraryProduct.active.is_(True), db.LibraryProduct.std_key != "", db.LibraryProduct.photo != "none")
                           .order_by(db.LibraryProduct.id)):
            out.setdefault(p.std_key, "/library/p%d/photo" % p.id)
    return out


def svg_items(lay, rows, sel_item=0, clash=None):
    """The furniture as shapes for the plan drawing: footprint, chair / front space (faint), red when flagged."""
    clear = F.clearances()
    out = []
    for i in items(lay):
        if not i.placed or i.kind == "under":
            continue
        sh = F.shapes(i.kind, i.x, i.y, i.L, i.D, i.rot, clear)
        out.append(dict(id=i.id, F=sh["F"], Z=sh["Z"], name=i.name, red=bool(i.block or (clash or {}).get(i.id)), sel=i.id == sel_item, rot=i.rot))
    return out


def _furn(ref, user):
    o, lay = LR._editable(ref, user)
    if LR.reached(lay) < 3:
        raise HTTPException(400, "Finish the brief first (step 3)")
    return o, lay


@router.post("/orders/{ref}/layout/suggest")
def suggest(ref: str, user=User):
    """Places the furniture of every room by the rules, from the brief only. Items moved by hand are placed again."""
    o, lay = _furn(ref, user)
    rows = LR.rooms(lay)
    clear = F.clearances()
    flags, new = [], []
    for r in rows:
        if not r.brief:
            continue
        got, fl = F.plan_room(lay.plan or {}, r, F.lines_of(r), clear)
        flags += fl
        new += [(r, it) for it in got]
    with db.Session() as s:
        s.execute(delete(db.LayoutItem).where(db.LayoutItem.layout_id == lay.id))
        for r, it in new:
            s.add(db.LayoutItem(layout_id=lay.id, room_id=r.id, line=it["k"], n=it["n"], std_key=it["key"], kind=it["kind"], name=it["name"][:120],
                                L=it["L"], D=it["D"], H=it["H"] or 0, custom=it["custom"], reason=it["reason"], x=it["x"], y=it["y"], rot=it["rot"],
                                placed=it["placed"], flags=it["flags"], block=it.get("block") or []))
        x = s.get(db.Layout, lay.id)
        x.furn_flags = dict(flags=flags, snapshot=snapshot(rows))
        placed = sum(1 for _, it in new if it["placed"])
        s.add(db.Message(order_id=o.id, who="desk", text="Layout suggested by %s: %d item%s placed%s." % (
            user.name, placed, "" if placed == 1 else "s", (", %d flag%s" % (len(flags), "" if len(flags) == 1 else "s")) if flags else "")))
        s.commit()
    return LR._go(ref, "furniture")


def _line(s, lay, rid, k):
    r = LR._room(s, lay, rid)
    b = list(r.brief or [])
    if not 0 <= k < len(b):
        raise HTTPException(400, "There is no such line")
    return r, b


@router.post("/orders/{ref}/layout/line/{rid}/{k}/item")
def line_item(ref: str, rid: int, k: int, value: str = Form(""), user=User):
    """The designer's answer to "which standard item is it?"."""
    o, lay = _furn(ref, user)
    keys = dict(standards.items())
    if value not in keys:
        raise HTTPException(400, "Pick one of the standard items")
    with db.Session() as s:
        r, b = _line(s, lay, rid, k)
        b[k] = dict(b[k], std=value, pick=None)
        r.brief = b
        s.add(db.LayoutRoomLog(room_id=r.id, field="item", old=b[k]["text"], new=keys[value], by=user.name))
        s.commit()
    return LR._go(ref, "furniture", 0)


@router.post("/orders/{ref}/layout/line/{rid}/{k}/size")
def line_size(ref: str, rid: int, k: int, value: str = Form(""), user=User):
    """The designer picks one of the item's standard sizes (L x D x H) for a line without a size in the brief."""
    o, lay = _furn(ref, user)
    nums = [int(v) for v in re.findall(r"\d+", value or "")]
    with db.Session() as s:
        r, b = _line(s, lay, rid, k)
        key = b[k].get("std") or F.match(b[k].get("what"))
        opts = F.options(key) if key else []
        if not nums:
            pick = None
        elif tuple(nums[:3]) in [tuple(o) for o in opts]:
            pick = list(nums[:3])
        else:
            raise HTTPException(400, "Pick one of the standard sizes; a custom size goes in the brief line itself")
        b[k] = dict(b[k], pick=pick)
        r.brief = b
        s.add(db.LayoutRoomLog(room_id=r.id, field="size", old=b[k]["text"], new=" x ".join(map(str, pick)) if pick else "first that fits", by=user.name))
        s.commit()
    return LR._go(ref, "furniture", 0)


def _item(s, lay, iid):
    i = s.get(db.LayoutItem, iid)
    if i is None or i.layout_id != lay.id:
        raise HTTPException(404, "There is no such item in this layout")
    return i


@router.post("/orders/{ref}/layout/item/{iid}/move")
def move(ref: str, iid: int, dx: float = Form(0), dy: float = Form(0), user=User):
    """Moves an item by (dx, dy) mm on the drawing (y up). A clash is allowed and shown red; it blocks "Furniture is right"."""
    o, lay = _furn(ref, user)
    if abs(dx) > 1e6 or abs(dy) > 1e6:
        raise HTTPException(400, "Move too far")
    with db.Session() as s:
        i = _item(s, lay, iid)
        if not i.placed:
            raise HTTPException(400, "The item is not on the plan")
        i.x, i.y, i.by_hand = round((i.x + dx) / 10) * 10, round((i.y + dy) / 10) * 10, True                # to the nearest 10 mm
        s.commit()
    return RedirectResponse("/orders/%s/layout?step=furniture&item=%d" % (ref, iid), status_code=303)


@router.post("/orders/{ref}/layout/item/{iid}/rotate")
def rotate(ref: str, iid: int, user=User):
    """Turns an item a quarter turn about its centre."""
    o, lay = _furn(ref, user)
    with db.Session() as s:
        i = _item(s, lay, iid)
        if not i.placed:
            raise HTTPException(400, "The item is not on the plan")
        w, d = (i.L, i.D) if i.rot in (0, 180) else (i.D, i.L)
        cx, cy = i.x + w / 2, i.y + d / 2
        i.rot = (i.rot + 90) % 360
        w, d = (i.L, i.D) if i.rot in (0, 180) else (i.D, i.L)
        i.x, i.y, i.by_hand = cx - w / 2, cy - d / 2, True
        s.commit()
    return RedirectResponse("/orders/%s/layout?step=furniture&item=%d" % (ref, iid), status_code=303)


@router.post("/orders/{ref}/layout/furniture-ok")
def furniture_ok(ref: str, user=User):
    """No red flags, nothing to answer, nothing stale: on to approval."""
    o, lay = _furn(ref, user)
    rows = LR.rooms(lay)
    v = view(lay, rows)
    if not v["n"]:
        raise HTTPException(400, "Suggest the layout first")
    if v["stale"]:
        raise HTTPException(400, "The rooms or the brief changed: suggest the layout again")
    if v["asks"]:
        raise HTTPException(400, "%s: %s" % (v["asks"][0][0].name, v["asks"][0][1]["ask"]))
    if v["flags"] or v["unplaced"] or v["blocked"] or v["clash"]:
        raise HTTPException(400, "Clear the red flags first")
    with db.Session() as s:
        x = s.get(db.Layout, lay.id)
        if LR.reached(x) < 4:
            x.status = "approval"
        s.add(db.Message(order_id=o.id, who="desk", text="Layout checked by %s: %d items." % (user.name, v["n"])))
        s.commit()
    return LR._go(ref, "approval")
