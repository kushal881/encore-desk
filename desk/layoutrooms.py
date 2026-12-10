"""Layout tool (issues #102 / #103), steps 2 and 3: rooms and site sizes, then the brief per room.

- Step 2: one row per room. The client's size (from the plan), the site size (measured on site, editable any time; it
  replaces the client's size), the difference highlighted, "Not site-verified" / "Site-verified on ...". A room with no size
  at all is asked about, never guessed. Every change is kept (who, when, old -> new).
- Step 3: the brief per room from our team, one line per item ("24 linear workstations 1200 x 600"). A line without a
  quantity or an item is asked about, never guessed. The furniture step (next PR) places only what the brief asks for.
Routes are kept here, apart from app.py; app.py includes this router at its end."""
import re
from fastapi import APIRouter, Form, HTTPException
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from . import db
from .app import User, load
from .layout import current, _may

router = APIRouter()
ORDER = ("plan", "rooms", "brief", "furniture", "approval")
LOCKED = ("sent", "approved", "changes")                                  # with the client: a change needs a new revision
DIFF_MM = 10                                                              # site and client sizes further apart than this are a difference
SIZE = r"(\d{3,5})\s*[x×X*]\s*(\d{3,5})(?:\s*[x×X*]\s*(\d{3,5}))?"


def _next(rev):
    return chr(ord((rev or "A")[0]) + 1) if (rev or "A")[0] < "Z" else "Z"


def reached(lay):
    """-> the furthest step the layout has reached (index into ORDER)."""
    if lay is None:
        return 0
    if lay.status in LOCKED:
        return len(ORDER) - 1
    if lay.status in ORDER:
        return max(ORDER.index(lay.status), 1 if lay.plan_ok else 0)
    return 1 if lay.plan_ok else 0


def rooms(lay):
    """The layout's rooms, made from the confirmed plan the first time (a layout confirmed before this version gets them then)."""
    if lay is None:
        return []
    with db.Session() as s:
        q = select(db.LayoutRoom).where(db.LayoutRoom.layout_id == lay.id).order_by(db.LayoutRoom.order, db.LayoutRoom.id)
        have = list(s.scalars(q))
        if not have and lay.plan_ok:
            for i, r in enumerate((lay.plan or {}).get("rooms") or []):
                unclear = bool(r.get("unclear"))                          # a size the sketch could not show: asked on this step
                s.add(db.LayoutRoom(layout_id=lay.id, room=r.get("id") or i + 1, name=(r.get("name") or "Room %d" % (i + 1))[:80],
                                    client_w=None if unclear else (int(r["w"]) if r.get("w") else None),
                                    client_l=None if unclear else (int(r["l"]) if r.get("l") else None), order=i))
            s.commit()
            have = list(s.scalars(q))
        s.expunge_all()
    return have


def size(r):
    """-> (w, l) the room's size to plan with: the site size when measured, else the client's; None where unknown."""
    if r.site_w and r.site_l:
        return r.site_w, r.site_l
    if r.client_w and r.client_l:
        return r.client_w, r.client_l
    return None


def differs(r):
    """The site size differs from the client's (both known)."""
    return bool(r.site_w and r.site_l and r.client_w and r.client_l and
                (abs(r.site_w - r.client_w) > DIFF_MM or abs(r.site_l - r.client_l) > DIFF_MM))


def room_asks(r):
    """What is missing on a room, in plain words ("" = nothing)."""
    if not (r.name or "").strip():
        return "Give the room a name"
    if size(r) is None:
        return "What is the size of %s? Enter the site size." % r.name
    return ""


def parse_line(text):
    """One brief line -> dict(text, qty, what, sizes, ask). A missing quantity or item is asked about, never guessed."""
    t = " ".join((text or "").split())[:200]
    qty, rest = None, t
    m = re.match(r"^(\d{1,4})\s*(?:nos?\.?|pcs\.?|x)?\s+(.+)$", t, re.I)
    if m and not re.match(SIZE, t):                                       # "1200 x 600 table" starts with a size, not a quantity
        qty, rest = int(m.group(1)), m.group(2)
    sm = re.search(SIZE, rest)
    sizes = [int(x) for x in sm.groups() if x] if sm else []
    what = re.sub(r"\(?\bmm\b\)?", " ", re.sub(SIZE, " ", rest), flags=re.I) if sm else rest
    what = " ".join(what.split()).strip(" ,;:-–")
    ask = ""
    if qty is None:
        ask = "How many? Start the line with the number, for example \"2 %s\"" % (what or "manager tables")
    elif qty == 0:
        ask = "The quantity is 0: remove the line or give the number"
    elif not re.search(r"[A-Za-z]", what):
        ask = "Which item? For example \"%d linear workstations 1200 x 600\"" % qty
    return dict(text=t, qty=qty, what=what, sizes=sizes, ask=ask)


def brief_asks(rows):
    return [(r, b) for r in rows for b in r.brief or [] if b.get("ask")]


def _editable(ref, user):
    if not _may(user):
        raise HTTPException(403, "Only designers, coordinators, sales and administrators can change the layout")
    o = load(ref)
    lay = current(o.id)
    if lay is None or not lay.plan_ok:
        raise HTTPException(400, "Confirm the floor plan first (step 1)")
    if lay.status in LOCKED:
        raise HTTPException(400, "The layout has been sent to the client; a change needs a new revision of the layout (Start Rev %s on step 5)" % _next(lay.rev))
    return o, lay


def _room(s, lay, rid):
    r = s.get(db.LayoutRoom, rid)
    if r is None or r.layout_id != lay.id:
        raise HTTPException(404, "There is no such room in this layout")
    return r


def _mm(label, raw):
    raw = (raw or "").strip().replace(",", "")
    if not raw:
        return None
    if not re.fullmatch(r"\d{3,6}", raw) or not 300 <= int(raw) <= 200000:
        raise HTTPException(400, "%s: give the size in mm, for example 4200" % label)
    return int(raw)


def _go(ref, step, rid=0):
    return RedirectResponse("/orders/%s/layout?step=%s%s" % (ref, step, ("&room=%d#r%d" % (rid, rid)) if rid else ""), status_code=303)


@router.post("/orders/{ref}/layout/room/{rid}")
def save_room(ref: str, rid: int, name: str = Form(None), site_w: str = Form(None), site_l: str = Form(None), verified: str = Form(""), user=User):
    """Saves one room's name and site size; site-verified needs a site size. Every change is recorded."""
    o, lay = _editable(ref, user)
    with db.Session() as s:
        r = _room(s, lay, rid)
        new = {}
        if name is not None:
            n = " ".join(name.split())[:80]
            if not n:
                raise HTTPException(400, "The room needs a name")
            new["name"] = n
        if site_w is not None:
            new["site_w"] = _mm("Site width of %s" % r.name, site_w)
        if site_l is not None:
            new["site_l"] = _mm("Site length of %s" % r.name, site_l)
        if (new.get("site_w", r.site_w) is None) != (new.get("site_l", r.site_l) is None):
            raise HTTPException(400, "%s: enter both the site width and the site length" % r.name)
        ver = bool(verified)
        if ver and not (new.get("site_w", r.site_w) and new.get("site_l", r.site_l)):
            raise HTTPException(400, "%s: enter the site size before ticking site-verified" % r.name)
        if ver != r.verified:
            new["verified"] = ver
        for f, v in new.items():
            old = getattr(r, f)
            if old != v:
                s.add(db.LayoutRoomLog(room_id=r.id, field=f, old="" if old is None else str(old), new="" if v is None else str(v), by=user.name))
                setattr(r, f, v)
                if f == "verified":
                    r.verified_by, r.verified_at = (user.name, db.now()) if v else ("", None)
        s.commit()
    return _go(ref, "rooms", rid)


def fill_from_boq(s, o, lay):
    """v6 N6 (#262): a project made from an enquiry gets each room's brief from the BOQ lines of the area with the same name.
    Only adds lines a room's brief does not already have. -> number of rooms filled."""
    if getattr(o, "source", "") != "enquiry":
        return 0
    from .reqlist import brief_lines
    by_area = brief_lines(o.source_ref)
    n = 0
    for r in s.scalars(select(db.LayoutRoom).where(db.LayoutRoom.layout_id == lay.id)):
        want = by_area.get((r.name or "").strip().lower(), [])
        have = {b.get("text") for b in (r.brief or [])}
        new = [parse_line(t) for t in want if t not in have]
        if new:
            r.brief = list(r.brief or []) + new
            n += 1
    return n


@router.post("/orders/{ref}/layout/rooms-ok")
def rooms_ok(ref: str, user=User):
    """Every room has a name and a size: on to the brief. Rooms not site-verified are allowed, and shown as such."""
    o, lay = _editable(ref, user)
    rows = rooms(lay)
    missing = [room_asks(r) for r in rows if room_asks(r)]
    if not rows:
        raise HTTPException(400, "The plan has no rooms")
    if missing:
        raise HTTPException(400, "; ".join(missing[:5]))
    with db.Session() as s:
        x = s.get(db.Layout, lay.id)
        if reached(x) < 2:
            x.status = "brief"
        filled = fill_from_boq(s, o, lay)
        n_ver = sum(1 for r in rows if r.verified)
        s.add(db.Message(order_id=o.id, who="desk", text="Layout rooms confirmed by %s: %d room%s, %d site-verified, %d with a different site size." % (
            user.name, len(rows), "" if len(rows) == 1 else "s", n_ver, sum(1 for r in rows if differs(r))) + (
            " Brief filled from the BOQ for %d room%s." % (filled, "" if filled == 1 else "s") if filled else "")))
        s.commit()
    return _go(ref, "brief")


@router.post("/orders/{ref}/layout/room/{rid}/brief")
def add_brief(ref: str, rid: int, text: str = Form(""), user=User):
    """Adds brief lines to a room: one item per line."""
    o, lay = _editable(ref, user)
    lines = [parse_line(x) for x in (text or "").splitlines() if x.strip()]
    if not lines:
        return _go(ref, "brief", rid)
    with db.Session() as s:
        r = _room(s, lay, rid)
        if len(r.brief or []) + len(lines) > 60:
            raise HTTPException(400, "%s: at most 60 lines in a room's brief" % r.name)
        r.brief = list(r.brief or []) + lines
        for b in lines:
            s.add(db.LayoutRoomLog(room_id=r.id, field="brief", old="", new=b["text"], by=user.name))
        s.commit()
    return _go(ref, "brief", rid)


@router.post("/orders/{ref}/layout/room/{rid}/brief/{k}/del")
def del_brief(ref: str, rid: int, k: int, user=User):
    o, lay = _editable(ref, user)
    with db.Session() as s:
        r = _room(s, lay, rid)
        b = list(r.brief or [])
        if not 0 <= k < len(b):
            raise HTTPException(400, "There is no such line")
        gone = b.pop(k)
        r.brief = b
        s.add(db.LayoutRoomLog(room_id=r.id, field="brief", old=gone["text"], new="", by=user.name))
        s.commit()
    return _go(ref, "brief", rid)


@router.post("/orders/{ref}/layout/brief-ok")
def brief_ok(ref: str, user=User):
    """The brief is done: at least one item, nothing left to ask. Rooms with no brief get no furniture."""
    o, lay = _editable(ref, user)
    if reached(lay) < 2:
        raise HTTPException(400, "Confirm the rooms first (step 2)")
    rows = rooms(lay)
    if not any(r.brief for r in rows):
        raise HTTPException(400, "The brief is empty: add at least one item to a room")
    asks = brief_asks(rows)
    if asks:
        raise HTTPException(400, "%s: %s" % (asks[0][0].name, asks[0][1]["ask"]))
    with db.Session() as s:
        x = s.get(db.Layout, lay.id)
        if reached(x) < 3:
            x.status = "furniture"
        s.add(db.Message(order_id=o.id, who="desk", text="Layout brief done by %s: %s." % (user.name, "; ".join(
            "%s: %s" % (r.name, ", ".join(b["text"] for b in r.brief)) for r in rows if r.brief)[:900])))
        s.commit()
    return _go(ref, "furniture")
