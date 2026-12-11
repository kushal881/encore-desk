"""v6 N8 (desk #264): the Rates master used by costing (N9).

Starts with placeholder rates, clearly marked, until Kushal's rates come in (11-Dec-2026). Admins change a rate; every
change is kept (RateChange) and a costing keeps the rates it was made with. Others may only look."""
from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from . import db
from .app import T, User, ctx

router = APIRouter()

# (group, key, name, unit, placeholder rate) -- placeholders only, replaced by Kushal's list
DEFAULTS = (
    ("Boards", "plpb18", "PLPB 18 mm, 2440 x 1830", "sheet", 2150), ("Boards", "plpb25", "PLPB 25 mm, 2440 x 1830", "sheet", 2890),
    ("Boards", "hdhmr18", "Prelam HDHMR 18 mm, 2440 x 1220", "sheet", 2780), ("Boards", "mdf8", "MDF 8 mm back panel, 2440 x 1220", "sheet", 780),
    ("Edge band", "eb22x2", "PVC 22 x 2", "m", 14), ("Edge band", "eb30x2", "PVC 30 x 2", "m", 19), ("Edge band", "eb22x08", "PVC 22 x 0.8", "m", 6),
    ("Hardware", "hinge", "Soft-close hinge", "pc", 95), ("Hardware", "tandem450", "Tandem drawer 450", "set", 1450),
    ("Hardware", "minifix", "Minifix with dowel", "set", 4), ("Hardware", "lock", "Lock, drawer or shutter", "pc", 120),
    ("Hardware", "grommet65", "Grommet 65 mm", "pc", 40), ("Hardware", "lpatti", "L patti 50 x 30 x 30", "pc", 12),
    ("MS and powder coat", "ms_kg", "MS pipe and sheet", "kg", 78), ("MS and powder coat", "powder_sqft", "Powder coating (job work)", "sq ft", 18),
    ("Machine and labour", "nest_min", "Nesting router", "min", 22), ("Machine and labour", "eb_m", "Edge banding", "m", 6),
    ("Machine and labour", "drill_panel", "6-side drilling", "panel", 15), ("Machine and labour", "assembly_hr", "Assembly and packing", "hour", 180),
    ("Site", "delivery_trip", "Delivery, Delhi NCR", "trip", 3500), ("Site", "install_ws", "Installation per workstation", "seat", 350),
    ("Margin", "margin_pct", "Margin on factory cost", "%", 30), ("Margin", "discount_pct", "Discount scope on factory cost", "%", 20),
)


# Encore's own rates for the automatic costing from the engine BOM (bomcost.py): (group, key, name, unit, estimate?).
# The figures are NOT in this repository (Kushal 11-Dec-2026: nothing internal in public): they come from the server's
# private DESK_RATES setting (JSON {key: rate}) or are set on the Rates page. A rate not given stays "Not set" (0) and
# the costing lists it as open. An estimate is a rate Kushal has not confirmed yet.
KUSHAL = (
    ("Boards", "board_sqft", "Prelaminated particle board 18 mm (every other thickness pro rata to thickness)", "sq ft", False),
    ("Boards", "storage_board_sqft", "Whole board charged for a storage carcass", "sq ft", False),
    ("Boards", "part_board_factor", "Thin boards and drawer boxes, cut from part boards (x)", "times", False),
    ("Making", "making_sqft", "Manufacturing, panel line with overheads, per sq ft of board charged", "sq ft", False),
    ("Edge band", "eb2_m", "PVC edge band 2 mm, any width", "m", False),
    ("Edge band", "eb08_m", "PVC edge band 0.8 mm, any width", "m", False),
    ("Metal", "metal_kg", "Metal frame all in: MS pipe, cutting, welding, powder coating, plates, U brackets, bolts, screws, end caps, adjustors", "kg", False),
    ("Screens", "screen_pinup_sqft", "Pin-up screen (each side up to the next 150 mm, then the next 0.5 ft)", "sq ft", False),
    ("Screens", "screen_glass_sqft", "Coloured glass screen 8 mm", "sq ft", False),
    ("Screens", "screen_al_sqft", "AL frame screen 32 mm", "sq ft", False),
    ("Screens", "screen_magglass_sqft", "Magnetic glass screen", "sq ft", False),
    ("Screens", "bracket_set", "Screen brackets (set of 2)", "set", False),
    ("Hardware", "raceway_300", "Raceway, per 300 mm running", "300 mm", False),
    ("Hardware", "grommet", "Cable grommet 65 mm", "pc", False),
    ("Hardware", "hinge_pair", "Hinge", "pair", False),
    ("Hardware", "lock_pc", "Lock", "pc", False),
    ("Hardware", "handle_pc", "Handle", "pc", False),
    ("Hardware", "channel_pair", "Drawer channel, normal telescopic", "pair", False),
    ("Hardware", "leveller_pc", "Leveller (storage)", "pc", False),
    ("Hardware", "minifix_pc", "Minifix", "pc", False),
    ("Hardware", "dowel_pc", "Dowel", "pc", False),
    ("Hardware", "lpatti_pc", "L patti for the skirting", "pc", False),
    ("Hardware", "screw_pc", "Screw", "pc", True),
    ("Hardware", "shoe_buffer_pc", "Shoe buffer", "pc", True),
    ("Hardware", "shelf_pin_pc", "Shelf pin", "pc", True),
)
NAMES = {k: n for g, k, n, u, e in KUSHAL}


def private_rates():
    """{key: rate} from the server's private DESK_RATES setting (JSON), or {}."""
    import json, os
    try:
        d = json.loads(os.environ.get("DESK_RATES") or "{}")
        return {str(k): float(v) for k, v in d.items() if isinstance(v, (int, float)) and v >= 0}
    except (ValueError, AttributeError):
        return {}


# the first placeholder rates (N8), replaced by Kushal's rates above: kept for old costings, no longer shown
REPLACED = {"plpb18", "plpb25", "hdhmr18", "mdf8", "eb22x2", "eb30x2", "eb22x08", "hinge", "minifix", "lock", "grommet65", "lpatti",
            "ms_kg", "powder_sqft", "nest_min", "eb_m", "drill_panel", "assembly_hr"}
FROM_SHEET = {"margin_pct": "Margin on factory cost", "discount_pct": "Negotiation buffer on the price (lowest = quoted less the buffer)"}


def seed():
    """Adds any rate that is missing (by key). A private rate (DESK_RATES) replaces a placeholder or "Not set" rate once
    (kept in the history); a rate someone has set on the Rates page is never changed. Replaced placeholders are hidden."""
    with db.Session() as s:
        rows = {r.key: r for r in s.scalars(select(db.Rate))}
        for g, k, n, u, v in DEFAULTS:
            if k not in rows:
                rows[k] = db.Rate(group=g, key=k, name=n, unit=u, rate=v, placeholder=True, changed_by="Placeholder")
                s.add(rows[k])
        given = private_rates()
        for g, k, n, u, est in KUSHAL:
            if k not in rows:
                rows[k] = db.Rate(group=g, key=k, name=n, unit=u, rate=0, placeholder=True, changed_by="Not set")
                s.add(rows[k])
        s.flush()
        for k, n in list(NAMES.items()) + list(FROM_SHEET.items()):
            r = rows[k]
            if k in FROM_SHEET:
                r.name = n
            if r.placeholder and k in given and (r.changed_by in ("Not set", "Placeholder") or r.rate != given[k]):
                if r.rate != given[k]:
                    s.add(db.RateChange(rate_id=r.id, old=r.rate, new=given[k], by="Kushal's rate list"))
                est = k in NAMES and next(e for g, kk, nn, u, e in KUSHAL if kk == k)
                r.rate, r.placeholder, r.changed_by = given[k], est, "Kushal's rate list (estimate)" if est else "Kushal's rate list"
        for k in REPLACED:
            if k in rows and rows[k].active and rows[k].placeholder:
                rows[k].active = False
        s.commit()


def table():
    """{key: rate} for costing (hidden old placeholders included, so old calculators still work)."""
    seed()
    with db.Session() as s:
        return {r.key: r.rate for r in s.scalars(select(db.Rate))}


def board_rate(t, r=None):
    """Rs per sq ft of a prelaminated particle board t mm thick: pro rata to thickness from the 18 mm rate (Kushal 11-Dec-2026)."""
    r = r or table()
    return r["board_sqft"] * float(t) / 18


def change(rid, value, user):
    """Sets a rate (admins only); keeps the old value in the history; the rate is no longer a placeholder."""
    if user.role != "admin":
        raise HTTPException(403, "Only Kushal or Sushil change rates")
    try:
        v = float(str(value).replace(",", ""))
    except ValueError:
        raise HTTPException(400, "Enter the rate as a number")
    if v < 0:
        raise HTTPException(400, "A rate cannot be below zero")
    with db.Session() as s:
        r = s.get(db.Rate, rid)
        if r is None:
            raise HTTPException(404, "This rate is not there")
        if r.unit == "%" and v > 100:
            raise HTTPException(400, "A percentage cannot be above 100")
        s.add(db.RateChange(rate_id=r.id, old=r.rate, new=v, by=user.name[:120]))
        r.rate, r.placeholder, r.changed_by, r.changed_at = v, False, user.name[:120], db.now()
        s.commit()


@router.get("/settings/rates", response_class=HTMLResponse)
def rates_page(request: Request, group: str = "", hist: int = 0, error: str = "", user=User):
    seed()
    with db.Session() as s:
        rows = list(s.scalars(select(db.Rate).where(db.Rate.active == True).order_by(db.Rate.id)))  # noqa: E712
        history = list(s.scalars(select(db.RateChange).where(db.RateChange.rate_id == hist).order_by(db.RateChange.id.desc()))) if hist else []
        s.expunge_all()
    order = ["Boards", "Making", "Edge band", "Metal", "Screens", "Hardware", "Site", "Margin"]
    groups = sorted(dict.fromkeys(r.group for r in rows), key=lambda g: order.index(g) if g in order else 99)
    group = group if group in groups else groups[0]
    return T.TemplateResponse(request, "rates.html", ctx(user, rows=[r for r in rows if r.group == group], groups=groups, group=group,
                                                          n_placeholder=sum(1 for r in rows if r.placeholder), hist=hist, history=history,
                                                          hist_rate=next((r for r in rows if r.id == hist), None), error=error,
                                                          can_edit=user.role == "admin", nav="settings"))


@router.post("/settings/rates/{rid}")
def rate_post(rid: int, rate: str = Form(""), group: str = Form(""), user=User):
    from urllib.parse import quote
    try:
        change(rid, rate, user)
    except HTTPException as x:
        if x.status_code == 403:
            raise
        return RedirectResponse("/settings/rates?group=%s&error=%s" % (quote(group), quote(x.detail)), status_code=303)
    return RedirectResponse("/settings/rates?group=%s" % quote(group), status_code=303)
