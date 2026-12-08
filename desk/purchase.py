"""v5 N14: Purchase. The bought-out items of every active quotation, for the people who buy them: a list of quotations with
bought-out items, and per quotation Product, Description, Qty. The items are the quotation lines the desk set aside as
"Bought-out item" (desk/nodrawing.py: Odoo route Buy and not Manufacture, and every chair); services, installation and
transport are not bought here and are not listed. Nothing is written to Odoo from these pages. Follow-up (Kushal 4-Dec-2026):
each item can be marked ordered (kept on the desk, an administrator can undo it) and the list exported to Excel.
Production staff keep their own section. Routes are kept here, apart from app.py; app.py includes this router at its end."""
import io
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import select
from . import db, auth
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
        out.append(dict(id=r.id, product=("Product %d · %s" % (r.no, name)) if r.no else name, description=desc, qty=_qty(r.qty), qty_n=float(r.qty or 0),
                        ordered_by=r.ordered_by or "", ordered_at=r.ordered_at))
    return out


def quotations(q=""):
    """Active quotations with bought-out items, newest first: [dict(ref, job, client, lines, qty)]."""
    with db.Session() as s:
        orders = list(s.scalars(select(db.Order).where(db.Order.archived_at.is_(None)).order_by(db.Order.id.desc())))
        counts = {}
        for r in s.scalars(select(db.NoDrawingLine).where(db.NoDrawingLine.reason == BOUGHT)):
            n, t, k = counts.get(r.order_id, (0, 0.0, 0))
            counts[r.order_id] = (n + 1, t + float(r.qty or 0), k + (1 if r.ordered_at else 0))
        out = [dict(ref=o.source_ref, job=o.job_order or "", client=o.client.name, lines=counts[o.id][0], qty=_qty(counts[o.id][1]), ordered=counts[o.id][2])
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
    return T.TemplateResponse(request, "purchase_one.html", ctx(user, nav="purchase", q=info, items=bought(info["id"]),
                                                                 can_mark=user.role != "production", can_undo=auth.level(user) in ("admin", "admin2")))


# ---- Mark ordered and Export (Kushal 4-Dec-2026) ------------------------------------------------------------------------------

def _order_and_item(s, ref, iid):
    o = s.scalar(select(db.Order).where(db.Order.source_ref == ref))
    it = s.get(db.NoDrawingLine, iid) if o is not None else None
    if o is None or it is None or it.order_id != o.id or it.reason != BOUGHT:
        raise HTTPException(404, "No such bought-out item on %s" % ref)
    if o.archived_at:
        raise HTTPException(400, "%s is taken off the active lists; reopen it first" % ref)
    return o, it


@router.post("/purchase/{ref}/ordered-all")
def mark_all_ordered(ref: str, user=User):
    """Kushal 8-Dec-2026 (fewer steps): every bought-out item of the quotation not ordered yet, marked ordered in one press."""
    if user.role == "production":
        raise HTTPException(403, "Purchase is marked by the office")
    with db.Session() as s:
        o = s.scalar(select(db.Order).where(db.Order.source_ref == ref))
        if o is None:
            raise HTTPException(404)
        if o.archived_at:
            raise HTTPException(400, "%s is taken off the active lists; reopen it first" % ref)
        todo = [it for it in s.scalars(select(db.NoDrawingLine).where(db.NoDrawingLine.order_id == o.id, db.NoDrawingLine.reason == BOUGHT)) if not it.ordered_at]
        for it in todo:
            it.ordered_by, it.ordered_at = user.name[:120], db.now()
        if todo:
            s.add(db.Message(order_id=o.id, who="desk", text="%d bought-out item%s marked ordered by %s: %s." % (
                len(todo), "" if len(todo) == 1 else "s", user.name, "; ".join((it.name or "").split("\n")[0][:60] for it in todo))))
        s.commit()
    return RedirectResponse("/purchase/%s" % ref, status_code=303)


@router.post("/purchase/{ref}/{iid}/ordered")
def mark_ordered(ref: str, iid: int, user=User):
    """Marks one bought-out item as ordered (on the desk only; Odoo is not touched). Written in the quotation's history."""
    if user.role == "production":
        raise HTTPException(403, "Purchase is marked by the office")
    with db.Session() as s:
        o, it = _order_and_item(s, ref, iid)
        if not it.ordered_at:
            it.ordered_by, it.ordered_at = user.name[:120], db.now()
            s.add(db.Message(order_id=o.id, who="desk", text="Bought-out item marked ordered by %s: %s (qty %s)." % (user.name, (it.name or "").split("\n")[0][:120], _qty(it.qty))))
            s.commit()
    return RedirectResponse("/purchase/%s" % ref, status_code=303)


@router.post("/purchase/{ref}/{iid}/undo")
def undo_ordered(ref: str, iid: int, user=User):
    """Takes a wrong "ordered" mark back. Administrators only; written in the history."""
    if auth.level(user) not in ("admin", "admin2"):
        raise HTTPException(403, "Only an administrator can undo an ordered mark")
    with db.Session() as s:
        o, it = _order_and_item(s, ref, iid)
        if it.ordered_at:
            s.add(db.Message(order_id=o.id, who="desk", text="Ordered mark taken back by %s: %s (was marked by %s)." % (user.name, (it.name or "").split("\n")[0][:120], it.ordered_by or "someone")))
            it.ordered_by, it.ordered_at = "", None
            s.commit()
    return RedirectResponse("/purchase/%s" % ref, status_code=303)


@router.get("/purchase/{ref}/export.xlsx")
def export(ref: str, user=User):
    """The quotation's purchase list as an Excel file."""
    import openpyxl
    from openpyxl.styles import Font
    with db.Session() as s:
        o = s.scalar(select(db.Order).where(db.Order.source_ref == ref))
        if o is None:
            raise HTTPException(404, "No quotation %s on the desk" % ref)
        oid, job, client = o.id, o.job_order or "", o.client.name
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "Purchase"
    ws.append(["Purchase list", ref + (" · " + job if job else ""), client])
    ws.append([])
    ws.append(["Product", "Description", "Qty", "Status", "Ordered by", "Ordered on"])
    for c in ws[3]:
        c.font = Font(bold=True)
    for i in bought(oid):
        ws.append([i["product"], i["description"], i["qty_n"] if i["qty"] != "—" else None, "Ordered" if i["ordered_at"] else "Not ordered",
                   i["ordered_by"], i["ordered_at"].strftime("%d %b %Y") if i["ordered_at"] else ""])
    for col, w in zip("ABCDEF", (40, 60, 8, 12, 20, 14)):
        ws.column_dimensions[col].width = w
    buf = io.BytesIO(); wb.save(buf)
    return Response(buf.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="Purchase list %s.xlsx"' % ref.replace('"', "")})
