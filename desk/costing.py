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
from . import rates  # noqa: F811

router = APIRouter()
SHEET = {"plpb25": 2440 * 1830, "plpb18": 2440 * 1830, "hdhmr18": 2440 * 1220, "mdf8": 2440 * 1220}
YIELD = 0.85          # share of a board that becomes parts after nesting and the 6 mm cutter (until the engine's nesting is used)


def sheets(area_mm2, board):
    """Whole boards for the order: total part area over the usable part of one board, rounded up."""
    return math.ceil(area_mm2 / (SHEET[board] * YIELD)) if area_mm2 > 0 else 0


def quoted(factory, delivery=0.0, install=0.0, r=None):
    """Kushal's rule (10-Dec-2026): price = factory + margin; quoted = price + the negotiation buffer on the price; the
    lowest he can go = the price. Delivery and installation at cost on top. Percentages from the Rates master."""
    r = r or rates.table()
    margin = factory * r["margin_pct"] / 100
    disc = (factory + margin) * r["discount_pct"] / 100
    return dict(factory=round(factory), margin=round(margin), discount=round(disc), site=round(delivery + install),
                total=round(factory + margin + disc + delivery + install), lowest=round(factory + margin + delivery + install))


def up(r):
    """factory cost each -> quoted rate each (margin, then the negotiation buffer)."""
    return (1 + r.get("margin_pct", 30) / 100) * (1 + r.get("discount_pct", 20) / 100)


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


# ---- v6 N9 part 2 (desk #265): costing of an enquiry's confirmed BOQ ------------------------------------------------
import datetime, io, os
from fastapi import Form, HTTPException
from fastapi.responses import RedirectResponse, Response
from sqlalchemy import select
from . import db

SECOND_OVER = 2500000          # Rs 25 lakh: a second approval by the other of Kushal / Sushil


def _enq(s, number):
    e = s.scalar(select(db.Enquiry).where(db.Enquiry.number == number))
    if e is None:
        raise HTTPException(404, "Enquiry %s was not found" % number)
    return e


def sheet(number):
    """The costing of the latest confirmed BOQ. -> dict(e, rows, totals, opens, latest, current) where opens lists what
    still stops approval, in plain words (Kushal 1-Dec-2026: never a costing with anything open)."""
    r = rates.table()
    with db.Session() as s:
        e = _enq(s, number)
        lines = [l for l in s.scalars(select(db.ReqLine).where(db.ReqLine.enquiry_id == e.id).order_by(db.ReqLine.no, db.ReqLine.id))
                 if not l.removed_at and l.kind == "item" and l.tag != "scope"]
        latest = s.scalars(select(db.Costing).where(db.Costing.enquiry_id == e.id).order_by(db.Costing.id.desc())).first()
        order = s.scalar(select(db.Order).where(db.Order.source_ref == e.number))
        drawn = {}
        if order is not None:
            for ol in order.lines:
                drawn[ol.source_line] = bool(ol.drawing) or bool(ol.revisions)
        s.expunge_all()
    opens = []
    if e.status in ("new", "list") or not e.list_rev:
        opens.append("Confirm the BOQ first")
    if e.status == "changed":
        opens.append("The BOQ has changes not yet confirmed")
    rows, factory = [], 0.0
    for l in lines:
        amt = (l.cost or 0) * (l.qty or 0)
        why = ""
        det = l.cost_detail or {}
        if l.cost is None:
            why = "No cost yet"
        elif det.get("opens"):
            why = "Open in the drawing's costing"
            for o in det["opens"]:
                opens.append("%s: %s" % (l.serial or l.text[:30], o))
        elif l.tag in ("encore", "custom") and order is not None and not drawn.get("boq-%d" % l.id):
            why = "Not drawn yet"
        if why and why != "Open in the drawing's costing":
            opens.append("%s: %s" % (l.serial or l.text[:30], why))
        rows.append(dict(id=l.id, serial=l.serial, area=l.area, size=l.size, text=l.model or l.text, tag=l.tag, qty=l.qty or 0, cost=l.cost, how=l.cost_how,
                         amount=round(amt), why=why, detail=det or None))
        factory += amt
    seats = sum(x["qty"] for x in rows if x["tag"] == "encore" and "workstation" in x["text"].lower())
    delivery = r["delivery_trip"] * max(1, -(-int(sum(x["qty"] for x in rows)) // 60)) if rows else 0
    install = r["install_ws"] * seats
    totals = quoted(factory, delivery, install, r)
    totals.update(delivery=round(delivery), install=round(install))
    current = latest is not None and latest.boq_rev == e.list_rev
    return dict(e=e, rows=rows, totals=totals, opens=opens, latest=latest, current=current, rates=r)


def set_cost(lid, value, how, user):
    if user.role == "production":
        raise HTTPException(403, "Costing is not open to production")
    try:
        v = float(str(value).replace(",", ""))
    except ValueError:
        raise HTTPException(400, "Enter the cost as a number")
    if v < 0:
        raise HTTPException(400, "A cost cannot be below zero")
    with db.Session() as s:
        l = s.get(db.ReqLine, lid)
        if l is None or l.removed_at:
            raise HTTPException(404, "This line is not there any more")
        l.cost, l.cost_how, l.cost_detail = v, (how or "Entered by %s" % user.name)[:120], None
        number = s.get(db.Enquiry, l.enquiry_id).number
        s.commit()
    return number


AUTO = "From drawing "


def drawn_lines(e_id, number):
    """{req line id: latest issued Revision} for the enquiry's lines that have a drawing."""
    with db.Session() as s:
        order = s.scalar(select(db.Order).where(db.Order.source_ref == number))
        out = {}
        if order is not None:
            for ol in order.lines:
                if ol.source_line.startswith("boq-") and ol.revisions and not ol.cancelled_at:
                    out[int(ol.source_line[4:])] = ol.revisions[-1]
        s.expunge_all()
    return out


def auto_cost(number, user, force=False, edir=None):
    """v6 N9 part 3 (#299): every drawn line costed from its latest drawing's engine BOM x the rates (rules, no AI).
    A cost typed by hand is kept unless force. -> dict(done=[serials], kept=[...], failed=[(serial, reason)])."""
    from . import bomcost, engines
    if user.role == "production":
        raise HTTPException(403, "Costing is not open to production")
    r = rates.table()
    with db.Session() as s:
        e = _enq(s, number); s.expunge(e)
    revs = drawn_lines(e.id, number)
    res = dict(done=[], kept=[], failed=[])
    with db.Session() as s:
        lines = [l for l in s.scalars(select(db.ReqLine).where(db.ReqLine.enquiry_id == e.id)) if not l.removed_at and l.kind == "item"]
        for l in lines:
            rv = revs.get(l.id)
            name = l.serial or l.text[:30]
            if rv is None:
                continue
            if l.cost is not None and not (l.cost_how or "").startswith(AUTO) and not force:
                res["kept"].append(name); continue
            sp = dict(rv.spec or {})
            if not sp.get("model"):
                res["failed"].append((name, "the drawing has no product file")); continue
            try:
                path = engines.bom({rv.number: sp}, "costing/%s/line%d-%s.xlsx" % (e.id, l.id, rv.rev), edir=edir, client=e.client_name or "Client")
                c = bomcost.cost(bomcost.read(path), l.qty or 1, r)
            except Exception as x:                                        # noqa: BLE001 -- shown on the line in plain words
                res["failed"].append((name, str(x)[:200])); continue
            l.cost = c["each"]
            l.cost_how = ("%s%s Rev %s" % (AUTO, rv.number, rv.rev))[:120]
            l.cost_detail = dict(drawing=rv.number, rev=rv.rev, lines=c["lines"], opens=c["opens"], estimates=c["estimates"], sqft=c["sqft"],
                                 qty=c["qty"], at=datetime.datetime.now().strftime("%d %b %Y %H:%M"), by=user.name)
            res["done"].append(name)
        s.commit()
    return res


def may_approve(user):
    from .auth import level
    return level(user) in ("admin", "admin2")


def approve(number, user):
    """Kushal or Sushil (administrator or secondary administrator) approve. Over Rs 25 lakh the other of them approves too."""
    if not may_approve(user):
        raise HTTPException(403, "Only Kushal or Sushil approve costings")
    sh = sheet(number)
    if sh["opens"]:
        raise HTTPException(400, "Still open: " + "; ".join(sh["opens"][:6]))
    with db.Session() as s:
        e = _enq(s, number)
        c = s.scalars(select(db.Costing).where(db.Costing.enquiry_id == e.id).order_by(db.Costing.id.desc())).first()
        if c is not None and c.boq_rev == e.list_rev and c.status == "waiting":
            if c.approved_by == user.name:
                raise HTTPException(400, "The second approval is by the other of Kushal or Sushil")
            c.second_by, c.status = user.name[:120], "approved"
        else:
            big = sh["totals"]["total"] > SECOND_OVER
            c = db.Costing(enquiry_id=e.id, boq_rev=e.list_rev, lines=sh["rows"], rates=sh["rates"], totals=sh["totals"],
                           status="waiting" if big else "approved", approved_by=user.name[:120])
            s.add(c)
        if c.status == "approved":
            e.status = "costed"
        s.commit(); s.refresh(c); s.expunge(c)
    return c


def xlsx(number):
    import openpyxl
    sh = sheet(number)
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "Costing"
    ws.append(["Costing", sh["e"].number, sh["e"].client_name, "BOQ Rev %d" % (sh["e"].list_rev or 0)])
    ws.append([])
    ws.append(["#", "Area", "Item", "Supply as", "Qty", "Factory cost each", "Amount", "Cost from"])
    for x in sh["rows"]:
        ws.append([x["serial"], x["area"], x["text"], x["tag"], x["qty"], x["cost"], x["amount"], x["how"]])
    ws.append([])
    t = sh["totals"]
    for k, n in (("factory", "Factory cost"), ("margin", "Margin"), ("discount", "Discount scope"), ("site", "Delivery and installation, at cost"), ("total", "Quoted, before GST")):
        ws.append(["", "", n, "", "", "", t[k]])
    b = io.BytesIO(); wb.save(b)
    return b.getvalue()


@router.get("/enquiries/{number}/costing", response_class=HTMLResponse)
def costing_page(request: Request, number: str, error: str = "", done: str = "", user=User):
    if user.role == "production":
        raise HTTPException(403, "Costing is not open to production")
    sh = sheet(number)
    return T.TemplateResponse(request, "costing_enq.html", ctx(user, error=error, done=done, second_over=SECOND_OVER, can_approve=may_approve(user), nav="new", **sh))


@router.post("/enquiries/lines/{lid}/cost")
def cost_post(lid: int, cost: str = Form(""), how: str = Form(""), user=User):
    from urllib.parse import quote
    try:
        number = set_cost(lid, cost, how, user)
    except HTTPException as x:
        if x.status_code in (403, 404):
            raise
        with db.Session() as s:
            l = s.get(db.ReqLine, lid)
            number = s.get(db.Enquiry, l.enquiry_id).number
        return RedirectResponse("/enquiries/%s/costing?error=%s" % (number, quote(x.detail)), status_code=303)
    return RedirectResponse("/enquiries/%s/costing" % number, status_code=303)


@router.post("/enquiries/{number}/costing/auto")
def auto_post(number: str, force: str = Form(""), user=User):
    from urllib.parse import quote
    res = auto_cost(number, user, force=bool(force))
    msg = []
    if res["done"]:
        msg.append("Costed from the drawings: %s" % ", ".join(res["done"]))
    if res["kept"]:
        msg.append("Typed costs kept: %s" % ", ".join(res["kept"]))
    if res["failed"]:
        msg.append("Not costed: " + "; ".join("%s (%s)" % x for x in res["failed"]))
    if not msg:
        msg.append("No drawn products to cost yet")
    key = "error" if res["failed"] and not res["done"] else "done"
    return RedirectResponse("/enquiries/%s/costing?%s=%s" % (number, key, quote(". ".join(msg))), status_code=303)


@router.post("/enquiries/{number}/costing/approve")
def approve_post(number: str, user=User):
    from urllib.parse import quote
    try:
        c = approve(number, user)
    except HTTPException as x:
        if x.status_code == 403:
            raise
        return RedirectResponse("/enquiries/%s/costing?error=%s" % (number, quote(x.detail)), status_code=303)
    msg = "Costing approved" if c.status == "approved" else "Approved. Over Rs 25 lakh: the other of Kushal or Sushil approves next"
    return RedirectResponse("/enquiries/%s/costing?done=%s" % (number, quote(msg)), status_code=303)


@router.get("/enquiries/{number}/costing.xlsx")
def costing_xlsx(number: str, user=User):
    if user.role == "production":
        raise HTTPException(403, "Costing is not open to production")
    return Response(xlsx(number), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="Costing %s.xlsx"' % number})
