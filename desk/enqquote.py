"""v6 N10 (desk #266): the enquiry's quotation, made from its approved costing.

- Rates per line = factory cost each with margin and discount scope; installation and delivery at cost (costing rules).
- The quotation number stays; each new version sent to the client gets the next Ref (1, 2, 3...) and today's date.
  A draft not yet sent is simply made again.
- Not our scope lines are listed as exclusions; the client's terms we except are listed with our wording.
- Nothing goes to the client without the user confirming (Kushal 8-Dec-2026). The PDF goes by email from info@.
- The client's answer (accepted, or changes asked) is recorded; the portal answer comes with the next part."""
import datetime, os, re
from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from urllib.parse import quote
from . import db, engines, issuing
from .app import T, User, ctx
from . import costing as costing_mod
from . import quotepdf

router = APIRouter()
HARYANA = re.compile(r"\b(haryana|gurgaon|gurugram|manesar|faridabad|sonipat|panipat|rohtak|karnal|ambala|hisar|rewari|bahadurgarh)\b", re.I)


def _need(user):
    if user.role == "production":
        raise HTTPException(403, "Quotations are not open to production")


def _enq(s, number):
    e = s.scalar(select(db.Enquiry).where(db.Enquiry.number == number))
    if e is None:
        raise HTTPException(404, "Enquiry %s was not found" % number)
    return e


def intra_state(gstin, site):
    """CGST + SGST when the client is in Haryana (GSTIN starting 06, or a Haryana place in the address), else IGST."""
    if (gstin or "").strip():
        return gstin.strip().startswith("06")
    return bool(HARYANA.search(site or ""))


def versions(enquiry_id):
    with db.Session() as s:
        rows = list(s.scalars(select(db.EnqQuote).where(db.EnqQuote.enquiry_id == enquiry_id).order_by(db.EnqQuote.id)))
        s.expunge_all()
    return rows


def approved_costing(number):
    """The approved costing of the latest BOQ, or raises HTTPException(400) saying why the quotation can't be made."""
    sh = costing_mod.sheet(number)
    c = sh["latest"]
    if c is None or c.status != "approved" or not sh["current"]:
        raise HTTPException(400, "Approve the costing of the latest BOQ first")
    return sh, c


def data_for(number, form, user):
    sh, c = approved_costing(number)
    e = sh["e"]
    r = c.rates
    up = 1 + (r.get("margin_pct", 30) + r.get("discount_pct", 20)) / 100
    items = []
    for x in c.lines:
        if not x.get("qty"):
            continue
        details = [d for d in (("Size : %s" % x["size"]) if x.get("size") else "", ("Area : %s" % x["area"]) if x.get("area") else "") if d]
        items.append(dict(name=x["text"], details=details, image=None, qty=float(x["qty"]), unit="Nos", rate=round((x.get("cost") or 0) * up, 2)))
    with db.Session() as s:
        ex = [l.text for l in s.scalars(select(db.ReqLine).where(db.ReqLine.enquiry_id == e.id)) if not l.removed_at and l.kind == "item" and l.tag == "scope"]
        terms = [(l.text, l.note) for l in s.scalars(select(db.ReqLine).where(db.ReqLine.enquiry_id == e.id)) if not l.removed_at and l.kind == "term" and l.tag == "except"]
    lines = [x.strip() for x in (form.get("address") or e.site or "").splitlines() if x.strip()]
    gstin = (form.get("gstin") or "").strip().upper()
    client = dict(name=(form.get("client") or e.client_name).strip(), lines=lines, phone=(form.get("phone") or e.phone).strip(),
                  email=(form.get("email") or e.email).strip(), gstin=gstin)
    return dict(number=form["number"], date=datetime.date.today().strftime("%d/%m/%Y"), sales_person=e.by or user.name, reference="",
                client=client, invoice=client, shipping=client, gst_rate=0.18, intra_state=intra_state(gstin, " ".join(lines)),
                items=items, installation=sh["totals"].get("install", 0), delivery=sh["totals"].get("delivery", 0),
                exclusions=ex, term_exceptions=terms)


def make(number, form, user):
    """Makes the PDF as a draft of the next Ref (or remakes the unsent draft). -> the EnqQuote."""
    _need(user)
    if not (form.get("number") or "").strip():
        raise HTTPException(400, "Enter the quotation number")
    data = data_for(number, form, user)
    with db.Session() as s:
        e = _enq(s, number)
        rows = list(s.scalars(select(db.EnqQuote).where(db.EnqQuote.enquiry_id == e.id).order_by(db.EnqQuote.id)))
        last = rows[-1] if rows else None
        if last is not None and last.number and last.number != data["number"].strip():
            raise HTTPException(400, "This enquiry's quotation number is %s; it stays the same in every revision" % last.number)
        if last is not None and last.status == "draft":
            q = last
        else:
            q = db.EnqQuote(enquiry_id=e.id, ref=(last.ref + 1) if last else 1)
            s.add(q)
        data["number"] = data["number"].strip()
        data["reference"] = str(q.ref)
        q.number, q.date, q.data, q.by, q.status = data["number"], data["date"], data, user.name[:120], "draft"
        s.flush()
        folder = os.path.join(engines.FILES, "enquiries", str(e.id), "Quotation")
        os.makedirs(folder, exist_ok=True)
        q.pdf = os.path.join(folder, "Encore Quotation - %s Ref %d - %s.pdf" % (data["number"], q.ref, re.sub(r'[<>:"/\\|?*]', "", e.client_name)))
        quotepdf.build(data, q.pdf)
        s.commit(); s.refresh(q); s.expunge(q)
    return q


def send(number, qid, to, user):
    """Emails the draft to the client after the user confirmed. -> the EnqQuote."""
    _need(user)
    to = [x.strip() for x in re.split(r"[,; ]+", to or "") if x.strip()]
    if not to or not all(re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", x) for x in to):
        raise HTTPException(400, "Enter the client's email address")
    with db.Session() as s:
        e = _enq(s, number)
        q = s.get(db.EnqQuote, qid)
        if q is None or q.enquiry_id != e.id or q.status != "draft":
            raise HTTPException(400, "Only the latest draft can be sent")
        body = ("Dear %s,\n\nPlease find attached our quotation %s (Ref %d) for %s.\n\nFor any change, reply to this email.\n\n"
                "Regards,\n%s\nEncore Prime Furniture" % (e.contact or "Sir / Madam", q.number, q.ref, e.site or "your project", user.name))
        try:
            issuing.send(to, [], "Quotation %s Ref %d - Encore Prime Furniture" % (q.number, q.ref), body, q.pdf, os.path.basename(q.pdf))
        except RuntimeError as x:
            raise HTTPException(400, str(x))
        q.status, q.sent_to = "sent", ", ".join(to)
        e.status = "quoted"
        s.commit(); s.refresh(q); s.expunge(q)
    return q


def answer(number, qid, what, note, user):
    _need(user)
    if what not in ("accepted", "changes"):
        raise HTTPException(400, "Choose accepted or changes")
    if what == "changes" and not (note or "").strip():
        raise HTTPException(400, "Write what the client asked to change")
    with db.Session() as s:
        e = _enq(s, number)
        q = s.get(db.EnqQuote, qid)
        if q is None or q.enquiry_id != e.id or q.status != "sent":
            raise HTTPException(400, "Only a sent quotation can be answered")
        q.status, q.answer = what, ("%s (recorded by %s)" % ((note or "").strip() or "Accepted", user.name))[:2000]
        s.commit()


@router.get("/enquiries/{number}/quotation", response_class=HTMLResponse)
def page(request: Request, number: str, error: str = "", done: str = "", user=User):
    _need(user)
    with db.Session() as s:
        e = _enq(s, number); s.expunge(e)
    rows = versions(e.id)
    try:
        approved_costing(number); lock = ""
    except HTTPException as x:
        lock = x.detail
    last = rows[-1] if rows else None
    form = (last.data or {}) if last else {}
    return T.TemplateResponse(request, "enqquote.html", ctx(user, e=e, rows=rows, last=last, lock=lock, form=form, error=error, done=done,
                                                             totals={r.id: quotepdf.totals(r.data) for r in rows if r.data}, nav="new"))


@router.post("/enquiries/{number}/quotation/make")
def make_post(number: str, qnumber: str = Form(""), client: str = Form(""), address: str = Form(""), phone: str = Form(""), email: str = Form(""),
              gstin: str = Form(""), user=User):
    try:
        q = make(number, dict(number=qnumber, client=client, address=address, phone=phone, email=email, gstin=gstin), user)
    except HTTPException as x:
        if x.status_code in (403, 404):
            raise
        return RedirectResponse("/enquiries/%s/quotation?error=%s" % (number, quote(x.detail)), status_code=303)
    return RedirectResponse("/enquiries/%s/quotation?done=%s" % (number, quote("Ref %d made: check it, then send" % q.ref)), status_code=303)


@router.get("/enquiries/quotations/{qid}.pdf")
def pdf(request: Request, qid: int, user=User):
    _need(user)
    with db.Session() as s:
        q = s.get(db.EnqQuote, qid)
        if q is None or not q.pdf:
            raise HTTPException(404, "No PDF")
        path = q.pdf
    from . import storage
    return storage.serve(request, path, os.path.basename(path), who=user.name)


@router.post("/enquiries/{number}/quotation/{qid}/send")
def send_post(number: str, qid: int, to: str = Form(""), user=User):
    try:
        q = send(number, qid, to, user)
    except HTTPException as x:
        if x.status_code in (403, 404):
            raise
        return RedirectResponse("/enquiries/%s/quotation?error=%s" % (number, quote(x.detail)), status_code=303)
    return RedirectResponse("/enquiries/%s/quotation?done=%s" % (number, quote("Ref %d sent to %s" % (q.ref, q.sent_to))), status_code=303)


@router.post("/enquiries/{number}/quotation/{qid}/answer")
def answer_post(number: str, qid: int, what: str = Form(""), note: str = Form(""), user=User):
    try:
        answer(number, qid, what, note, user)
    except HTTPException as x:
        if x.status_code in (403, 404):
            raise
        return RedirectResponse("/enquiries/%s/quotation?error=%s" % (number, quote(x.detail)), status_code=303)
    return RedirectResponse("/enquiries/%s/quotation?done=Recorded" % number, status_code=303)
