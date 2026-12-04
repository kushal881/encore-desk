"""v5 N09: the Clients section of the side panel. A first list of the clients, from the read-only Odoo copy (N08) and the
clients made on the desk from quotations: search, name, GST, quotations on the desk, contacts; 25 a page. Each client opens its
quotations (the Design list, searched by the client's name) until the full client page (N10). Read only: clients are made in
Odoo. Production staff keep their own section. Routes are kept here, apart from app.py; app.py includes this router at its end."""
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select, func
from . import db
from .app import T, User, ctx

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
