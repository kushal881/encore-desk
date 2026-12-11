"""v6 (Kushal 11-Dec-2026): quick edits on a quotation draft, and the quotation's chatter.

- Staff change a line's quantity, description and picture themselves; each change is logged in the chatter with Undo.
- A rate below the list price, every discount, and a change of a product's list price wait for Kushal or Sushil (Approve /
  Reject in the chatter, and on their bell). Kushal and Sushil make these changes directly; they are logged the same way.
- A draft with a change still waiting cannot be sent. The PDF is made again after every change.
- A new Ref (or making the draft again) keeps the edits of the version before it, line by line.
Prices: list price = the rate from the approved costing (factory x 1.3 x 1.2); a line's rate = its rate less its discount."""
import copy, datetime, os, re
from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from urllib.parse import quote
from . import db, engines, quotepdf
from .app import User

router = APIRouter()
NEEDS_APPROVAL = ("rate", "discount", "price")
LABEL = dict(qty="Quantity", text="Description", picture="Picture", rate="Rate", discount="Discount", price="List price", note="Note")
PIC_TYPES = (".jpg", ".jpeg", ".png")


def is_boss(user):
    from .auth import level
    return level(user) in ("admin", "admin2")


def _need(user):
    if user.role == "production":
        raise HTTPException(403, "Quotations are not open to production")


def norm(it):
    """An item with the edit fields filled in (old data: rate = list rate, no discount)."""
    it.setdefault("list_rate", it.get("rate", 0))
    it.setdefault("base_rate", it.get("rate", 0))
    it.setdefault("disc", 0)
    it["rate"] = round(float(it["base_rate"]) * (1 - float(it["disc"] or 0) / 100), 2)
    return it


def for_pdf(data):
    """The data the PDF is made from: a discounted line says so under its name."""
    d = copy.deepcopy(data)
    for it in d.get("items", []):
        norm(it)
        if it.get("disc"):
            it["details"] = list(it.get("details") or []) + ["Discount %g%% on Rs %s" % (it["disc"], "{:,.2f}".format(float(it["base_rate"])))]
    return d


def value(it, kind):
    norm(it)
    return dict(qty=lambda: {"qty": it["qty"]}, text=lambda: {"name": it["name"], "details": list(it.get("details") or [])},
                picture=lambda: {"image": it.get("image")}, rate=lambda: {"base_rate": it["base_rate"]},
                discount=lambda: {"disc": it["disc"]}, price=lambda: {"list_rate": it["list_rate"], "base_rate": it["base_rate"]})[kind]()


def put(it, kind, v):
    it.update(v or {})
    if kind == "price":
        it["price_set"] = True
    norm(it)


def describe(e):
    """One line of plain words for the chatter."""
    if e.kind == "note":
        return e.note
    n = "Product %d" % (e.item + 1) if e.item >= 0 else "All products"
    o, w = e.old or {}, e.new or {}
    if e.kind == "qty":
        return "%s quantity %g → %g" % (n, o.get("qty", 0), w.get("qty", 0))
    if e.kind == "text":
        return "%s description: %s" % (n, w.get("name", ""))
    if e.kind == "picture":
        return "%s picture %s" % (n, "changed" if o.get("image") else "added")
    if e.kind == "rate":
        return "%s rate Rs %s → Rs %s" % (n, "{:,.2f}".format(o.get("base_rate", 0)), "{:,.2f}".format(w.get("base_rate", 0)))
    if e.kind == "discount":
        return "%s discount %g%% → %g%%" % (n, o.get("disc", 0), w.get("disc", 0))
    if e.kind == "price":
        return "%s list price Rs %s → Rs %s" % (n, "{:,.2f}".format(o.get("list_rate", 0)), "{:,.2f}".format(w.get("list_rate", 0)))
    return e.kind


def _draft(s, qid):
    q = s.get(db.EnqQuote, qid)
    if q is None:
        raise HTTPException(404, "This quotation is not there")
    if q.status != "draft":
        raise HTTPException(400, "Only a draft that is not sent yet can be changed. Make the next Ref to change it")
    return q


def _rebuild(s, q):
    data = copy.deepcopy(q.data or {})
    for it in data.get("items", []):
        norm(it)
    q.data = data
    if q.pdf:
        os.makedirs(os.path.dirname(q.pdf), exist_ok=True)
        quotepdf.build(for_pdf(data), q.pdf)


def change(qid, item, kind, new, user, note=""):
    """Makes one change, or asks for approval when it needs one. -> the QuoteEdit."""
    _need(user)
    if kind not in LABEL or kind == "note":
        raise HTTPException(400, "Unknown change")
    with db.Session() as s:
        q = _draft(s, qid)
        items = (q.data or {}).get("items", [])
        if not 0 <= item < len(items):
            raise HTTPException(400, "This product is not on the quotation")
        it = norm(copy.deepcopy(items[item]))
        old = value(it, kind)
        if kind == "qty":
            if not new.get("qty") or new["qty"] <= 0:
                raise HTTPException(400, "Enter a quantity above zero")
        elif kind == "text":
            if not new.get("name", "").strip():
                raise HTTPException(400, "The description needs a first line (the product name)")
        elif kind == "rate":
            if new["base_rate"] <= 0:
                raise HTTPException(400, "Enter a rate above zero")
        elif kind == "discount":
            if not 0 <= new["disc"] < 100:
                raise HTTPException(400, "A discount is from 0 to 99 %")
        elif kind == "price":
            if new["list_rate"] <= 0:
                raise HTTPException(400, "Enter a list price above zero")
            new = dict(list_rate=new["list_rate"], base_rate=new["list_rate"])
        if old == new:
            raise HTTPException(400, "Nothing changed")
        wait = not is_boss(user) and (kind == "price" or (kind == "discount" and new["disc"] > 0)
                                      or (kind == "rate" and new["base_rate"] < it["list_rate"]))
        e = db.QuoteEdit(quote_id=q.id, kind=kind, item=item, old=old, new=new, note=(note or "").strip()[:1000],
                         status="waiting" if wait else "done", by=user.name[:120])
        s.add(e)
        if not wait:
            data = copy.deepcopy(q.data); put(data["items"][item], kind, new); q.data = data
            _rebuild(s, q)
        s.commit(); s.refresh(e); s.expunge(e)
    return e


def add_note(qid, text, user):
    _need(user)
    text = (text or "").strip()
    if not text:
        raise HTTPException(400, "Write the note")
    with db.Session() as s:
        if s.get(db.EnqQuote, qid) is None:
            raise HTTPException(404, "This quotation is not there")
        s.add(db.QuoteEdit(quote_id=qid, kind="note", note=text[:2000], by=user.name[:120])); s.commit()


def decide(eid, what, user):
    """Kushal or Sushil approve or reject a waiting change; the person who asked may withdraw it."""
    _need(user)
    with db.Session() as s:
        e = s.get(db.QuoteEdit, eid)
        if e is None or e.status != "waiting":
            raise HTTPException(400, "This change is not waiting any more")
        if what == "withdraw":
            if e.by != user.name and not is_boss(user):
                raise HTTPException(403, "Only the person who asked can withdraw it")
            e.status = "withdrawn"
        elif what in ("approve", "reject"):
            if not is_boss(user):
                raise HTTPException(403, "Only Kushal or Sushil approve rates, discounts and prices")
            if what == "approve":
                q = _draft(s, e.quote_id)
                data = copy.deepcopy(q.data)
                if not 0 <= e.item < len(data.get("items", [])):
                    raise HTTPException(400, "This product is not on the quotation any more")
                put(data["items"][e.item], e.kind, e.new); q.data = data
                _rebuild(s, q)
            e.status = "approved" if what == "approve" else "rejected"
        else:
            raise HTTPException(400, "Choose approve, reject or withdraw")
        e.decided_by, e.decided_at = user.name[:120], db.now()
        s.commit()


def undo(eid, user):
    """Puts a change back as it was, while the draft still shows that change. A rate, discount or price change that
    needed approval can be undone by anyone: going back to the list price needs no approval."""
    _need(user)
    with db.Session() as s:
        e = s.get(db.QuoteEdit, eid)
        if e is None or e.status not in ("done", "approved") or e.kind == "note":
            raise HTTPException(400, "This change cannot be undone")
        q = _draft(s, e.quote_id)
        data = copy.deepcopy(q.data)
        items = data.get("items", [])
        if not 0 <= e.item < len(items):
            raise HTTPException(400, "This product is not on the quotation any more")
        if value(copy.deepcopy(items[e.item]), e.kind) != (e.new or {}):
            raise HTTPException(400, "This was changed again after; undo the later change first")
        old = e.old or {}
        if e.kind in NEEDS_APPROVAL and not is_boss(user):
            it = norm(copy.deepcopy(items[e.item]))
            if (e.kind == "discount" and old.get("disc", 0) > 0) or (e.kind == "rate" and old.get("base_rate", 0) < it["list_rate"]) or e.kind == "price":
                raise HTTPException(403, "Ask Kushal or Sushil: going back to this needs their approval")
        put(items[e.item], e.kind, old)
        if e.kind == "price":
            items[e.item].pop("price_set", None)
        q.data = data
        _rebuild(s, q)
        e.status = "undone"
        s.add(db.QuoteEdit(quote_id=q.id, kind="note", note="Undid: %s" % describe(e), by=user.name[:120]))
        s.commit()


def waiting(qid):
    with db.Session() as s:
        return s.query(db.QuoteEdit).filter_by(quote_id=qid, status="waiting").count()


def chatter(enquiry_id):
    """Every edit and note on the enquiry's quotations, newest first: [(edit, Ref, words)]."""
    with db.Session() as s:
        qs = {q.id: q.ref for q in s.scalars(select(db.EnqQuote).where(db.EnqQuote.enquiry_id == enquiry_id))}
        rows = list(s.scalars(select(db.QuoteEdit).where(db.QuoteEdit.quote_id.in_(qs or [0])).order_by(db.QuoteEdit.id.desc())))
        s.expunge_all()
    return [(e, qs.get(e.quote_id), describe(e)) for e in rows]


def carry(prev, items):
    """A new Ref keeps the edits of the version before, matched by BOQ line: description, picture, quantity, discount;
    an approved list price; a rate that was changed from the list price."""
    old = {it.get("line_id"): norm(copy.deepcopy(it)) for it in (prev or {}).get("items", []) if it.get("line_id")}
    for it in items:
        p = old.get(it.get("line_id"))
        norm(it)
        if not p:
            continue
        for k in ("name", "details", "image", "qty", "disc"):
            if k in p:
                it[k] = p[k]
        if p.get("price_set"):
            it["list_rate"], it["price_set"] = p["list_rate"], True
            it["base_rate"] = p["base_rate"]
        elif abs(float(p["base_rate"]) - float(p["list_rate"])) > 0.005:
            it["base_rate"] = p["base_rate"]
        norm(it)
    return items


# ---- pages ------------------------------------------------------------------------------------------------------------
def _num(v, what):
    try:
        return float(str(v).replace(",", "").replace("%", "").strip())
    except ValueError:
        raise HTTPException(400, "Enter the %s as a number" % what)


def _back(number, **k):
    return RedirectResponse("/enquiries/%s/quotation?%s#chatter" % (number, "&".join("%s=%s" % (a, quote(b)) for a, b in k.items())), status_code=303)


@router.post("/enquiries/{number}/quotation/{qid}/line/{i}")
async def line_post(number: str, qid: int, i: int, qty: str = Form(""), text: str = Form(""), rate: str = Form(""), disc: str = Form(""),
                    price: str = Form(""), note: str = Form(""), picture: UploadFile = File(None), user=User):
    """One product's row on the draft: every field that changed becomes its own logged change."""
    _need(user)
    done, asked = [], []
    try:
        with db.Session() as s:
            q = _draft(s, qid)
            items = q.data.get("items", [])
            if not 0 <= i < len(items):
                raise HTTPException(400, "This product is not on the quotation")
            it = norm(copy.deepcopy(items[i]))
            folder = os.path.join(os.path.dirname(q.pdf or os.path.join(engines.FILES, "enquiries", str(q.enquiry_id), "Quotation", "x")), "pictures")
        todo = []
        if qty.strip() and _num(qty, "quantity") != float(it["qty"]):
            todo.append(("qty", dict(qty=_num(qty, "quantity"))))
        if text.strip():
            ls = [x.strip() for x in text.splitlines() if x.strip()]
            nt = dict(name=ls[0], details=ls[1:])
            if nt != dict(name=it["name"], details=list(it.get("details") or [])):
                todo.append(("text", nt))
        if price.strip() and abs(_num(price, "list price") - float(it["list_rate"])) > 0.005:
            todo.append(("price", dict(list_rate=_num(price, "list price"))))
        elif rate.strip() and abs(_num(rate, "rate") - float(it["base_rate"])) > 0.005:
            todo.append(("rate", dict(base_rate=_num(rate, "rate"))))
        if disc.strip() and abs(_num(disc, "discount") - float(it["disc"] or 0)) > 0.005:
            todo.append(("discount", dict(disc=_num(disc, "discount"))))
        if picture is not None and picture.filename:
            ext = os.path.splitext(picture.filename)[1].lower()
            if ext not in PIC_TYPES:
                raise HTTPException(400, "The picture must be a JPG or PNG")
            body = await picture.read()
            if not body or len(body) > 8 * 1024 * 1024:
                raise HTTPException(400, "The picture must be under 8 MB")
            os.makedirs(folder, exist_ok=True)
            path = os.path.join(folder, "product%d-%s%s" % (i + 1, datetime.datetime.now().strftime("%Y%m%d%H%M%S"), ext))
            open(path, "wb").write(body)
            todo.append(("picture", dict(image=path)))
        if not todo:
            raise HTTPException(400, "Nothing changed")
        for kind, new in todo:
            e = change(qid, i, kind, new, user, note)
            (asked if e.status == "waiting" else done).append(LABEL[kind].lower())
    except HTTPException as x:
        if x.status_code == 404:
            raise
        msg = ("Saved: %s. " % ", ".join(done) if done else "") + x.detail
        return _back(number, error=msg)
    msg = []
    if done:
        msg.append("Product %d: %s changed" % (i + 1, ", ".join(done)))
    if asked:
        msg.append("Product %d: %s sent to Kushal / Sushil for approval" % (i + 1, ", ".join(asked)))
    return _back(number, done=". ".join(msg))


@router.post("/enquiries/{number}/quotation/{qid}/note")
def note_post(number: str, qid: int, text: str = Form(""), user=User):
    try:
        add_note(qid, text, user)
    except HTTPException as x:
        if x.status_code == 404:
            raise
        return _back(number, error=x.detail)
    return _back(number, done="Note added")


@router.post("/enquiries/{number}/quotation/edits/{eid}/{what}")
def decide_post(number: str, eid: int, what: str, user=User):
    try:
        if what == "undo":
            undo(eid, user)
        else:
            decide(eid, what, user)
    except HTTPException as x:
        if x.status_code == 404:
            raise
        return _back(number, error=x.detail)
    return _back(number, done={"undo": "Undone", "approve": "Approved", "reject": "Rejected", "withdraw": "Withdrawn"}.get(what, "Done"))


@router.get("/enquiries/quotations/{qid}/picture/{i}")
def picture(request: Request, qid: int, i: int, user=User):
    _need(user)
    with db.Session() as s:
        q = s.get(db.EnqQuote, qid)
        items = (q.data or {}).get("items", []) if q else []
        if not 0 <= i < len(items) or not items[i].get("image"):
            raise HTTPException(404, "No picture")
        path = items[i]["image"]
    from . import storage
    return storage.serve(request, path, os.path.basename(path), who=user.name)
