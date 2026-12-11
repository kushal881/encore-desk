"""v6 N10 (desk #266): the enquiry's quotation, made from its approved costing.

- Rates per line = factory cost each with margin and discount scope; installation and delivery at cost (costing rules).
- The quotation number stays; each new version sent to the client gets the next Ref (1, 2, 3...) and today's date.
  A draft not yet sent is simply made again.
- Not our scope lines are listed as exclusions; the client's terms we except are listed with our wording.
- Nothing goes to the client without the user confirming (Kushal 8-Dec-2026). The PDF goes by email from info@.
- The client's answer (accepted, or changes asked) is recorded by staff, or given by the client online (part 2): the email
  carries a personal link to /portal/quotation/<token> for that Ref only (signed, 60 days). Only the latest sent Ref can be
  answered, once; an older Ref shows which Ref replaced it. The answer goes on the staff bell until someone opens it."""
import datetime, os, re
from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from urllib.parse import quote
from . import db, engines, issuing
from itsdangerous import BadSignature, SignatureExpired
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
    up = costing_mod.up(r)
    items = []
    for x in c.lines:
        if not x.get("qty"):
            continue
        details = [d for d in (("Size : %s" % x["size"]) if x.get("size") else "", ("Area : %s" % x["area"]) if x.get("area") else "") if d]
        items.append(dict(name=x["text"], details=details, image=None, qty=float(x["qty"]), unit="Nos", rate=round((x.get("cost") or 0) * up, 2),
                          list_rate=round((x.get("cost") or 0) * up, 2), line_id=x.get("id")))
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
        from . import quoteedit
        data["items"] = quoteedit.carry(last.data if last is not None else None, data["items"])   # edits of the version before stay
        q.number, q.date, q.data, q.by, q.status = data["number"], data["date"], data, user.name[:120], "draft"
        s.flush()
        folder = os.path.join(engines.FILES, "enquiries", str(e.id), "Quotation")
        os.makedirs(folder, exist_ok=True)
        q.pdf = os.path.join(folder, "Encore Quotation - %s Ref %d - %s.pdf" % (data["number"], q.ref, re.sub(r'[<>:"/\\|?*]', "", e.client_name)))
        quotepdf.build(quoteedit.for_pdf(data), q.pdf)
        s.commit(); s.refresh(q); s.expunge(q)
    return q


def send(number, qid, to, user, base=""):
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
        from . import quoteedit
        if quoteedit.waiting(q.id):
            raise HTTPException(400, "A rate, discount or price change is waiting for Kushal or Sushil: it can be sent after they decide")
        link = "%s/portal/quotation/%s" % ((base or os.environ.get("DESK_URL", "")).rstrip("/"), token(q.id, to[0]))
        body = ("Dear %s,\n\nPlease find attached our quotation %s (Ref %d) for %s.\n\nYou can accept it, or tell us what to change, "
                "on this secure page:\n%s\n\nYou can also reply to this email.\n\n"
                "Regards,\n%s\nEncore Prime Furniture" % (e.contact or "Sir / Madam", q.number, q.ref, e.site or "your project", link, user.name))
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
        q.answer_by, q.answer_at, q.seen_at = user.name[:200], db.now(), db.now()
        s.commit()


@router.get("/enquiries/{number}/quotation", response_class=HTMLResponse)
def page(request: Request, number: str, error: str = "", done: str = "", user=User):
    _need(user)
    with db.Session() as s:
        e = _enq(s, number); s.expunge(e)
    rows = versions(e.id)
    online = [r for r in rows if r.answer_by.startswith("client:") and r.seen_at is None]
    if online:
        with db.Session() as s:
            for r in online:
                s.get(db.EnqQuote, r.id).seen_at = db.now()
            s.commit()
    try:
        approved_costing(number); lock = ""
    except HTTPException as x:
        lock = x.detail
    last = rows[-1] if rows else None
    form = (last.data or {}) if last else {}
    from . import quoteedit
    items = [quoteedit.norm(dict(it)) for it in ((last.data or {}).get("items", []) if last else [])]
    return T.TemplateResponse(request, "enqquote.html", ctx(user, e=e, rows=rows, last=last, lock=lock, form=form, error=error, done=done,
                                                             items=items, chatter=quoteedit.chatter(e.id), boss=quoteedit.is_boss(user),
                                                             n_waiting=quoteedit.waiting(last.id) if last else 0,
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
def send_post(request: Request, number: str, qid: int, to: str = Form(""), user=User):
    from . import portal
    try:
        q = send(number, qid, to, user, portal.base_url(request))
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


# ---- v6 N10 part 2: the client answers online -------------------------------------------------------------------------
LINK_DAYS = 60


def token(qid, email):
    from . import portal
    return portal._ser("enq-quote").dumps(dict(q=qid, e=(email or "").strip().lower()))


def _from_token(tok):
    """-> (EnqQuote, Enquiry, email, latest sent Ref of that enquiry) or HTTPException 404 with plain words."""
    from . import portal
    try:
        d = portal._ser("enq-quote").loads(tok, max_age=LINK_DAYS * 86400)
    except SignatureExpired:
        raise HTTPException(404, "This link has expired. Please ask your Encore sales person to send the quotation again.")
    except BadSignature:
        raise HTTPException(404, "This link is not valid.")
    with db.Session() as s:
        q = s.get(db.EnqQuote, int(d.get("q", 0)))
        if q is None or q.status == "draft":
            raise HTTPException(404, "This quotation is not available.")
        e = s.get(db.Enquiry, q.enquiry_id)
        latest = s.scalars(select(db.EnqQuote).where(db.EnqQuote.enquiry_id == q.enquiry_id, db.EnqQuote.status != "draft")
                           .order_by(db.EnqQuote.ref.desc())).first()
        s.expunge_all()
    return q, e, d.get("e", ""), latest


def _client_page(request, q, e, email, latest, done="", error=""):
    t = quotepdf.totals(q.data) if q.data else dict(untaxed=0, gst=0, total=0)
    return T.TemplateResponse(request, "portal/quotation.html", dict(email="", client=e.client_name, q=q, e=e, who=email, t=t,
                              items=(q.data or {}).get("items", []), replaced=latest.ref if latest and latest.id != q.id else 0,
                              open=q.status == "sent" and latest is not None and latest.id == q.id, done=done, error=error,
                              tok=request.path_params["tok"]))


@router.get("/portal/quotation/{tok}", response_class=HTMLResponse)
def client_view(request: Request, tok: str, done: str = "", error: str = ""):
    q, e, email, latest = _from_token(tok)
    return _client_page(request, q, e, email, latest, done, error)


@router.get("/portal/quotation/{tok}/pdf")
def client_pdf(request: Request, tok: str):
    q, e, email, latest = _from_token(tok)
    from . import storage
    return storage.serve(request, q.pdf, os.path.basename(q.pdf), who="client " + email)


@router.post("/portal/quotation/{tok}/answer")
def client_answer(request: Request, tok: str, what: str = Form(""), name: str = Form(""), note: str = Form(""), agree: str = Form("")):
    q, e, email, latest = _from_token(tok)
    name = " ".join((name or "").split())[:120]
    note = (note or "").strip()[:2000]
    back = lambda **k: RedirectResponse("/portal/quotation/%s?%s" % (tok, "&".join("%s=%s" % (a, quote(b)) for a, b in k.items())), status_code=303)
    if not (q.status == "sent" and latest is not None and latest.id == q.id):
        return back(error="This quotation can no longer be answered here.")
    if what not in ("accepted", "changes"):
        return back(error="Choose Accept or Ask for changes.")
    if not name:
        return back(error="Please write your name.")
    if what == "accepted" and not agree:
        return back(error="Please tick the box to accept the quotation.")
    if what == "changes" and not note:
        return back(error="Please write what you would like changed.")
    with db.Session() as s:
        x = s.get(db.EnqQuote, q.id)
        if x.status != "sent":                                        # answered in the meantime (another tab, or staff)
            return back(error="This quotation was already answered.")
        x.status = what
        x.answer = ("Accepted online" if what == "accepted" else note) + (" (%s)" % note if what == "accepted" and note else "")
        x.answer_by, x.answer_at, x.seen_at = ("client: %s <%s>" % (name, email))[:200], db.now(), None
        s.commit()
    return back(done="Thank you. Your acceptance has been sent to Encore." if what == "accepted" else "Thank you. Encore will send you a revised quotation.")
