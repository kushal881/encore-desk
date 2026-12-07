"""v5 (Kushal 06-Dec-2026): layout and quotation kept in step at any stage, because clients keep changing.

- "Add quotation products to the brief": every quotation product (that gets a drawing) not yet on the layout goes into a
  room's brief as "<qty> <name>" (the room named in its Area, else the room picked).
- "Add layout products to the drawings": every library item on the layout that no quotation product covers becomes a desk
  product (next number, marked "not in the quotation": the salesperson is told to add it).
- "Make product drawings": draws every product not drawn yet, at any stage (the layout never has to be approved first).
The layout only warns on the Send page; it never stops drawings going to the client."""
from collections import OrderedDict
from fastapi import APIRouter, Form, HTTPException
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from . import db, furniture as F, standards
from .app import User, load, _next_no, _new_line
from . import layout as LY, layoutrooms as LR, layoutfurn as LF

router = APIRouter()


def compare(o, lay):
    """-> dict(q_missing=[(line, key)], l_missing=[dict(key, name, L, D, H, qty, rooms)]) for the order and its layout."""
    if lay is None:
        return dict(q_missing=[], l_missing=[])
    rows = LR.rooms(lay)
    on_layout = {i.std_key for i in LF.items(lay) if i.std_key} | {(b.get("std") or F.match(b.get("what"))) for r in rows for b in r.brief or []}
    q_keys = {}
    for l in o.lines:
        q_keys[l.id] = F.match(l.name) or F.match((l.description or "").split("\n")[0])
    q_missing = [(l, q_keys[l.id]) for l in sorted(o.lines, key=lambda x: x.no) if q_keys[l.id] and q_keys[l.id] not in on_layout]
    covered = set(q_keys.values())
    names = {r.id: r.name for r in rows}
    groups = OrderedDict()
    for i in LF.items(lay):
        if not i.std_key or i.std_key in covered or i.kind in ("seat", "chair"):   # seating is bought / shown by photo, never drawn
            continue
        g = groups.setdefault((i.std_key, i.L, i.D, i.H), dict(key=i.std_key, name=i.name, L=i.L, D=i.D, H=i.H, qty=0, rooms=[]))
        g["qty"] += 1
        if names.get(i.room_id) and names[i.room_id] not in g["rooms"]:
            g["rooms"].append(names[i.room_id])
    return dict(q_missing=q_missing, l_missing=list(groups.values()))


LY.T.env.globals["layout_compare"] = compare


def _editable(ref, user):
    if not LY._may(user):
        raise HTTPException(403)
    o = load(ref)
    lay = LY.current(o.id)
    if lay is None:
        raise HTTPException(400, "Upload the floor plan first")
    return o, lay


@router.post("/orders/{ref}/layout/from-quote")
def brief_from_quote(ref: str, room: int = Form(0), user=User):
    """Quotation products not on the layout go into the briefs: the room their Area names, else the room picked."""
    o, lay = _editable(ref, user)
    c = compare(o, lay)
    if not c["q_missing"]:
        return LR._go(ref, "brief")
    rows = LR.rooms(lay)
    if not rows:
        raise HTTPException(400, "Mark the rooms first")
    pick = next((r for r in rows if r.id == room), rows[0])
    with db.Session() as s:
        areas = {}
        for a in s.scalars(select(db.LineArea).where(db.LineArea.line_id.in_([l.id for l, _ in c["q_missing"]]))):
            areas.setdefault(a.line_id, []).append(a)
        added = []
        for l, key in c["q_missing"]:
            places = [(next((r for r in rows if r.name.strip().lower() == a.area.strip().lower()), None), a.qty) for a in areas.get(l.id, [])]
            places = [(r, q) for r, q in places if r] or [(pick, l.qty)]
            for r, q in places:
                x = s.get(db.LayoutRoom, r.id)
                b = LR.parse_line("%d %s" % (max(1, round(q)), l.name.split("(")[0].strip()))
                b["std"] = key
                x.brief = list(x.brief or []) + [b]
                s.add(db.LayoutRoomLog(room_id=x.id, field="brief", old="", new=b["text"] + " (from the quotation, Product %d)" % l.no, by=user.name))
                added.append("Product %d" % l.no)
        s.add(db.Message(order_id=o.id, who="desk", text="Added to the layout brief from the quotation by %s: %s." % (user.name, ", ".join(added))))
        s.commit()
    return LR._go(ref, "brief")


@router.post("/orders/{ref}/layout/to-products")
def layout_to_products(ref: str, user=User):
    """Layout items no quotation product covers become desk products (not in the quotation: the salesperson adds them)."""
    o, lay = _editable(ref, user)
    c = compare(o, lay)
    if not c["l_missing"]:
        return RedirectResponse("/orders/%s/products" % ref, status_code=303)
    with db.Session() as s:
        made = []
        for g in c["l_missing"]:
            no = _next_no(s, o.id)
            size = " x ".join(str(v) for v in (g["L"], g["D"], g["H"]) if v)
            name = "%s %s" % (g["name"], size) if size else g["name"]
            _new_line(s, o.id, no, name, "From the layout: %s" % ", ".join(g["rooms"]), g["qty"])
            s.add(db.AddedLine(order_id=o.id, no=no, name=name, by=user.name))
            made.append("Product %d (%s, qty %d)" % (no, name, g["qty"]))
            s.flush()
        s.add(db.Message(order_id=o.id, who="desk", text="Added from the layout by %s: %s. Not in the quotation: the salesperson must add them." % (user.name, "; ".join(made))))
        s.commit()
    return RedirectResponse("/orders/%s/products" % ref, status_code=303)
