"""v6 N1 (desk #257, ERP master plan phase 1, Kushal 9-Dec-2026): New enquiry.

An enquiry starts before any Odoo quotation exists, from whatever the client sent: CAD plans, PDFs, their own BOQ in Excel,
sketches, requirement photos, site measurements. This screen only keeps the enquiry and its files; reading the files into
the Requirement List comes with N2-N5, and the Odoo lead with N7.

- Number ENQ-<year>-<0001>, counted per year.
- The client is linked to the desk's client copy when the name matches one; otherwise it is kept on the enquiry only.
- Files are kept exactly as received: on disk under enquiries/<id>/Inputs/, and in the bucket under
  Enquiries/<number> <client>/Inputs/. A removed file is only marked removed.
- Everyone except production may open and add enquiries.
Routes are kept here, apart from app.py; app.py includes this router at its end."""
import datetime, os, re
from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from . import db, engines, storage
from .app import T, User, ctx
from .references import kind_of, MAX_MB
from . import boqread, cadread, pageread
from .reqlist import auto_tag

router = APIRouter()

KINDS = (("office", "Office layout", "A floor plan to furnish: layout, then product drawings"),
         ("boq", "BOQ or tender", "The client's own list of items, often with pictures and terms"),
         ("custom", "Custom one-off", "A kitchen, wardrobe or special piece from a sketch or site sizes"),
         ("oem", "OEM costing", "Someone else's product to cost and make in quantity"),
         ("trading", "Trading", "Bought and resold, such as cable trays: no drawings"))
KIND_NAMES = {k: n for k, n, _ in KINDS}
STATUS_NAMES = {"new": "New", "list": "BOQ read", "confirmed": "BOQ confirmed", "changed": "BOQ changed, confirm again", "costed": "Costing approved", "quoted": "Quotation sent"}
# v6 N11 (#267): the steps every enquiry runs through, and the ones each type of job skips
STEPS = ("Files", "BOQ", "Layout", "Drawings", "Costing", "Quotation", "Sent")
SKIP = {"office": (), "boq": ("Layout",), "custom": ("Layout",), "oem": ("Layout", "Drawings"), "trading": ("Layout", "Drawings")}
REACHED = {"new": 0, "list": 1, "changed": 1, "confirmed": 2, "costed": 5, "quoted": 6}


def steps(e, has_files=True):
    """-> [(step, state)] for the enquiry's type: state is done, now or todo. A confirmed BOQ moves on to the first step
    the type doesn't skip."""
    names = [x for x in STEPS if x not in SKIP.get(e.kind, ())]
    at = REACHED.get(e.status, 0)
    if e.status == "new" and has_files:
        at = 0
    now = STEPS[at]
    while now not in names:
        at += 1
        now = STEPS[at]
    i = names.index(now)
    return [(n, "done" if k < i else "now" if k == i else "todo") for k, n in enumerate(names)]
FILE_TYPES = "photos (jpg, png, heic), PDF, DXF / DWG drawings and Excel sheets"


def may_use(user):
    return user.role != "production"


def _need(user):
    if not may_use(user):
        raise HTTPException(403, "Enquiries are not open to production")


def clean(v, n=200):
    return " ".join((v or "").split())[:n]


def next_number(s, when=None):
    """ENQ-2026-0001, counted per year."""
    year = (when or datetime.date.today()).year
    prefix = "ENQ-%d-" % year
    last = [e.number for e in s.scalars(select(db.Enquiry).where(db.Enquiry.number.like(prefix + "%")))]
    n = max((int(x[len(prefix):]) for x in last if x[len(prefix):].isdigit()), default=0)
    return "%s%04d" % (prefix, n + 1)


def folder_key(e):
    """The enquiry's folder in the bucket: Enquiries/ENQ-2026-0001 Client name."""
    return "Enquiries/%s %s" % (e.number, storage.safe(e.client_name or "client"))


def add_file(enquiry_id, name, data, note, by):
    """Keeps one client file as received. -> the EnquiryFile, or raises HTTPException with the reason in plain words."""
    name = os.path.basename(name or "")
    kind = kind_of(name)
    if not kind:
        raise HTTPException(400, "“%s” cannot be kept. Use %s." % (name or "This file", FILE_TYPES))
    if not data:
        raise HTTPException(400, "“%s” is empty" % name)
    if len(data) > MAX_MB * 1024 * 1024:
        raise HTTPException(400, "“%s” is larger than %d MB" % (name, MAX_MB))
    safe = re.sub(r"[^\w.\-]+", "_", name)[-80:]
    with db.Session() as s:
        e = s.get(db.Enquiry, enquiry_id)
        f = db.EnquiryFile(enquiry_id=enquiry_id, name=name[:200], kind=kind, size=len(data), note=clean(note, 500), by=by[:120])
        s.add(f); s.flush()
        f.path = os.path.join(engines.FILES, "enquiries", str(enquiry_id), "Inputs", "%d-%s" % (f.id, safe))
        os.makedirs(os.path.dirname(f.path), exist_ok=True)
        with open(f.path, "wb") as out:
            out.write(data)
        key = "%s/Inputs/%d-%s" % (folder_key(e), f.id, storage.safe(name))
        s.commit()
        s.refresh(f); s.expunge(f)
    storage.keep(f.path, key)                                              # nothing when there is no bucket (tests, local)
    return f


def create(user, client, contact="", phone="", email="", site="", kind="office", notes=""):
    """-> the new Enquiry, or raises HTTPException with the reason in plain words."""
    client = clean(client)
    if not client:
        raise HTTPException(400, "Enter the client's name")
    if kind not in KIND_NAMES:
        kind = "office"
    with db.Session() as s:
        c = s.scalar(select(db.Client).where(db.Client.name == client))
        e = db.Enquiry(number=next_number(s), client_id=c.id if c else None, client_name=c.name if c else client, contact=clean(contact),
                       phone=clean(phone, 80), email=clean(email), site=clean(site, 500), kind=kind, notes=(notes or "").strip()[:4000],
                       by=user.name[:120])
        if c is not None:                                                  # fill blanks from the client copy; typed values win
            e.phone = e.phone or c.phone or ""
            e.email = e.email or c.email or ""
            e.contact = e.contact or c.contact or ""
        s.add(e); s.commit(); s.refresh(e); s.expunge(e)
    return e


def get(number):
    with db.Session() as s:
        e = s.scalar(select(db.Enquiry).where(db.Enquiry.number == number))
        if e is None:
            raise HTTPException(404, "Enquiry %s was not found" % number)
        files = [f for f in e.files if not f.removed_at]
        s.expunge_all()
    return e, files


def lines_of(enquiry_id):
    """The enquiry's current list: items and terms, in order."""
    with db.Session() as s:
        rows = list(s.scalars(select(db.ReqLine).where(db.ReqLine.enquiry_id == enquiry_id).order_by(db.ReqLine.no, db.ReqLine.id)))
        s.expunge_all()
    return [r for r in rows if r.kind == "item"], [r for r in rows if r.kind == "term"]


NOT_YET = {}                                                             # v6 N4: every kept file kind is read now


def read_files(enquiry_id):
    """v6 N3: reads the enquiry's Excel and CSV files into list lines (reading a file again replaces its lines).
    v6 N2 adds CAD plans; v6 N4 (#260) adds PDF pages, photos and sketches (pageread: rules first, the AI only where needed).
    -> list of plain-words notes for the page."""
    notes = []
    with db.Session() as s:
        files = [f for f in s.scalars(select(db.EnquiryFile).where(db.EnquiryFile.enquiry_id == enquiry_id).order_by(db.EnquiryFile.id))
                 if not f.removed_at]
        s.expunge_all()
    later = sorted({NOT_YET[f.kind] for f in files if f.kind in NOT_YET})
    for f in files:
        if f.kind not in ("sheet", "cad", "pdf", "image", "photo"):
            continue
        try:
            got = (boqread.read(f.path, f.name) if f.kind == "sheet" else
                   pageread.read(f.path, f.name, f.kind) if f.kind in ("pdf", "image", "photo") else
                   cadread.read(f.path, f.name, os.path.join(engines.FILES, "enquiries", str(enquiry_id), "Read")))
        except boqread.NotReadable as x:
            notes.append(str(x))
            continue
        with db.Session() as s:
            for old in s.scalars(select(db.ReqLine).where(db.ReqLine.file_id == f.id)):
                s.delete(old)
            start = (s.scalar(select(db.ReqLine.no).where(db.ReqLine.enquiry_id == enquiry_id).order_by(db.ReqLine.no.desc()).limit(1)) or 0)
            e = s.get(db.Enquiry, enquiry_id)
            for k, d in enumerate(got, 1):
                pic = ""
                if d.get("picture_data"):
                    data, ext = d["picture_data"]
                    pic = os.path.join(engines.FILES, "enquiries", str(enquiry_id), "Read", "%d-%d.%s" % (f.id, k, re.sub(r"[^a-z]", "", ext) or "png"))
                    os.makedirs(os.path.dirname(pic), exist_ok=True)
                    with open(pic, "wb") as out:
                        out.write(data)
                s.add(db.ReqLine(enquiry_id=enquiry_id, rev=e.list_rev, no=start + k, kind=d["kind"], area=d["area"][:200], serial=d["serial"][:40],
                                 text=d["text"], size=d["size"][:120], unit=d["unit"][:40], qty=d["qty"], file_id=f.id, where=d["where"][:200],
                                 picture=pic, flags=d["flags"], tag=auto_tag(d["text"], d["kind"])))
            if got and e.status == "new":
                e.status = "list"
            s.commit()
        n_items = sum(1 for d in got if d["kind"] == "item")
        n_terms = len(got) - n_items
        plural = lambda n, w: "%d %s%s" % (n, w, "" if n == 1 else "s")
        notes.append("%s: %s%s read." % (f.name, plural(n_items, "item"), " and " + plural(n_terms, "term") if n_terms else "") if got else
                     ("%s: no table with a description and a quantity column was found." if f.kind == "sheet" else
                      "%s: nothing to supply was found." if f.kind in ("pdf", "image", "photo") else "%s: no furniture blocks were found on the plan.") % f.name)
    if later:
        notes.append("Reading %s comes in the next updates." % " and ".join(later))
    if not files:
        notes.append("Add the client's files first.")
    return notes


def listed(q=""):
    q = (q or "").strip().lower()
    with db.Session() as s:
        rows = []
        for e in s.scalars(select(db.Enquiry).order_by(db.Enquiry.id.desc())):
            if q and q not in (e.number + " " + e.client_name + " " + e.site).lower():
                continue
            rows.append(dict(number=e.number, client=e.client_name, site=e.site, kind=KIND_NAMES.get(e.kind, e.kind),
                             status=STATUS_NAMES.get(e.status, e.status.title()), files=sum(1 for f in e.files if not f.removed_at),
                             at=e.at.strftime("%d %b %Y").upper() if e.at else "", by=e.by))
    return rows


def client_names():
    with db.Session() as s:
        return [c.name for c in s.scalars(select(db.Client).order_by(db.Client.name))]


async def _read_all(files):
    out = []
    for f in files or []:
        if f is None or not getattr(f, "filename", ""):
            continue
        out.append((f.filename, await f.read(MAX_MB * 1024 * 1024 + 1)))
    return out


def _check_all(items):
    """All files are checked before anything is saved, so one bad file never leaves a half-made enquiry."""
    for name, data in items:
        if not kind_of(name):
            raise HTTPException(400, "“%s” cannot be kept. Use %s." % (os.path.basename(name), FILE_TYPES))
        if not data:
            raise HTTPException(400, "“%s” is empty" % os.path.basename(name))
        if len(data) > MAX_MB * 1024 * 1024:
            raise HTTPException(400, "“%s” is larger than %d MB" % (os.path.basename(name), MAX_MB))


# ---- pages ---------------------------------------------------------------------------------------------------------

@router.get("/enquiries", response_class=HTMLResponse)
def list_page(request: Request, q: str = "", user=User):
    _need(user)
    return T.TemplateResponse(request, "enquiries.html", ctx(user, rows=listed(q), q=q, nav="new"))


@router.get("/enquiries/new", response_class=HTMLResponse)
def new_page(request: Request, error: str = "", user=User):
    _need(user)
    return T.TemplateResponse(request, "enquiry_new.html", ctx(user, kinds=KINDS, clients=client_names(), error=error, max_mb=MAX_MB,
                                                                file_types=FILE_TYPES, nav="new"))


@router.post("/enquiries/new")
async def new_post(request: Request, client: str = Form(""), contact: str = Form(""), phone: str = Form(""), email: str = Form(""),
                   site: str = Form(""), kind: str = Form("office"), notes: str = Form(""), files: list[UploadFile] = File(None), user=User):
    _need(user)
    items = await _read_all(files)
    try:
        if not clean(client):
            raise HTTPException(400, "Enter the client's name")
        _check_all(items)
        e = create(user, client, contact, phone, email, site, kind, notes)
    except HTTPException as x:
        return T.TemplateResponse(request, "enquiry_new.html", ctx(user, kinds=KINDS, clients=client_names(), error=x.detail, max_mb=MAX_MB,
                                                                    file_types=FILE_TYPES, nav="new",
                                                                    form=dict(client=client, contact=contact, phone=phone, email=email, site=site, kind=kind, notes=notes)),
                                  status_code=400)
    for name, data in items:
        add_file(e.id, name, data, "", user.name)
    return RedirectResponse("/enquiries/%s" % e.number, status_code=303)


@router.get("/enquiries/{number}", response_class=HTMLResponse)
def enquiry_page(request: Request, number: str, error: str = "", done: str = "", user=User):
    _need(user)
    e, files = get(number)
    items, terms = lines_of(e.id)
    with db.Session() as s:
        has_project = s.scalar(select(db.Order.id).where(db.Order.source_ref == e.number)) is not None
    return T.TemplateResponse(request, "enquiry.html", ctx(user, e=e, files=files, items=items, terms=terms, done=done, has_project=has_project, kind_name=KIND_NAMES.get(e.kind, e.kind),
                                                            steps=steps(e, bool(files)), kinds=KINDS,
                                                            status_name=STATUS_NAMES.get(e.status, e.status.title()), error=error,
                                                            max_mb=MAX_MB, file_types=FILE_TYPES, nav="new"))


@router.post("/enquiries/{number}/kind")
def change_kind(number: str, kind: str = Form(""), user=User):
    """v6 N11: the type of job can change while the BOQ is not yet confirmed."""
    _need(user)
    with db.Session() as s:
        e = s.scalar(select(db.Enquiry).where(db.Enquiry.number == number))
        if e is None:
            raise HTTPException(404, "Enquiry %s was not found" % number)
        if kind in KIND_NAMES and e.status in ("new", "list"):
            e.kind = kind
            s.commit()
    return RedirectResponse("/enquiries/%s" % number, status_code=303)


@router.post("/enquiries/{number}/read")
def read_post(number: str, user=User):
    _need(user)
    e, _ = get(number)
    from urllib.parse import quote
    return RedirectResponse("/enquiries/%s?done=%s" % (number, quote(" ".join(read_files(e.id)))), status_code=303)


@router.get("/enquiries/lines/{lid}/picture")
def line_picture(request: Request, lid: int, user=User):
    _need(user)
    with db.Session() as s:
        l = s.get(db.ReqLine, lid)
        if l is None or not l.picture:
            raise HTTPException(404, "No picture")
        path = l.picture
    return storage.serve(request, path, os.path.basename(path), who=user.name)


@router.post("/enquiries/{number}/files")
async def add_files(number: str, files: list[UploadFile] = File(None), note: str = Form(""), user=User):
    _need(user)
    e, _ = get(number)
    items = await _read_all(files)
    if not items:
        return RedirectResponse("/enquiries/%s?error=%s" % (number, "Choose at least one file"), status_code=303)
    try:
        _check_all(items)
    except HTTPException as x:
        from urllib.parse import quote
        return RedirectResponse("/enquiries/%s?error=%s" % (number, quote(x.detail)), status_code=303)
    for name, data in items:
        add_file(e.id, name, data, note, user.name)
    return RedirectResponse("/enquiries/%s" % number, status_code=303)


def _file(fid):
    with db.Session() as s:
        f = s.get(db.EnquiryFile, fid)
        if f is None or f.removed_at:
            raise HTTPException(404, "This file is not there any more")
        s.expunge(f)
    return f


@router.get("/enquiries/files/{fid}")
def open_file(request: Request, fid: int, download: int = 0, user=User):
    _need(user)
    f = _file(fid)
    return storage.serve(request, f.path, f.name, download=bool(download) or f.kind in ("cad", "photo", "sheet"), who=user.name)


@router.post("/enquiries/files/{fid}/remove")
def remove_file(fid: int, user=User):
    _need(user)
    with db.Session() as s:
        f = s.get(db.EnquiryFile, fid)
        if f is None or f.removed_at:
            raise HTTPException(404, "This file is not there any more")
        f.removed_at, f.removed_by = db.now(), user.name[:120]
        number = s.get(db.Enquiry, f.enquiry_id).number
        s.commit()
    return RedirectResponse("/enquiries/%s" % number, status_code=303)
