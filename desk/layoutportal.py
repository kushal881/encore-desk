"""Layout tool (issues #102 / #103), step 5 (second part): send the approved layout to the client on the portal; the client
approves it (with a one-time code to their email, as for drawings) or asks for changes (numbered marks on the plan and a note);
a change after sending is a new revision (Rev B, C ...): the sent revision stays as it was, on record.
Desk routes and portal routes are kept here, apart from app.py and portal.py; app.py includes both routers at its end."""
import datetime, json, os, shutil
from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from sqlalchemy import select
from . import db, engines, issuing, layoutapprove as LA, layoutfurn as LF, layoutrooms as LR, portal as P, storage
from .app import User, load
from .layout import current

router = APIRouter()                                                      # desk
prouter = APIRouter(prefix="/portal")                                     # client portal


def sent_layout(order_id):
    """The latest layout sent to the client (what the portal shows), or None."""
    with db.Session() as s:
        return s.scalars(select(db.Layout).where(db.Layout.order_id == order_id, db.Layout.sent_at.is_not(None)).order_by(db.Layout.id.desc())).first()


def client_status(lay):
    return "" if lay is None else "approved" if lay.status == "approved" else "changes" if lay.status == "changes" else "waiting"


def recipients(order_id):
    with db.Session() as s:
        return list(s.scalars(select(db.PortalAccess).where(db.PortalAccess.order_id == order_id).order_by(db.PortalAccess.id)))


# ---- desk: send, new revision ---------------------------------------------------------------------------------------------

@router.post("/orders/{ref}/layout/send")
def send(request: Request, ref: str, user=User):
    """Sends the layout approved by the designer and Kushal to the client: the PDF is kept as sent, the people on the
    order's portal list get an email with their link, and the layout is locked (a change is a new revision)."""
    o, lay = LR._editable(ref, user)
    rows = LR.rooms(lay)
    st = LA.state(lay, rows)
    if not st["approved"]:
        raise HTTPException(400, "The designer and Kushal approve the layout before it is sent")
    to = recipients(o.id)
    if not to:
        raise HTTPException(400, "No one is on this order's portal list yet: add the client's email on the Issue and approval tab first")
    path = LA._out(o, lay, "pdf")
    keep = os.path.join(os.path.dirname(path), "sent-Layout-Rev%s.pdf" % lay.rev)
    shutil.copy(path, keep)
    base = P.base_url(request)
    sent, failed = [], []
    for a in to:
        body = ("Dear %s,\n\nThe furniture layout for %s (Layout Rev %s) is ready for your approval on the Encore client portal:\n\n%s\n\n"
                "Open it to see the plan, ask for changes by marking the plan, or approve it.\n\nRegards,\n%s\nEncore Prime Furniture"
                % (a.name or "Sir / Madam", o.client.name, lay.rev, P.link_for(a.email, o.id, base), user.name))
        try:
            issuing.send([a.email], [], "Furniture layout for your approval: %s · Rev %s" % (o.source_ref, lay.rev), body)
            sent.append(a.email)
        except RuntimeError as e:
            failed.append("%s (%s)" % (a.email, e))
    with db.Session() as s:
        x = s.get(db.Layout, lay.id)
        x.status, x.sent_at, x.sent_by, x.sent_pdf = "sent", db.now(), user.name, keep
        s.add(db.Message(order_id=o.id, who="desk", text="Layout Rev %s sent to the client by %s on the portal%s%s." % (
            lay.rev, user.name, (": emailed " + ", ".join(sent)) if sent else "", ("; not emailed: " + "; ".join(failed)) if failed else "")))
        s.commit()
    return LR._go(ref, "approval")


@router.post("/orders/{ref}/layout/revision")
def revision(ref: str, user=User):
    """A new revision of a layout that is with the client (sent, approved or changes asked): a copy to change, at the
    furniture step. The sent revision stays as it was."""
    from .layout import _may
    if not _may(user):
        raise HTTPException(403, "Only designers, coordinators, sales and administrators can change the layout")
    o = load(ref)
    lay = current(o.id)
    if lay is None or lay.status not in LR.LOCKED:
        raise HTTPException(400, "This layout has not been sent to the client: change it as it is")
    rows = LR.rooms(lay)
    its = LF.items(lay)
    with db.Session() as s:
        n = db.Layout(order_id=o.id, rev=LR._next(lay.rev), status="furniture", source_kind=lay.source_kind, reference_id=lay.reference_id,
                      dxf_path=lay.dxf_path, plan=lay.plan, questions=lay.questions, plan_ok=True, by=user.name,
                      furn_flags=lay.furn_flags, unverified_ok=lay.unverified_ok)
        s.add(n); s.flush()
        ids = {}
        for r in rows:
            c = db.LayoutRoom(layout_id=n.id, room=r.room, name=r.name, client_w=r.client_w, client_l=r.client_l, site_w=r.site_w, site_l=r.site_l,
                              verified=r.verified, verified_by=r.verified_by, verified_at=r.verified_at, brief=r.brief, order=r.order)
            s.add(c); s.flush(); ids[r.id] = c.id
        for i in its:
            s.add(db.LayoutItem(layout_id=n.id, room_id=ids[i.room_id], line=i.line, n=i.n, std_key=i.std_key, kind=i.kind, name=i.name, L=i.L, D=i.D, H=i.H,
                                custom=i.custom, reason=i.reason, x=i.x, y=i.y, rot=i.rot, placed=i.placed, by_hand=i.by_hand, flags=i.flags, block=i.block))
        s.commit()
        nid = n.id
        new_rows = list(s.scalars(select(db.LayoutRoom).where(db.LayoutRoom.layout_id == nid)))
        s.expunge_all()
    with db.Session() as s:                                               # the snapshot is of the new rooms (new ids)
        x = s.get(db.Layout, nid)
        x.furn_flags = dict(flags=(lay.furn_flags or {}).get("flags") or [], snapshot=LF.snapshot(new_rows))
        s.add(db.Message(order_id=o.id, who="desk", text="Layout Rev %s started by %s from Rev %s (%s)." % (x.rev, user.name, lay.rev, lay.status)))
        s.commit()
    return LR._go(ref, "furniture")


# ---- portal -------------------------------------------------------------------------------------------------------------

def _client(request, ref):
    email = P.current(request)
    o, a = P._access(email, ref)
    lay = sent_layout(o.id)
    if lay is None:
        raise HTTPException(404, "Not found")
    return email, o, a, lay


def _page(request, email, o, a, lay, **kw):
    kw.setdefault("form", {}); kw.setdefault("error", ""); kw.setdefault("code_sent", False); kw.setdefault("done", "")
    return P.page(request, "layout.html", email, o=o, a=a, lay=lay, status=client_status(lay), tab="orders", **kw)


@prouter.get("/orders/{ref}/layout", response_class=HTMLResponse)
def portal_layout(request: Request, ref: str, done: str = ""):
    email, o, a, lay = _client(request, ref)
    return _page(request, email, o, a, lay, done=done)


@prouter.get("/orders/{ref}/layout/sheet.png")
def portal_sheet(request: Request, ref: str):
    email, o, a, lay = _client(request, ref)
    src = storage.local(lay.sent_pdf) or lay.sent_pdf
    if not src or not os.path.exists(src):
        raise HTTPException(404, "Not found")
    import pymupdf
    with pymupdf.open(src) as d:
        png = d[0].get_pixmap(dpi=110).tobytes("png")
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=300"})


@prouter.get("/orders/{ref}/layout.pdf")
def portal_pdf(request: Request, ref: str):
    email, o, a, lay = _client(request, ref)
    src = storage.local(lay.sent_pdf) or lay.sent_pdf
    if not src or not os.path.exists(src):
        raise HTTPException(404, "Not found")
    storage.log(email, "portal", "layout pdf", os.path.basename(src), "", o.id, P._ip(request))
    return FileResponse(src, media_type="application/pdf", filename="Layout-%s-Rev%s.pdf" % (storage.safe(o.source_ref), lay.rev))


@prouter.post("/orders/{ref}/layout/approve", response_class=HTMLResponse)
async def portal_approve(request: Request, ref: str):
    """Approve the layout: name, designation, a one-time code to this email, the tick (as for drawings)."""
    email, o, a, lay = _client(request, ref)
    form = await request.form()
    f = {k: (form.get(k) or "").strip() for k in ("name", "designation", "code", "agree", "do")}
    back = lambda err="", sent=False: _page(request, email, o, a, lay, form=f, error=err, code_sent=sent)
    if not a.can_approve:
        return back("Your email can view and comment on this layout, but not approve it. Ask your Encore sales person if you should approve.")
    if lay.status != "sent":
        return back("This layout is not waiting for your approval." if lay.status != "approved" else "This layout is already approved.")
    if f["do"] == "code":
        err = P.new_code(email, "layout", o.id, P._ip(request))
        return back(err, sent=not err)
    if not f["name"]:
        return back("Enter your name.")
    if not f["agree"]:
        return back("Tick the box to confirm your approval.")
    err = P.check_code(email, "layout", f["code"], o.id)
    if err:
        return back(err)
    who = "%s%s" % (f["name"][:120], " (%s)" % f["designation"][:60] if f["designation"] else "")
    with db.Session() as s:
        x = s.get(db.Layout, lay.id)
        x.status, x.client_ok, x.client_email, x.client_at = "approved", who, email, db.now()
        s.add(db.Message(order_id=o.id, who="desk", text="Layout Rev %s approved on the portal by %s, %s, code verified." % (lay.rev, who, email)))
        s.commit()
    storage.log(email, "portal", "approve layout", "Rev %s" % lay.rev, "", o.id, P._ip(request))
    src = storage.local(lay.sent_pdf) or lay.sent_pdf
    try:
        issuing.send([email], [], "Layout approved: %s · Rev %s" % (o.source_ref, lay.rev),
                     "Dear %s,\n\nThank you. This confirms your approval of the furniture layout (Rev %s) for %s, given on the Encore client portal on %s "
                     "with a one-time code sent to this email. The approved layout is attached.\n\nRegards,\nEncore Prime Furniture"
                     % (f["name"], lay.rev, o.client.name, P._now_text()), src if src and os.path.exists(src) else None,
                     "Layout-%s-Rev%s.pdf" % (storage.safe(o.source_ref), lay.rev))
    except RuntimeError:
        pass
    P._tell_staff(o, "Layout approved on the portal: %s · %s" % (o.source_ref, o.client.name), "%s (%s) approved Layout Rev %s." % (who, email, lay.rev))
    return RedirectResponse("/portal/orders/%s/layout?done=approved" % ref, status_code=303)


@prouter.post("/orders/{ref}/layout/changes", response_class=HTMLResponse)
async def portal_changes(request: Request, ref: str):
    """Ask for changes: numbered marks on the plan with a note each, anything else. Anyone on the list may ask."""
    email, o, a, lay = _client(request, ref)
    form = await request.form()
    if lay.status == "approved":
        return _page(request, email, o, a, lay, error="This layout is approved. Contact your Encore sales person for any change.")
    try:
        raw = [m for m in json.loads(form.get("marks") or "[]") if isinstance(m, dict)][:30]
    except ValueError:
        raw = []
    marks = [dict(x=round(float(m["x"]), 2), y=round(float(m["y"]), 2), text=str(m.get("text", "")).strip()[:300])
             for m in raw if isinstance(m.get("x"), (int, float)) and isinstance(m.get("y"), (int, float)) and 0 <= m["x"] <= 100 and 0 <= m["y"] <= 100]
    note, who = (form.get("note") or "").strip()[:2000], (form.get("name") or "").strip()[:200] or a.name or email
    if not note and not any(m["text"] for m in marks):
        return _page(request, email, o, a, lay, error="Say what you would like changed: a note on a mark, or under Anything else.")
    texts = ["[%d] %s" % (k, m["text"] or "(no note)") for k, m in enumerate(marks, 1)]
    full = "; ".join(texts + ([note] if note else []))
    with db.Session() as s:
        x = s.get(db.Layout, lay.id)
        x.client_asks = list(x.client_asks or []) + [dict(at=db.now().isoformat(), by=who, email=email, note=note, marks=marks)]
        x.status = "changes"
        s.add(db.Message(order_id=o.id, who="desk", text="Changes asked on the portal by %s (%s) on Layout Rev %s: %s" % (who, email, lay.rev, full)))
        s.commit()
    P._tell_staff(o, "Layout changes asked on the portal: %s · %s" % (o.source_ref, o.client.name),
                  "%s (%s) asked for changes on Layout Rev %s:\n%s" % (who, email, lay.rev, full))
    P._ack(o, email, "We have your changes: %s · Layout Rev %s" % (o.source_ref, lay.rev),
           "Dear %s,\n\nWe have received your changes to the furniture layout (Rev %s) on %s:\n\n%s\n\nWe will send the revised layout on the portal.\n\n"
           "Regards,\nEncore Prime Furniture" % (who, lay.rev, P._now_text(), "\n".join(texts + (["Other: " + note] if note else []))))
    return RedirectResponse("/portal/orders/%s/layout?done=changes" % ref, status_code=303)
