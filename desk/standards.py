"""Standards (issues #102 / #103 section 8): Encore's standard furniture sizes, planning clearances and strength limits for
custom sizes, as an editable table. The layout tool and the AI read them only from here; no size is written in code.
Seeded with the DRAFT values of #102 (Claude's recommendation from common office-furniture practice, with Kushal's
corrections of 30-Nov-2026: chair zone 700, aisles measured after the chair zones). Each row stays "draft" until an
administrator ticks it confirmed. Every change is recorded (who, when, old -> new).
Routes are kept here, apart from app.py; app.py includes this router at its end."""
import re
from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from . import auth, db, plan as planmod
from .app import T, User, ctx

router = APIRouter()
KINDS = (("size", "Standard sizes (mm, L x D x H)"), ("clearance", "Clearances for planning (mm)"), ("limit", "Strength limits for custom sizes"),
         ("layer", "Plan layers: what a client's drawing layer holds (#106)"), ("rule", "Layout rules"))

# kind, key, item, L, D, H, value, preferred, note
# v5 N30 (Kushal 5-Dec-2026): layout rules. Confirmed = Kushal's rules of 03-Dec-2026 (ENCORE_LAYOUT_RULES.txt); the rest are
# proposals that stay "draft" until Kushal ticks them. Item = the rule, note = the area.
RULES = [
    ("seat_std", "Every seat is the client's standard size; never resized to fill a run", "Seats"),
    ("seat_left", "Leftover of a run: 900 or more one extra seat · 500-899 left free (red) · under 500 added to the corner seat", "Seats"),
    ("seat_min", "No seat under 900; none over a column, in a passage or a door swing", "Seats"),
    ("seat_run", "Most seats in one run before a cross passage: 8 per side (about 8 m)", "Seats"),
    ("corner", "No L-shape unless asked; a run never ends behind another user's chair", "Corners"),
    ("behind", "Behind a user: 1000 to a wall / storage / column (900-999 tight)", "Movement"),
    ("b2b", "Back to back: 1500 (1350-1499 tight)", "Movement"),
    ("passage", "Main passage 1200 from the entry to exits, cabins and meeting rooms; secondary 900", "Movement"),
    ("exit_path", "Every seat reaches an exit along a passage of 900 or more", "Movement"),
    ("dead_end", "Dead-end passage no longer than 6 m", "Movement"),
    ("two_exits", "Two ways out of a room for more than 50 people; nothing in front of an exit or fire hose", "Movement"),
    ("wheelchair", "One wheelchair route 900 wide with a 1500 turning space at the cafeteria and toilets", "Movement"),
    ("storage_front", "Door swings clear; 600 in front of storage shutters, 450 for drawers (the desk uses 900 now: decide)", "Doors and services"),
    ("tall_window", "Tall storage not in front of a window, AC unit, DB or shaft; 600 access", "Doors and services"),
    ("power", "Clusters near floor power / data points; cable riser at a column or the middle leg", "Doors and services"),
    ("ceiling", "Full height storage under the beam / false ceiling (2400 needs 2500 clear)", "Doors and services"),
    ("cabin", "Manager / director: 1000 behind the chair; visitor chairs with 900 behind them; the door does not hit a chair", "Cabins"),
    ("cabin_small", "Cabin under 9 m²: manager table 1500 without side unit", "Cabins"),
    ("meeting", "700 per seat (600 least); 1050 table to wall (900 least); screen at the short end", "Meeting"),
    ("meeting_size", "Table size from seats: 4 = 1200 round, 6 = 1800, 8 = 2400, 10 = 3000, 12 = 3600-4200", "Meeting"),
    ("cafe", "1400 between table edges with chairs; 1200 serving passage at the counter", "Cafeteria"),
    ("reception", "1200 clear in front of the counter; waiting seats out of the entry path", "Reception"),
    ("delivery", "Biggest part fits the lift, stairs and door; otherwise knock-down", "Site and delivery"),
    ("recommend", "Only library products; standard size first; every pick shows why", "Recommend"),
    # Kushal 06-Dec-2026 (2): Claude's 14 suggestions, taken as proposed
    ("travel", "Furthest seat to an exit at most 30 m along the passages, 45 m with sprinklers (National Building Code 2016, offices)", "Movement"),
    ("panels", "1000 clear in front of electrical panels (DB), fire extinguishers and hose cabinets", "Movement"),
    ("shutters_passage", "Storage shutters never open into the main passage", "Movement"),
    ("tall_fixed", "Tall storage is fixed to a wall or back to back with another storage (no toppling)", "Storage"),
    ("glare", "Users sit with windows at their side, not facing a window or with their back to one (confirm)", "Comfort"),
    ("cabin_door", "Cabins: the manager faces the door with a wall or window behind; the door never hits the table", "Cabins"),
    ("density", "Open office at least 60 sq ft (about 5.5 m²) per seat; less is warned as crowded", "Comfort"),
    ("head_room", "Nothing hangs over a passage below 2000: overhead storage only above desks or storage", "Movement"),
    ("pedestal", "Every workstation leaves room under it for a pedestal (450 deep plus drawer pull-out)", "Fit"),
    ("legs_boxes", "Workstation legs never stand on floor boxes or floor trenches (plan layers power / trench)", "Fit"),
    ("meeting_fit", "Meeting rooms: the seats asked fit the table; else the desk suggests the table size", "Meeting"),
    ("ws_sizes", "At most 2 workstation sizes per project; a third needs Kushal's OK (confirm)", "Factory"),
    ("one_series", "One series per area (e.g. ZEE in the open office, Axis in cabins) unless the brief says otherwise (confirm)", "Factory"),
    ("growth", "Only when the client asks: room for 5-10% more seats, drawn dotted on the plan", "Growth"),
]
CONFIRMED_RULES = {"seat_std", "seat_left", "seat_min", "corner", "behind", "b2b", "passage"}

SEED = [
    ("size", "ws_linear", "Linear workstation", "1050 / 1200 / 1350 / 1500", "600 / 750", "750", None, None, ""),
    ("size", "ws_l", "L-shape workstation", "1500", "1500", "750", None, None, "main D 600, return D 450 / 600"),
    ("size", "ws_screen", "Workstation screen", "", "", "300 / 450", None, None, "height above the top"),
    ("size", "manager_table", "Manager table", "1500 / 1650 / 1800", "750 / 900", "750", None, None, ""),
    ("size", "side_unit", "Side unit (manager table)", "900 / 1050", "450", "650", None, None, ""),
    ("size", "director_table", "Director table", "1800 / 2100 / 2400", "900 / 1000", "750", None, None, ""),
    ("size", "meeting_round", "Meeting table, round", "900 / 1050 / 1200", "", "750", None, None, "diameter: 900 (3) · 1050 (4) · 1200 (5)"),
    ("size", "conference", "Conference table", "1800 / 2400 / 3000 / 3600 / 4800", "900 / 1200 / 1500", "750", None, None,
     "1800 x 900 (6) · 2400 x 1200 (8) · 3000 x 1200 (10) · 3600 x 1200 (12) · 4800 x 1500 (16)"),
    ("size", "pedestal", "Pedestal (under desk)", "400", "450 / 500", "650", None, None, "mobile 400 x 450 x 600"),
    ("size", "low_storage", "Low storage / credenza", "800 / 900 / 1200 / 1500", "400 / 450", "750 / 900", None, None, ""),
    ("size", "mid_storage", "Mid storage", "800 / 900 / 1200", "400", "1200", None, None, ""),
    ("size", "tall_storage", "Tall storage / almirah", "900", "450", "1800 / 2100", None, None, ""),
    ("size", "overhead", "Overhead storage", "", "350", "400 / 500", None, None, "L as the desk"),
    ("size", "locker", "Locker (per door)", "300", "450", "1800", None, None, "3 / 4 / 5 tiers in 1800 H"),
    ("size", "bookshelf", "Bookshelf", "900", "300 / 350", "1800 / 2100", None, None, ""),
    ("size", "planter", "Planter storage (ESP 02)", "", "400", "900 / 1050 / 1200", None, None, "includes 150 planter"),
    ("size", "reception", "Reception table", "1800 / 2400", "750", "750", None, None, "front ledge 1050 high"),
    ("size", "cafe_table", "Café table", "600 / 750", "600 / 750", "750 / 1050", None, None, "square or round; 1050 = bar height"),
    ("size", "pantry_counter", "Pantry counter", "", "600", "850 / 900", None, None, ""),
    ("size", "kitchen_base", "Kitchen base unit", "", "560", "840", None, None, "carcass 560 deep (578 with shutter), 740 high + 100 legs; counter about 900"),
    ("size", "kitchen_wall", "Kitchen wall unit", "", "350", "600", None, None, "tall unit 2100"),
    ("size", "wardrobe", "Wardrobe", "", "600", "2100 / 2400", None, None, "shutter 450 to 600 wide"),
    ("size", "sofa_1", "Sofa, 1-seater", "800 / 900", "800", "750 / 850", None, None, "seat height 420-450, seat depth 550"),
    ("size", "sofa_2", "Sofa, 2-seater", "1400 / 1600", "800", "750 / 850", None, None, ""),
    ("size", "sofa_3", "Sofa, 3-seater", "1800 / 2100", "800", "750 / 850", None, None, ""),
    ("size", "sofa_l", "L-shape sofa", "2400", "1600", "750 / 850", None, None, ""),
    ("size", "centre_table", "Centre table", "900 / 1050 / 1200", "450 / 600", "400 / 450", None, None, "round 600-900"),
    ("size", "side_table", "Side table", "450 / 500", "450 / 500", "500 / 550", None, None, ""),
    ("size", "lounge_chair", "Lounge chair", "700 / 800", "750", "", None, None, ""),
    ("size", "visitor_chair", "Visitor chair (footprint)", "550", "550", "", None, None, "in front of a desk"),
    ("size", "bench", "Bench / waiting seat", "1200 / 1800", "450", "450", None, None, "2-seat / 3-seat"),
    ("size", "high_table", "Coffee / pantry high table", "1200", "600", "1050", None, None, "stools 650-750 high"),
    ("size", "training_table", "Training table", "1200 / 1500", "600", "750", None, None, "2 people; flip-top optional"),
    ("size", "podium", "Podium / lectern", "600", "450", "1100", None, None, ""),
    ("size", "media_unit", "TV / media unit", "", "400 / 450", "450 / 600", None, None, "L as the wall"),
    ("clearance", "chair_zone", "Office chair space from the desk edge", "", "", "", 700, None, "Kushal 30-Nov-2026; never inside an aisle"),
    ("clearance", "main_aisle", "Main aisle (measured after the chair zones)", "", "", "", 1200, 1500, ""),
    ("clearance", "secondary_aisle", "Secondary aisle (measured after the chair zones)", "", "", "", 900, None, ""),
    ("clearance", "conference_wall", "Conference: table edge to wall", "", "", "", 900, 1050, ""),
    ("clearance", "storage_front", "In front of storage with shutters / drawers", "", "", "", 900, None, ""),
    ("clearance", "door_swing", "Door swing kept clear, plus", "", "", "", 150, None, ""),
    ("clearance", "column_passage", "Passage round a column", "", "", "", 600, None, ""),
    ("clearance", "window_access", "In front of windows and AC units", "", "", "", 600, None, ""),
    ("clearance", "sofa_centre_table", "Sofa to centre table", "", "", "", 400, 450, ""),
    ("clearance", "seating_path", "Walking path round a seating group", "", "", "", 900, None, ""),
    # Kushal 06-Dec-2026 (layout rules, answered one by one)
    ("clearance", "back_to_back", "Back to back: desk edge to desk edge", "", "", "", 1500, None, "1350-1499 tight"),
    ("clearance", "exit_path", "Every seat to an exit: passage at least", "", "", "", 900, None, ""),
    ("clearance", "dead_end", "Dead-end passage at most", "", "", "", 6000, None, ""),
    ("clearance", "two_exits_over", "Two ways out when a room holds more than (people)", "", "", "", 50, None, ""),
    ("clearance", "cafe_gap", "Cafeteria: between table edges (chairs both sides)", "", "", "", 1200, None, ""),
    ("clearance", "counter_front", "Clear in front of a serving / reception counter", "", "", "", 1200, None, ""),
    ("clearance", "ceiling_spare", "Full-height storage: spare under the beam / false ceiling", "", "", "", 100, None, ""),
    ("clearance", "meeting_seat", "Meeting table length per seat", "", "", "", 700, None, "600 least"),
    ("clearance", "power_reach", "Workstation cluster to a floor power / data point, at most", "", "", "", 1500, None, ""),
    ("clearance", "wheelchair_turn", "Wheelchair turning space (only when the client asks)", "", "", "", 1500, None, "route 900 wide"),
    # Kushal 06-Dec-2026 (2): the 14 rules Claude suggested, taken as proposed
    ("clearance", "travel_max", "Furthest seat to an outside door along the passages, at most", "", "", "", 30000, None, "National Building Code: offices 30 m (45 m with sprinklers)"),
    ("clearance", "travel_max_sprinklered", "Furthest seat to an outside door when the building has sprinklers, at most", "", "", "", 45000, None, "National Building Code: offices 45 m"),
    ("clearance", "panel_front", "Clear in front of electrical panels (DB), fire extinguishers and hose cabinets", "", "", "", 1000, None, ""),
    ("clearance", "head_room", "Head room above a passage, at least", "", "", "", 2000, None, ""),
    ("clearance", "sqft_per_seat", "Open office floor per seat, at least (sq ft)", "", "", "", 60, None, "about 5.5 m²"),
    ("clearance", "pedestal_depth", "Space under a workstation for a pedestal (depth)", "", "", "", 450, None, "plus its drawer pull-out"),
    ("clearance", "ws_sizes_max", "Workstation sizes in one project, at most (more needs Kushal's OK)", "", "", "", 2, None, ""),
    ("clearance", "glare_reach", "A window this near in front of / behind a user counts as glare", "", "", "", 4000, None, "confirm"),
    ("limit", "shelf_span_18", "18 mm shelf span (else a support)", "", "", "", 900, 800, "preferred 800"),
    ("limit", "top_span_25", "25 mm table top between legs without a mid support", "", "", "", 1800, None, ""),
    ("limit", "top_overhang", "Top overhang past a leg / frame", "", "", "", 300, None, ""),
    ("limit", "shutter_width", "Shutter width", "", "", "", 600, None, "hinges: up to 900 high 2, 1500 3, above 4"),
    ("limit", "drawer_width", "Drawer width", "", "", "", 900, None, ""),
    ("limit", "drawer_depth", "Drawer depth", "", "", "", 600, None, ""),
    ("limit", "tall_unit_wall_fix", "Unit height needing wall fixing", "", "", "", 1800, None, "above this: wall fixing required"),
    ("limit", "board_length", "Board length (joint in the middle beyond)", "", "", "", 2400, None, "board 2400 x 1800; laminate 2400 x 1200"),
    ("limit", "board_width", "Board width", "", "", "", 1800, None, ""),
    ("limit", "beam_span_ms", "MS frame beam between legs without a middle leg pair", "", "", "", 2400, None,
     "metal-frame tables above L2100 x D1200 (issue #122); as golden drawing 18"),
]
# the plan-layer table (#106): item = words a layer name contains (comma-separated; "=name" for the whole name), note = what it holds.
# The first row that matches wins, so partitions ("prefab wall") come before walls.
SEED += [("layer", "layer_%d" % (i + 1), words, "", "", "", None, None, role) for i, (words, role) in enumerate(planmod.LAYER_SEED)]
FIELDS = ("item", "l", "d", "h", "value", "preferred", "note")


# Kushal's decisions of 06-Dec-2026: applied once to rows nobody has edited by hand since they were seeded.
DECIDED = {
    "chair_zone": dict(item="Behind a user: desk edge to a wall / storage / column / other furniture", value=1000, preferred=None, note="900-999 tight"),
    "storage_front": dict(item="In front of storage with shutters / drawers", value=600, preferred=None, note="900 when it opens into a passage"),
    "conference_wall": dict(item="Conference / meeting: table edge to wall", value=1050, preferred=None, note="900-1049 tight"),
    "secondary_aisle": dict(item="Secondary passage", value=900, preferred=None, note=""),
    "main_aisle": dict(item="Main passage: entry to exits, cabins and meeting rooms", value=1200, preferred=1500, note=""),
}
DECIDED_BY = "Kushal 06-Dec-2026"
NEW_DECIDED = {"back_to_back", "exit_path", "dead_end", "two_exits_over", "cafe_gap", "counter_front", "ceiling_spare", "meeting_seat", "power_reach", "wheelchair_turn",
               "travel_max", "travel_max_sprinklered", "panel_front", "head_room", "sqft_per_seat", "pedestal_depth", "ws_sizes_max", "glare_reach"}
RULES_DECIDED = {           # key -> (new text or None, confirmed); "" text = rule dropped
    "seat_run": ("", False),
    "cabin_small": ("Cabins: always ask which manager table (no size picked from the room)", True),
    "storage_front": ("Door swings clear; 600 in front of storage shutters, 900 when the storage opens into a passage; 450 for drawers", True),
    "tall_window": ("Mid / full-height storage not in front of a window, AC unit, DB or shaft (600 access); low storage may sit under a window", True),
    "wheelchair": ("Only when the client asks: one wheelchair route 900 wide with a 1500 turning space at the cafeteria and toilets", True),
    "cafe": ("1200 between table edges with chairs; 1200 serving passage at the counter", True),
    "delivery": ("Biggest part fits the lift, stairs and door, else knock-down (a warning, never a stop)", True),
    "recommend": ("Library products, standard size first, every pick shows why; custom items allowed, marked custom", True),
}


def seed(s):
    """Adds the rows that are missing (by key). Rows already there are never changed, except once for Kushal's decisions of
    06-Dec-2026 on rows nobody edited by hand (still "draft" / "proposed")."""
    rows = {x.key: x for x in s.scalars(select(db.Standard))}
    have = set(rows)
    for key, f in DECIDED.items():
        x = rows.get(key)
        if x is not None and x.changed_by.startswith("draft"):
            s.add(db.StandardLog(standard_id=x.id, item=x.item, field="value", old=str(x.value), new=str(f["value"]), by=DECIDED_BY))
            for k, v in f.items():
                setattr(x, k, v)
            x.confirmed, x.changed_by = True, DECIDED_BY
    for key, (text, ok) in RULES_DECIDED.items():
        x = rows.get("rule_" + key)
        if x is None or not (x.changed_by.startswith("proposed") or x.changed_by.startswith("Kushal 03")):
            continue
        if text == "":
            s.delete(x)                                                   # dropped by Kushal
        else:
            x.item, x.confirmed, x.changed_by = text, ok, DECIDED_BY
    for x in rows.values():                                               # every other proposed rule was answered "yes"
        if x.kind == "rule" and x.changed_by.startswith("proposed"):
            x.confirmed, x.changed_by = True, DECIDED_BY
    n = 0
    for i, (kind, key, item, l, d, h, value, pref, note) in enumerate(SEED):
        if key not in have:
            x = db.Standard(kind=kind, key=key, item=item, l=l, d=d, h=h, value=value, preferred=pref, note=note, order=i, confirmed=False, changed_by="draft (#102)")
            if key in DECIDED or key in NEW_DECIDED:
                for k, v in DECIDED.get(key, {}).items():
                    setattr(x, k, v)
                x.confirmed, x.changed_by = True, DECIDED_BY
            s.add(x)
            n += 1
    for i, (key, rule, area) in enumerate(RULES):
        text = RULES_DECIDED.get(key, (rule,))[0]
        if "rule_" + key not in have and text:
            s.add(db.Standard(kind="rule", key="rule_" + key, item=text, note=area, order=1000 + i, confirmed=True, changed_by=DECIDED_BY))
            n += 1
    return n


def _nums(text):
    return [int(x) for x in re.findall(r"\d+", text or "")]


def size(key):
    """-> dict(L=[..], D=[..], H=[..], note) of a standard size, from the table."""
    with db.Session() as s:
        seed(s); s.commit()
        x = s.scalar(select(db.Standard).where(db.Standard.key == key))
        if x is None:
            raise KeyError(key)
        return dict(L=_nums(x.l), D=_nums(x.d), H=_nums(x.h), note=x.note, confirmed=x.confirmed)


def item_name(key):
    """The item's name as on the Standards page."""
    with db.Session() as s:
        seed(s); s.commit()
        x = s.scalar(select(db.Standard).where(db.Standard.key == key))
        return x.item if x else key


def items(kind="size"):
    """-> [(key, item)] of the table, in its order (for a "which standard item is it?" question)."""
    with db.Session() as s:
        seed(s); s.commit()
        return [(x.key, x.item) for x in s.scalars(select(db.Standard).where(db.Standard.kind == kind).order_by(db.Standard.order, db.Standard.id))]


def value(key, preferred=False):
    """A clearance or limit in mm, from the table (the preferred value when asked and given)."""
    with db.Session() as s:
        seed(s); s.commit()
        x = s.scalar(select(db.Standard).where(db.Standard.key == key))
        if x is None:
            raise KeyError(key)
        return (x.preferred if preferred and x.preferred else x.value)


def layer_table():
    """The plan-layer table [(words, role)] in its order, as edited on this page."""
    with db.Session() as s:
        seed(s); s.commit()
        return [(x.item, x.note) for x in s.scalars(select(db.Standard).where(db.Standard.kind == "layer").order_by(db.Standard.order, db.Standard.id))]


def _may_edit(user):
    return auth.level(user) in ("admin", "admin2")


@router.get("/standards", response_class=HTMLResponse)
def page(request: Request, saved: str = "", user=User):
    if not _may_edit(user):
        raise HTTPException(403, "Only the administrators can see and change the standards")
    with db.Session() as s:
        seed(s); s.commit()
        rows = list(s.scalars(select(db.Standard).order_by(db.Standard.order, db.Standard.id)))
        log = list(s.scalars(select(db.StandardLog).order_by(db.StandardLog.id.desc()).limit(30)))
    return T.TemplateResponse(request, "standards.html", ctx(user, nav="standards", kinds=KINDS, rows=rows, log=log, saved=saved, roles=planmod.ROLES,
                                                              can_confirm=user.role == "admin"))


@router.post("/standards/{sid}")
async def save(request: Request, sid: int, user=User):
    """Saves one row; every changed field is recorded. Only Kushal (administrator) ticks a row confirmed."""
    if not _may_edit(user):
        raise HTTPException(403, "Only the administrators can change the standards")
    form = await request.form()
    with db.Session() as s:
        x = s.get(db.Standard, sid)
        if x is None:
            raise HTTPException(404)
        changed = []
        for f in FIELDS:
            if f not in form:
                continue
            raw = " ".join(str(form.get(f) or "").split())
            if f in ("value", "preferred"):
                if raw and not re.fullmatch(r"\d{1,5}", raw):
                    raise HTTPException(400, "%s: give a whole number in mm" % x.item)
                new = int(raw) if raw else None
                if f == "value" and x.kind != "size" and new is None:
                    raise HTTPException(400, "%s: the value cannot be empty" % x.item)
            else:
                if f == "item" and not raw:
                    raise HTTPException(400, "The name cannot be empty")
                if f == "note" and x.kind == "layer" and raw not in planmod.ROLE_NAMES:
                    raise HTTPException(400, "%s: pick what the layer holds from the list" % x.item)
                if f in ("l", "d", "h") and raw and not re.fullmatch(r"\d{2,5}( ?/ ?\d{2,5})*", raw):
                    raise HTTPException(400, "%s: sizes are numbers in mm separated by /, for example 1200 / 1350" % x.item)
                new = raw
            old = getattr(x, f)
            if (old if old is not None else "") != (new if new is not None else ""):
                changed.append((f, old, new)); setattr(x, f, new)
        conf = bool(form.get("confirmed"))
        if conf != x.confirmed:
            if user.role != "admin":
                raise HTTPException(403, "Only Kushal confirms a standard")
            changed.append(("confirmed", x.confirmed, conf)); x.confirmed = conf
        for f, old, new in changed:
            s.add(db.StandardLog(standard_id=x.id, item=x.item, field=f, old="" if old is None else str(old), new="" if new is None else str(new), by=user.name))
        if changed:
            x.changed_by, x.changed_at = user.name, db.now()
        s.commit()
    return RedirectResponse("/standards?saved=%d#s%d" % (sid, sid), status_code=303)
