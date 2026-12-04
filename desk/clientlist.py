"""v5 N09 / N10: the Clients section of the side panel. A first list of the clients, from the read-only Odoo copy (N08) and the
clients made on the desk from quotations: search, name, GST, quotations on the desk, contacts; 25 a page. Each client opens its
quotations (the Design list, searched by the client's name) until the full client page (N10). Read only: clients are made in
Odoo. Production staff keep their own section. Routes are kept here, apart from app.py; app.py includes this router at its end."""
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select, func
from . import db
from .app import T, User, ctx, stage_of

router = APIRouter()
PER_PAGE = 25


def client_rows(q=""):
    """Every client, by name: dict(id, name, gst, odoo, quotations, contacts, synced). q searches name, GST, contact names
    and emails (case does not matter)."""
    with db.Session() as s:
        orders = dict(s.execute(select(db.Order.client_id, func.count(db.Order.id)).where(db.Order.archived_at.is_(None)).group_by(db.Order.client_id)).all())
        people = {}
        for x in s.scalars(select(db.ClientContact).where(db.ClientContact.removed_at.is_(None))):
            people.setdefault(x.client_id, []).append(x)
        out = []
        for c in s.scalars(select(db.Client).order_by(func.lower(db.Client.name))):
            ps = people.get(c.id, [])
            out.append(dict(id=c.id, name=c.name, gst=c.gst or "", odoo=c.odoo_id is not None, quotations=orders.get(c.id, 0), contacts=len(ps),
                            synced=c.synced_at, words=" ".join([c.name, c.gst or "", c.email or ""] + [p.name + " " + p.email for p in ps]).lower()))
    q = " ".join((q or "").lower().split())
    return [r for r in out if not q or q in r["words"]]


@router.get("/clients", response_class=HTMLResponse)
def clients(request: Request, q: str = "", page: int = 0, user=User):
    if user.role == "production":
        return RedirectResponse("/production", status_code=303)
    rows = client_rows(q)
    pages = max(1, -(-len(rows) // PER_PAGE))
    page = min(max(0, page), pages - 1)
    from .odoosync import last_run
    return T.TemplateResponse(request, "clients.html", ctx(user, nav="clients", rows=rows[page * PER_PAGE:(page + 1) * PER_PAGE], found=len(rows),
                                                            page=page, pages=pages, per=PER_PAGE, q=q, sync=last_run()))


# ---- v5 N10: one client's page (Quotations, Details, Contacts, Addresses) ----------------------------------------------------
TABS = ("Quotations", "Details", "Contacts", "Addresses")
STAGE_CHIPS = (("design", "In design", "ask"), ("client", "With client", "info"), ("waiting", "Waiting order", "bad"),
               ("making", "In production", "ok"), ("done", "Completed", "dim"))
STAGE_OF = dict(drawing="design", issued="design", sent="client", approved="waiting", production="making", completed="done")


def _site(o):
    d = [x for x in (o.delivery or []) if x]
    return ", ".join(d[:2]) if d else ""


def client_page(cid):
    """-> dict for the page, or None. Everything read from the desk's own copy (Odoo sync, N08) and its quotations."""
    with db.Session() as s:
        c = s.get(db.Client, cid)
        if c is None:
            return None
        orders = list(s.scalars(select(db.Order).where(db.Order.client_id == cid, db.Order.archived_at.is_(None)).order_by(db.Order.id.desc())))
        quots = []
        for o in orders:
            st, _ = stage_of(o.steps, any(l.revisions for l in o.lines))
            last = max([o.read_at] + [x.at for x in o.steps], key=lambda d: d.replace(tzinfo=None))
            quots.append(dict(ref=o.source_ref, site=_site(o), products=len(o.lines), stage=STAGE_OF.get(st, "design"), updated=last))
        access = {}
        for a in s.scalars(select(db.PortalAccess).where(db.PortalAccess.order_id.in_([o.id for o in orders] or [0]))):
            ref = next(o.source_ref for o in orders if o.id == a.order_id)
            access.setdefault((a.email or "").strip().lower(), []).append((ref, a.can_approve))
        contacts = []
        for x in s.scalars(select(db.ClientContact).where(db.ClientContact.client_id == cid, db.ClientContact.removed_at.is_(None)).order_by(db.ClientContact.name)):
            got = access.get((x.email or "").strip().lower(), []) if x.email else []
            appr = [r for r, ok in got if ok]
            view = [r for r, ok in got if not ok]
            contacts.append(dict(name=x.name, job=x.job, email=x.email, phone=x.phone or x.mobile, mobile=x.mobile if x.phone else "",
                                 approve=appr, view=view))
        addrs = []
        for a in s.scalars(select(db.ClientAddress).where(db.ClientAddress.client_id == cid, db.ClientAddress.removed_at.is_(None))
                           .order_by(db.ClientAddress.kind, db.ClientAddress.name)):
            key = (a.text or "").lower()
            n = sum(1 for o in orders if o.delivery and o.delivery[0] and o.delivery[0].lower() in key) if key else 0
            addrs.append(dict(kind=a.kind, name=a.name, text=a.text, quotations=n))
        info = dict(id=c.id, name=c.name, gst=c.gst or "", phone=c.phone or "", email=c.email or "", odoo_id=c.odoo_id, synced=c.synced_at,
                    folder=c.folder_no or "")
    counts = {k: sum(1 for q in quots if q["stage"] == k) for k, _, _ in STAGE_CHIPS}
    return dict(c=info, quots=quots, counts=counts, contacts=contacts, addrs=addrs)


@router.get("/clients/{cid}", response_class=HTMLResponse)
def client(request: Request, cid: int, tab: str = "Quotations", f: str = "", q: str = "", page: int = 0, user=User):
    if user.role == "production":
        return RedirectResponse("/production", status_code=303)
    d = client_page(cid)
    if d is None:
        raise HTTPException(404, "No such client on the desk")
    tab = tab if tab in TABS else "Quotations"
    f = f if f in dict((k, 1) for k, _, _ in STAGE_CHIPS) else ""
    ql = " ".join(q.lower().split())
    rows = [x for x in d["quots"] if (not f or x["stage"] == f) and (not ql or ql in (x["ref"] + " " + x["site"]).lower())]
    pages = max(1, -(-len(rows) // PER_PAGE))
    page = min(max(0, page), pages - 1)
    return T.TemplateResponse(request, "client_page.html", ctx(user, nav="clients", tab=tab, f=f, q=q, page=page, pages=pages, per=PER_PAGE, found=len(rows),
                                                                rows=rows[page * PER_PAGE:(page + 1) * PER_PAGE], chips=STAGE_CHIPS, tabs=TABS,
                                                                labels={k: (t, c) for k, t, c in STAGE_CHIPS}, **d))
