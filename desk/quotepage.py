"""v5 N11 (desk #194, mockup v5 "Quotation"): the one header every quotation screen shares.

- Clients › client › quotation, the 7-step bar (Details · Draw · Send to client · Client approval · Order and payments ·
  Production · Done) with the current step, and a "Next" line (delivery, invoice address, products, the Odoo quotation).
- Tabs Files · Layout · Drawings · Client approval · Order and payments · Production. Drawings holds today's Products,
  Fill in product details, Send to client and Odoo quotation changes as its sub-tabs (same pages and addresses, so old
  bookmarks keep working). Client approval is today's Client conversation until N12.
- Order and payments and Production are locked until their step and say why. An administrator can Start early: a reason
  is asked and kept (a step in the quotation's log, which the stage ignores; nothing else changes).
Routes are kept here, apart from app.py; app.py includes this router at its end."""
from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from . import db, auth
from .app import T, User, ctx, load

router = APIRouter()
STEPS = ("Details", "Layout", "Draw", "Send to client", "Client approval", "Order and payments", "Production", "Done")
STEP_OF = dict(drawing=2, issued=3, sent=4, approved=5, production=6, completed=7)   # v5 N29: Layout is step 1
# which main tab each screen (the `tab` the page passes) belongs to; "overview" is Project details
MAIN_OF = dict(files="files", layout="layout", products="drawings", specify="drawings", issue="drawings", changes="drawings",
               work="approval", review="approval", payments="payments", production="production", set="production")
WHY = dict(payments="Order and payments open when the client approves every drawing.",
           production="Production opens when the client approves every drawing (and the order is confirmed).")
EARLY = dict(payments="early_payments", production="early_production")


def main_tab(tab):
    tab = tab or ""
    if tab[:1] == "p" and tab[1:].isdigit():                              # a product's drawing page (p3)
        return "drawings"
    return MAIN_OF.get(tab, "")


def early(o):
    """{payments: Step, production: Step} started early by an administrator, newest kept."""
    out = {}
    for st in getattr(o, "steps", []) or []:
        for k, kind in EARLY.items():
            if st.kind == kind:
                out[k] = st
    return out


def locks(o):
    """-> {tab: reason} for the tabs not open yet. Old data with no steps is In design: both locked."""
    stage = getattr(o, "stage", "") or "drawing"
    got = early(o)
    out = {}
    if stage in ("drawing", "issued", "sent") and "payments" not in got:
        out["payments"] = WHY["payments"]
    if stage in ("drawing", "issued", "sent") and "production" not in got:
        out["production"] = WHY["production"]
    return out


def head(o):
    """Everything the header shows. Never fails on old or empty data."""
    stage = getattr(o, "stage", "") or "drawing"
    lines = list(getattr(o, "lines", []) or [])
    step = STEP_OF.get(stage, 2) if lines else 0
    if step == STEP_OF["drawing"]:
        try:
            from .layout import gate
            if gate(o) == "open":                                       # a layout started and not approved: Layout is the step
                step = 1
        except Exception:
            pass
    if stage == "approved" and lines:                                   # v5 N22: the order confirmed (locked) -> Production is next
        try:
            with db.Session() as s:
                if s.scalar(select(db.OrderConfirm.id).where(db.OrderConfirm.order_id == o.id, db.OrderConfirm.status == "accepted").limit(1)):
                    step = STEP_OF["production"]
        except Exception:
            pass
    deliver = ", ".join([x for x in (getattr(o, "delivery", None) or []) if x][:2])
    invoice = ""
    try:
        with db.Session() as s:
            a = s.scalars(select(db.ClientAddress).where(db.ClientAddress.client_id == o.client_id, db.ClientAddress.kind == "invoice",
                                                         db.ClientAddress.removed_at.is_(None)).order_by(db.ClientAddress.id)).first()
            invoice = (a.text or a.name) if a is not None else ""
    except Exception:
        invoice = ""
    client = getattr(o, "client", None)
    return dict(steps=STEPS, step=step, deliver=deliver, invoice=invoice, products=len(lines), locks=locks(o), early=early(o),
                client_id=getattr(o, "client_id", None), folder=(getattr(client, "folder_no", "") or "") if client is not None else "",
                designers=_designers(getattr(o, "designer", "") or ""))


def _designers(current):
    """The people who can be the designer (as on New project); an old value no longer in the list is kept as a choice."""
    try:
        from .newproject import designers
        names = designers()
    except Exception:
        names = []
    return names + ([current] if current and current not in names else [])


def product_details(l):
    """v5 N18 step 2 (#202): what the Details tab beside the drawing shows, read only: the quotation line, quantity, areas,
    the values read from the description and every description line with what the desk made of it. Never fails on old data."""
    from .reading import account
    read = getattr(l, "read", None) or {}
    try:
        lines = account(read, list(getattr(l, "questions", []) or []))
    except Exception:
        lines = []
    words = dict(read="Read", set_aside="Set aside", unclear="Not understood")
    return dict(name=getattr(l, "name", "") or "", qty=getattr(l, "qty", None), areas=[a.area for a in getattr(l, "areas", []) or [] if a.area],
                fields=[(k, v) for k, v in (read.get("fields") or {}).items() if v not in (None, "")],
                lines=[dict(text=x.get("text", ""), status=words.get(x.get("status"), x.get("status") or ""), cls="ok" if x.get("status") == "read" else "dim" if x.get("status") == "set_aside" else "ask",
                            said=x.get("said", "")) for x in lines],
                open=int(getattr(l, "open_count", 0) or 0))


T.env.globals["qhead"] = head
T.env.globals["pdetails"] = product_details
T.env.globals["qmain"] = main_tab




def _stage_page(request, ref, which, user):
    o = load(ref)
    why = locks(o).get(which, "")
    return T.TemplateResponse(request, "stage_locked.html", ctx(user, o=o, tab=which, which=which, why=why, started=early(o).get(which),
                                                                 can_start=auth.level(user) in ("admin", "admin2")))


@router.post("/orders/{ref}/start-early")
def start_early(ref: str, which: str = Form(""), reason: str = Form(""), user=User):
    """Opens Order and payments or Production before their step. Administrators only; the reason is kept in the log."""
    if auth.level(user) not in ("admin", "admin2"):
        raise HTTPException(403, "Only an administrator can start early")
    if which not in EARLY:
        raise HTTPException(400, "Choose Order and payments or Production")
    reason = " ".join((reason or "").split())
    if not reason:
        raise HTTPException(400, "Write the reason first")
    o = load(ref)
    if which not in locks(o):
        return RedirectResponse("/orders/%s/%s" % (ref, which), status_code=303)
    name = "Order and payments" if which == "payments" else "Production"
    with db.Session() as s:
        s.add(db.Step(order_id=o.id, kind=EARLY[which], note=reason[:2000], by=user.name))
        s.add(db.Message(order_id=o.id, who="desk", text="%s started early by %s. Reason: %s" % (name, user.name, reason[:500])))
        s.commit()
    return RedirectResponse("/orders/%s/%s" % (ref, which), status_code=303)


# ---- v5 N11 part 2: Project details and actions, folded under the header on every tab --------------------------------------

@router.post("/orders/{ref}/details")
def save_details(ref: str, designer: str = Form(""), needed_by: str = Form(""), brief: str = Form(""), back: str = Form(""), user=User):
    """Designer, Needed by and the brief for the designer. Office staff; production staff cannot. Each change is written in the
    quotation's history. The folder number is not changed here (it is in every drawing number)."""
    import datetime, re
    if user.role == "production":
        raise HTTPException(403, "Project details are kept by the office")
    o = load(ref)
    designer = " ".join((designer or "").split())[:120]
    if designer and designer not in _designers(o.designer or ""):
        raise HTTPException(400, "Pick the designer from the list")
    needed_by = (needed_by or "").strip()
    if needed_by:
        try:
            datetime.date.fromisoformat(needed_by)
        except ValueError:
            raise HTTPException(400, "Needed by must be a date")
    brief = (brief or "").strip()[:4000]
    with db.Session() as s:
        x = s.get(db.Order, o.id)
        said = []
        for k, v, label in (("designer", designer, "Designer"), ("needed_by", needed_by, "Needed by"), ("brief", brief, "Brief")):
            if (getattr(x, k) or "") != v:
                setattr(x, k, v)
                said.append("%s: %s" % (label, (v[:80] + ("…" if len(v) > 80 else "")) if v else "cleared"))
        if said:
            s.add(db.Message(order_id=o.id, who="desk", text="Project details changed by %s. %s." % (user.name, "; ".join(said))))
        s.commit()
    back = back if re.fullmatch(r"/orders/[^?#\s]+(/[a-z0-9/]*)?", back or "") and back.startswith("/orders/%s" % ref) else "/orders/%s/products" % ref
    return RedirectResponse(back, status_code=303)


# ---- v5 N18 step 1 (desk #202): one "Product" sub-tab --------------------------------------------------------------------------

@router.get("/orders/{ref}/product")
def product(ref: str, user=User):
    """Opens the product that needs work first: a product with questions open (its details), then one to check, then the
    first product. Old addresses (/specify/N, /view/N) keep opening their pages under the same Product sub-tab."""
    from .products import rows_for
    o = load(ref)
    rows = [r for r in rows_for(o) if r["key"] != "nodrawing"]
    if not rows:
        return RedirectResponse("/orders/%s/products" % ref, status_code=303)
    lines = {l.no: l for l in o.lines}
    ask = next((r for r in rows if lines.get(r["no"]) is not None and lines[r["no"]].open_count), None)
    if ask:
        return RedirectResponse("/orders/%s/specify/%d" % (ref, ask["no"]), status_code=303)
    pick = next((r for r in rows if r["key"] in ("review", "ai", "failed")), rows[0])
    return RedirectResponse(pick["url"], status_code=303)
