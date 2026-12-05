"""v5 N22 (mockup v5, Quotation > Order and payments; the portal's Order and payments tab).

The client confirms the order once every drawing is approved: with a purchase order (number and file, both needed) or, with
no PO, by accepting the quotation as it is (a tick). Encore checks it and accepts it; from then the order is locked. Encore
can also record an order the client sent by email (PO number, or accepted by email / WhatsApp / signed quotation) with the
proof, which locks it at once. After that, either side can ask for a change; the other side accepts or declines it.
Payments come from Odoo, read only: the invoices of the quotation and the client's payments; a payment not matched to an
invoice yet is shown as "advance received (ledger)" (Kushal 3-Dec-2026).
"""
import datetime, os, re
from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from . import db, engines

router = APIRouter()


def state(o):
    """-> dict(confirm (latest OrderConfirm or None), locked, waiting, changes [OrderChange], approved_all)"""
    with db.Session() as s:
        cs = s.scalars(select(db.OrderConfirm).where(db.OrderConfirm.order_id == o.id).order_by(db.OrderConfirm.id)).all()
        ch = s.scalars(select(db.OrderChange).where(db.OrderChange.order_id == o.id).order_by(db.OrderChange.id)).all()
    acc = next((c for c in reversed(cs) if c.status == "accepted"), None)
    wait = next((c for c in reversed(cs) if c.status == "waiting"), None)
    stage = getattr(o, "stage", "") or "drawing"
    return dict(confirm=acc or wait, locked=acc is not None, waiting=wait is not None and acc is None, changes=list(ch),
                open_change=next((c for c in ch if c.status == "asked"), None), approved_all=stage in ("approved", "production", "completed"))


def money(o, source=None):
    """Odoo invoices and payments (read only), or None when Odoo is not set up or cannot be reached."""
    from .app import ODOO
    src = source or ODOO
    if src is None or not getattr(src, "configured", False) or not hasattr(src, "money"):
        return None
    try:
        return src.money(o.source_ref)
    except Exception as e:                                               # shown in plain words, never a stop
        import logging
        logging.getLogger("desk.odoo").warning("Odoo payments for %s: %s", o.source_ref, e)
        return dict(error=str(e)[:200])


def _save(o, up, data, kind):
    safe = re.sub(r"[^\w.\-]+", "_", up.filename)[-80:]
    path = os.path.join(engines.FILES, str(o.id), "order", "%s-%d-%s" % (kind, int(datetime.datetime.now().timestamp()), safe))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, "wb").write(data)
    return path


def _log(o, text):
    with db.Session() as s:
        s.add(db.Message(order_id=o.id, who="desk", text=text))
        s.commit()


# ---- the desk ----------------------------------------------------------------------------------------------------------------

from .app import T, User, ctx, load, auth   # noqa: E402


@router.get("/orders/{ref}/payments", response_class=HTMLResponse)
def page(request: Request, ref: str, msg: str = "", user=User):
    from .quotepage import locks, early, _stage_page
    o = load(ref)
    if "payments" in locks(o):
        return _stage_page(request, ref, "payments", user)
    from .portalmsg import general
    return T.TemplateResponse(request, "payments.html", ctx(user, o=o, tab="payments", st=state(o), money=money(o), msg=msg, cmsgs=general(o),
                                                           started=early(o).get("payments")))


@router.get("/orders/{ref}/order/file/{cid}")
def order_file(ref: str, cid: int, user=User):
    from fastapi.responses import FileResponse
    o = load(ref)
    with db.Session() as s:
        c = s.get(db.OrderConfirm, cid)
    if c is None or c.order_id != o.id or not c.file or not os.path.exists(c.file):
        raise HTTPException(404, "The file is not there")
    return FileResponse(c.file, filename=c.file_name or os.path.basename(c.file))


@router.post("/orders/{ref}/order/accept")
def accept(ref: str, user=User):
    o = load(ref)
    st = state(o)
    if not st["waiting"]:
        raise HTTPException(400, "There is no order from the client waiting to be accepted")
    with db.Session() as s:
        c = s.get(db.OrderConfirm, st["confirm"].id)
        c.status, c.accepted_by, c.accepted_at = "accepted", user.name, db.now()
        s.commit()
    _log(o, "Order accepted and locked by %s (%s)." % (user.name, "PO %s" % st["confirm"].po_number if st["confirm"].how == "po" else "quotation accepted"))
    return RedirectResponse("/orders/%s/payments" % ref, status_code=303)


@router.post("/orders/{ref}/order/record")
async def record(request: Request, ref: str, user=User):
    """The client sent the order by email: a PO number, or the quotation accepted (how); the file or proof is needed."""
    form = await request.form()
    o = load(ref)
    st = state(o)
    if st["locked"]:
        raise HTTPException(400, "The order is already confirmed and locked")
    how = form.get("how") or "po"
    po = (form.get("po_number") or "").strip()
    up = form.get("file")
    data = await up.read() if up is not None and getattr(up, "filename", "") else b""
    back = "/orders/%s/payments?msg=%s"
    if how == "po" and not po:
        return RedirectResponse(back % (ref, "Add the PO number"), status_code=303)
    if not data:
        return RedirectResponse(back % (ref, "Attach the PO or the proof"), status_code=303)
    path = _save(o, up, data, "po" if how == "po" else "accepted")
    with db.Session() as s:
        s.add(db.OrderConfirm(order_id=o.id, how="po" if how == "po" else "accept", po_number=po[:120], file=path, file_name=up.filename[:200],
                              side="encore", by=user.name, status="accepted", accepted_by=user.name, accepted_at=db.now(),
                              note=(form.get("via") or "")[:200]))
        s.commit()
    _log(o, "Order recorded and locked by %s: %s." % (user.name, "PO %s" % po if how == "po" else "quotation accepted (%s)" % (form.get("via") or "email")))
    return RedirectResponse("/orders/%s/payments" % ref, status_code=303)


@router.post("/orders/{ref}/order/change")
def ask_change(ref: str, text: str = Form(""), user=User):
    o = load(ref)
    return _ask(o, " ".join(text.split()), "encore", user.name, "/orders/%s/payments" % ref)


@router.post("/orders/{ref}/order/change/{cid}/{answer}")
def answer_change(ref: str, cid: int, answer: str, user=User):
    o = load(ref)
    return _answer(o, cid, answer, "encore", user.name, "/orders/%s/payments" % ref)


def _ask(o, text, side, who, back):
    st = state(o)
    if not st["locked"]:
        raise HTTPException(400, "The order is not confirmed yet: change the order itself")
    if not text:
        raise HTTPException(400, "Write what should change and why")
    if st["open_change"]:
        raise HTTPException(400, "A change is already waiting for an answer")
    with db.Session() as s:
        s.add(db.OrderChange(order_id=o.id, side=side, by=who[:200], text=text[:2000]))
        s.commit()
    _log(o, "Change to the order asked by %s: %s" % (who, text[:300]))
    return RedirectResponse(back, status_code=303)


def _answer(o, cid, answer, side, who, back):
    if answer not in ("accept", "decline"):
        raise HTTPException(404)
    with db.Session() as s:
        c = s.get(db.OrderChange, cid)
        if c is None or c.order_id != o.id:
            raise HTTPException(404)
        if c.status != "asked":
            raise HTTPException(400, "This change is already answered")
        if c.side == side:
            raise HTTPException(403, "The other side answers a change")
        c.status, c.answered_by = "accepted" if answer == "accept" else "declined", who[:200]
        s.commit()
        text = c.text
    _log(o, "Change to the order %s by %s: %s" % ("accepted" if answer == "accept" else "declined", who, text[:300]))
    return RedirectResponse(back, status_code=303)


# ---- the portal --------------------------------------------------------------------------------------------------------------

from .portal import current, _access, page as portal_page, _tell_staff   # noqa: E402


@router.get("/portal/orders/{ref}/order", response_class=HTMLResponse)
def portal_order(request: Request, ref: str, msg: str = ""):
    email = current(request)
    o, a = _access(email, ref)
    o = load(ref)
    return portal_page(request, "order.html", email, o=o, a=a, st=state(o), money=money(o), tab="orders", ptab="order", msg=msg)


@router.post("/portal/orders/{ref}/order")
async def portal_confirm(request: Request, ref: str):
    email = current(request)
    o, a = _access(email, ref)
    o = load(ref)
    form = await request.form()
    st = state(o)
    back = "/portal/orders/%s/order?msg=%s"
    if not a.can_approve:
        raise HTTPException(403, "The order is confirmed by the person your company named to us")
    if not st["approved_all"]:
        return RedirectResponse(back % (ref, "You can confirm the order once you have approved every drawing"), status_code=303)
    if st["locked"] or st["waiting"]:
        return RedirectResponse(back % (ref, "The order is already sent"), status_code=303)
    how = form.get("how") or "po"
    if how == "po":
        po = (form.get("po_number") or "").strip()
        up = form.get("file")
        data = await up.read() if up is not None and getattr(up, "filename", "") else b""
        if not po or not data:
            return RedirectResponse(back % (ref, "Add the PO number and the PO file"), status_code=303)
        path, name = _save(o, up, data, "po"), up.filename[:200]
    else:
        if form.get("agree") != "1":
            return RedirectResponse(back % (ref, "Tick the box to accept the quotation"), status_code=303)
        po, path, name = "", "", ""
    with db.Session() as s:
        s.add(db.OrderConfirm(order_id=o.id, how="po" if how == "po" else "accept", po_number=po[:120], file=path, file_name=name,
                              side="client", by=(a.name or email)[:200]))
        s.commit()
    _log(o, "Order confirmed on the portal by %s (%s): %s. Waiting for Encore to accept it." % (a.name or email, email, "PO %s" % po if po else "quotation accepted as it is"))
    _tell_staff(o, "Order confirmed by the client: %s · %s" % (o.source_ref, o.client.name), "%s confirmed the order on the portal: %s." % (a.name or email, "PO %s" % po if po else "quotation accepted"))
    return RedirectResponse("/portal/orders/%s/order" % ref, status_code=303)


@router.post("/portal/orders/{ref}/order/change")
def portal_change(request: Request, ref: str, text: str = Form("")):
    email = current(request)
    o, a = _access(email, ref)
    return _ask(load(ref), " ".join(text.split()), "client", a.name or email, "/portal/orders/%s/order" % ref)


@router.post("/portal/orders/{ref}/order/change/{cid}/{answer}")
def portal_answer(request: Request, ref: str, cid: int, answer: str):
    email = current(request)
    o, a = _access(email, ref)
    return _answer(load(ref), cid, answer, "client", a.name or email, "/portal/orders/%s/order" % ref)
