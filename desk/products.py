"""Products tab (issue #84): one tab for every product of an order instead of a tab per drawing, built for 100+ products.
Search by name, number or area; filter chips with counts (To check, Ready, No drawing; v5 N01: AI changes waiting,
drawings that failed and AI-drawn products count under To check);
grouped by area in folding groups ("25 products · 9 ready"); columns #, product, area, qty, drawn by, status; tick boxes and
a pinned bulk bar ("40 selected · Issue 40 to client", "Open first for review"). Approved or locked products are shown but
cannot be ticked. Bought-in and set-aside lines show "No drawing". Wording: Product 1, 2 ... (hard rule 5).
Routes are kept here, apart from app.py; app.py includes this router at its end."""
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from .app import T, User, ctx, load, _ready, _locked

router = APIRouter()
NO_AREA = "No area"


def status_of(o, l):
    """-> (key, text, css class). key: approved | changes | issued | ai | bridge | ready | review | failed | questions | notdrawn | cancelled"""
    if l.cancelled_at:
        return "cancelled", "Cancelled", "dim"
    ns = getattr(l, "nav_status", "")
    if ns == "Approved" or (l.last_rev and _locked(o, l)):
        return "approved", "Approved", "ok"
    if ns == "Changes asked":
        return "changes", "Changes asked", "ask"
    if getattr(l, "ai_waiting", False):
        return "ai", "AI change waiting", "info"
    if l.issued_current:
        return "issued", "Issued Rev %s" % l.last_rev.rev, "info"
    if l.drawing is not None and l.drawing.status == "failed":
        return "failed", "To check", "bad"
    if l.open_count:
        return "questions", "%d question%s" % (l.open_count, "" if l.open_count == 1 else "s"), "ask"
    if l.drawing is None:
        return "notdrawn", "Not drawn yet", "dim"
    if _ready(l):
        return ("ready", "Ready", "ok") if (getattr(l, "review", None) or getattr(l, "bridge", False)) else ("review", "To check", "ask")
    return "review", "To check", "ask"


def rows_for(o):
    """Every product and every no-drawing line of an order, for the tab and its tests."""
    out = []
    for l in sorted(o.lines, key=lambda x: x.no):
        key, text, cls = status_of(o, l)
        areas = [a.area for a in getattr(l, "areas", [])] or [NO_AREA]
        mdl = (((l.drawing.spec or {}).get("model") or {}) if getattr(l, "drawing", None) is not None else {})
        sz = (mdl.get("L"), mdl.get("D"), mdl.get("H")) if all(mdl.get(k) for k in "LDH") else (((getattr(l, "read", None) or {}).get("size")) or ())
        out.append(dict(no=l.no, name=l.name.split("(")[0].strip(), area=areas[0], areas=", ".join(areas), qty=l.qty,
                        size="L%s D%s H%s" % tuple(sz[:3]) if len(sz) >= 3 else "",
                        by="AI" if getattr(l, "bridge", False) else ("Desk" if l.drawing is not None or l.revisions else "—"),
                        key=key, text=text, cls=cls, bridge=bool(getattr(l, "bridge", False)), url="/orders/%s/view/%d" % (o.source_ref, l.no) if (l.drawing or l.revisions) else "/orders/%s/specify/%d" % (o.source_ref, l.no),
                        pick=key not in ("approved", "cancelled"),                  # approved / locked: shown, never ticked
                        issuable=key == "ready"))
    for x in sorted(o.not_drawn, key=lambda x: x.no or 0):
        out.append(dict(no=x.no or 0, name=x.name, area=NO_AREA, areas="", qty=x.qty, by="—", key="nodrawing", text="No drawing · " + (x.reason or "set aside").lower(),
                        cls="dim", bridge=False, url="/orders/%s#notdrawn" % o.source_ref, pick=False, issuable=False))
    return out


def groups_of(rows):
    """[(area, rows, ready count)] in the order areas first appear; "No area" last."""
    seen = {}
    for r in rows:
        seen.setdefault(r["area"], []).append(r)
    areas = [a for a in seen if a != NO_AREA] + ([NO_AREA] if NO_AREA in seen else [])
    return [(a, seen[a], sum(1 for r in seen[a] if r["key"] == "ready")) for a in areas]


CHIPS = (("all", "All"), ("review", "To check"), ("questions", "Questions"), ("ready", "Ready"), ("issued", "Sent"), ("approved", "Approved"),
         ("nodrawing", "No drawing"))                  # v5 N04 (mockup v5): the Products list filters
TO_CHECK = ("review", "ai", "failed")                  # v5 N01: one "To check" chip, no AI / bridge words
CHIP_OF = dict({k: "review" for k in TO_CHECK}, changes="approved")   # v5 N04: "Changes asked" sits with Approved
PER_PAGE = 25


def counts(rows):
    c = {k: 0 for k, _ in CHIPS}
    c["all"] = len(rows)
    for r in rows:
        k = CHIP_OF.get(r["key"], r["key"])
        if k in c:
            c[k] += 1
    return c


@router.get("/orders/{ref}/products", response_class=HTMLResponse)
def products(request: Request, ref: str, user=User):
    o = load(ref)
    rows = rows_for(o)
    from .qbeside import attach                                     # issue #130: questions beside their product
    attach(o, user)
    from .quotes import open_changes                                 # v5 N04: the yellow "Odoo quotation changed" notice
    changed = open_changes(o.id)
    return T.TemplateResponse(request, "products.html", ctx(user, o=o, tab="products", rows=rows, lines={l.no: l for l in o.lines}, groups=groups_of(rows), counts=counts(rows), chips=CHIPS,
                                                             chip_of=CHIP_OF, per_page=PER_PAGE, changed=changed,
                                                             folder_no=o.client.folder_no or ""))
