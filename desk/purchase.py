"""v5 N14: Purchase. The bought-out items of every active quotation, for the people who buy them: a list of quotations with
bought-out items, and per quotation Product, Description, Qty. The items are the quotation lines the desk set aside as
"Bought-out item" (desk/nodrawing.py: Odoo route Buy and not Manufacture, and every chair); services, installation and
transport are not bought here and are not listed. Read only: nothing is ordered or written to Odoo from these pages.
Production staff keep their own section. Routes are kept here, apart from app.py; app.py includes this router at its end."""
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from . import db
from .app import T, User, ctx

router = APIRouter()
BOUGHT = "Bought-out item"
PER_PAGE = 25


def _qty(v):
    """1.0 -> "1", 2.5 -> "2.5", None -> "—"."""
    if v in (None, ""):
        return "—"
    v = float(v)
    return "%d" % v if v.is_integer() else ("%g" % v)


def bought(order_id):
    """The bought-out items of one quotation, in quotation order: [dict(product, description, qty)]."""
    with db.Session() as s:
        rows = list(s.scalars(select(db.NoDrawingLine).where(db.NoDrawingLine.order_id == order_id, db.NoDrawingLine.reason == BOUGHT)
                              .order_by(db.NoDrawingLine.id)))
    out = []
    for r in rows:
        name = (r.name or "").split("\n")[0].strip()
        desc = " ".join(x.strip() for x in (r.description or "").splitlines() if x.strip())
        out.append(dict(product=("Product %d · %s" % (r.no, name)) if r.no else name, description=desc, qty=_qty(r.qty), qty_n=float(r.qty or 0)))
    return out


def quotations(q=""):
    """Active quotations with bought-out items, newest first: [dict(ref, job, client, lines, qty)]."""
    with db.Session() as s:
        orders = list(s.scalars(select(db.Order).where(db.Order.archived_at.is_(None)).order_by(db.Order.id.desc())))
        counts = {}
        for r in s.scalars(select(db.NoDrawingLine).where(db.NoDrawingLine.reason == BOUGHT)):
            n, t = counts.get(r.order_id, (0, 0.0))
            counts[r.order_id] = (n + 1, t + float(r.qty or 0))
        out = [dict(ref=o.source_ref, job=o.job_order or "", client=o.client.name, lines=counts[o.id][0], qty=_qty(counts[o.id][1]))
               for o in orders if o.id in counts]
    q = " ".join((q or "").lower().split())
    return [r for r in out if not q or q in " ".join((r["ref"], r["job"], r["client"])).lower()]


def count():
    """For the side panel: quotations with bought-out items. 0 on any error (a count never stops a page)."""
    try:
        return len(quotations())
    except Exception:                                                  # noqa: BLE001
        return 0


@router.get("/purchase", response_class=HTMLResponse)
def purchase(request: Request, q: str = "", page: int = 0, user=User):
    rows = quotations(q)
    pages = max(1, -(-len(rows) // PER_PAGE))
    page = min(max(0, page), pages - 1)
    return T.TemplateResponse(request, "purchase.html", ctx(user, nav="purchase", rows=rows[page * PER_PAGE:(page + 1) * PER_PAGE], found=len(rows),
                                                             page=page, pages=pages, per=PER_PAGE, q=q))


@router.get("/purchase/{ref}", response_class=HTMLResponse)
def purchase_one(request: Request, ref: str, user=User):
    with db.Session() as s:
        o = s.scalar(select(db.Order).where(db.Order.source_ref == ref))
        if o is None:
            raise HTTPException(404, "No quotation %s on the desk" % ref)
        info = dict(ref=o.source_ref, job=o.job_order or "", client=o.client.name, archived=bool(o.archived_at), id=o.id)
    return T.TemplateResponse(request, "purchase_one.html", ctx(user, nav="purchase", q=info, items=bought(info["id"])))
