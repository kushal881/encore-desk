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


def seed():
    """Adds any default rate that is missing (by key). Never changes a rate that exists."""
    with db.Session() as s:
        have = {r.key for r in s.scalars(select(db.Rate))}
        for g, k, n, u, v in DEFAULTS:
            if k not in have:
                s.add(db.Rate(group=g, key=k, name=n, unit=u, rate=v, placeholder=True, changed_by="Placeholder"))
        s.commit()


def table():
    """{key: rate} for costing."""
    seed()
    with db.Session() as s:
        return {r.key: r.rate for r in s.scalars(select(db.Rate).where(db.Rate.active == True))}  # noqa: E712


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
    groups = list(dict.fromkeys(r.group for r in rows))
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
