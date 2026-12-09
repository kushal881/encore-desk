"""v6 N9 (desk #265): costing rules, from the Rates master (rates.py). Rules only, no AI.

- Factory cost = boards (counted for the whole order, not per product) + edge band + hardware + MS and powder coat +
  machine and labour.
- Quoted = factory cost + margin (30%) + discount scope (20%); delivery and installation are added at cost after that.
- Never a costing with anything open (Kushal 1-Dec-2026): costing() refuses while a line has no cost.
The sample ZEE workstation calculator (Kushal 9-Dec-2026) uses placeholder rates until his list comes in."""
import math
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from .app import T, User, ctx
from . import rates

router = APIRouter()
SHEET = {"plpb25": 2440 * 1830, "plpb18": 2440 * 1830, "hdhmr18": 2440 * 1220, "mdf8": 2440 * 1220}
YIELD = 0.85          # share of a board that becomes parts after nesting and the 6 mm cutter (until the engine's nesting is used)


def sheets(area_mm2, board):
    """Whole boards for the order: total part area over the usable part of one board, rounded up."""
    return math.ceil(area_mm2 / (SHEET[board] * YIELD)) if area_mm2 > 0 else 0


def quoted(factory, delivery=0.0, install=0.0, r=None):
    r = r or rates.table()
    margin = factory * r["margin_pct"] / 100
    disc = factory * r["discount_pct"] / 100
    return dict(factory=round(factory), margin=round(margin), discount=round(disc), site=round(delivery + install),
                total=round(factory + margin + disc + delivery + install))


def workstation(seats, width=1200, depth=600, b2b=True, screen="pinup", pedestal=True, r=None):
    """ZEE workstation, for the whole order. -> dict with each cost line and the totals. Seats >= 1."""
    r = r or rates.table()
    seats = max(1, int(seats))
    top = width * depth * seats                                             # 25 mm tops
    modesty = (width * 350 * seats) if not b2b else 0                      # single side: a modesty panel per seat
    ped_area = (2 * 650 * 450 + 2 * 400 * 450 + 3 * 400 * 150 + 400 * 650) * seats if pedestal else 0   # 18 mm pedestal box and fronts
    b25, b18 = sheets(top, "plpb25"), sheets(modesty + ped_area, "plpb18")
    edge_m = seats * (2 * (width + depth) / 1000 + (6 if pedestal else 0))
    legs = seats + (1 if not b2b else 0) + (seats // 2 if b2b else 0)      # loop legs per run, shared on back-to-back
    ms_kg = legs * 9.5 + seats * 3.2                                        # legs and beam per seat
    screen_cost = {"none": 0, "pinup": 1450, "glass": 1900}.get(screen, 1450) * seats
    hw = seats * (r["grommet65"] + 8 * r["minifix"]) + (seats * (3 * 0 + r["lock"] + 3 * r["tandem450"] * 0.35) if pedestal else 0)
    lines = [("Boards 25 mm (tops)", "%d sheets" % b25, b25 * r["plpb25"]),
             ("Boards 18 mm (pedestals, modesty)", "%d sheets" % b18, b18 * r["plpb18"]),
             ("Edge band", "%.0f m" % edge_m, edge_m * r["eb22x2"]),
             ("MS frame and powder coat", "%.0f kg" % ms_kg, ms_kg * r["ms_kg"] + ms_kg * 0.9 * r["powder_sqft"]),
             ("Screen", {"none": "None", "pinup": "Pin-up", "glass": "Glass"}.get(screen, "Pin-up"), screen_cost),
             ("Hardware", "grommets, minifix, locks, channels", hw),
             ("Machine and labour", "%d panels" % (seats * (8 if pedestal else 2)),
              seats * (8 if pedestal else 2) * r["drill_panel"] + edge_m * r["eb_m"] + seats * 0.75 * r["assembly_hr"] + (b25 + b18) * 14 * r["nest_min"])]
    factory = sum(x[2] for x in lines)
    q = quoted(factory, r["delivery_trip"] * max(1, math.ceil(seats / 24)), r["install_ws"] * seats, r)
    return dict(lines=[(a, b, round(c)) for a, b, c in lines], seats=seats, per_seat=round(q["total"] / seats), sheets=b25 + b18, **q)


@router.get("/costing/workstation", response_class=HTMLResponse)
def ws_page(request: Request, seats: int = 8, width: int = 1200, depth: int = 600, layout: str = "b2b", screen: str = "pinup",
            pedestal: int = 1, user=User):
    seats = max(1, min(seats, 999))
    res = workstation(seats, width, depth, layout == "b2b", screen, bool(pedestal))
    with __import__("desk.db", fromlist=["Session"]).Session() as s:
        from sqlalchemy import select, func
        from . import db
        n_ph = s.scalar(select(func.count()).select_from(db.Rate).where(db.Rate.placeholder == True)) or 0   # noqa: E712
    return T.TemplateResponse(request, "costing_ws.html", ctx(user, r=res, seats=seats, width=width, depth=depth, layout=layout, screen=screen,
                                                               pedestal=pedestal, n_ph=n_ph, nav="settings"))
