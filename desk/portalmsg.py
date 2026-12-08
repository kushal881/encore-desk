"""v5 N21 (mockup v5, client portal): the portal quotation has three tabs - Drawings, Order and payments, Messages.

Messages is one list: "About a drawing" (every point the client marked, with where it stands at Encore: waiting, accepted,
accepted as edited and done in the next revision, or not possible with the reason) and "General" (a plain conversation with
Encore, not about one drawing). Encore answers the general messages on the desk, under Client approval.
"""
from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from . import db

router = APIRouter()


def points(o):
    """Every point the client marked on this order's drawings, newest first, with Encore's answer.
    -> [dict(no, product, text, status, cls, at, rid)]"""
    out = []
    with db.Session() as s:
        lines = {l.id: l for l in s.scalars(select(db.OrderLine).where(db.OrderLine.order_id == o.id))}
        if not lines:
            return out
        marks = s.scalars(select(db.Mark).where(db.Mark.line_id.in_(list(lines)), db.Mark.ask_id > 0).order_by(db.Mark.id.desc())).all()
        aids = {m.ask_id for m in marks}
        acts = {}
        for a in s.scalars(select(db.ClientAction).where(db.ClientAction.approval_id.in_(list(aids) or [0])).order_by(db.ClientAction.id)):
            acts.setdefault(a.approval_id, []).append(a)
        revs = {}
        for m in marks:
            l = lines[m.line_id]
            if l.id not in revs:
                revs[l.id] = s.scalars(select(db.Revision).where(db.Revision.line_id == l.id).order_by(db.Revision.id)).all()
            shown_rid = int(m.shown[1:].split("s")[0]) if m.shown.startswith("r") and m.shown[1:].split("s")[0].isdigit() else 0
            later = [r for r in revs[l.id] if r.id > shown_rid]
            a_ = acts.get(m.ask_id, [])
            reply = next((a.text for a in reversed(a_) if a.kind in ("reply", "reject", "decision", "answered")), "")
            if m.decision in ("accepted", "edited"):
                st, cls = ("Encore: done in Rev %s" % later[0].rev, "ok") if later else ("Encore: accepted, being changed", "info")
                if m.decision == "edited":
                    st += " (as: %s)" % m.decision_text
            elif m.decision == "not":
                st, cls = "Encore: not possible. " + (reply or ""), "dim"
            elif any(a.kind == "reissued" for a in a_):
                st, cls = "Encore: done in Rev %s" % later[0].rev if later else "Encore: answered", "ok"
            else:
                st, cls = "Waiting for Encore", "ask"
            out.append(dict(no=m.client_no or m.no, product=l.no, name=(l.name or "").split("(")[0].strip(), text=m.label, status=st.strip(),
                            cls=cls, at=m.at, rid=shown_rid))
    return out


def general(o):
    with db.Session() as s:
        return s.scalars(select(db.PortalMessage).where(db.PortalMessage.order_id == o.id).order_by(db.PortalMessage.id)).all()


from .portal import current, _access, page, _tell_staff   # noqa: E402


@router.get("/portal/orders/{ref}/messages", response_class=HTMLResponse)
def messages(request: Request, ref: str, sent: int = 0):
    email = current(request)
    o, a = _access(email, ref)
    return page(request, "messages.html", email, o=o, a=a, pts=points(o), msgs=general(o), tab="orders", ptab="messages", sent=sent)


@router.post("/portal/orders/{ref}/messages")
def write(request: Request, ref: str, text: str = Form("")):
    email = current(request)
    o, a = _access(email, ref)
    text = " ".join(text.split())
    if not text:
        raise HTTPException(400, "Write your message first.")
    who = a.name or email
    with db.Session() as s:
        s.add(db.PortalMessage(order_id=o.id, side="client", who=who[:200], text=text[:4000]))
        s.add(db.Message(order_id=o.id, who="desk", text="Message from %s on the portal: %s" % (who, text[:300])))
        s.commit()
    _tell_staff(o, "Message from the client: %s · %s" % (o.source_ref, o.client.name), "%s (%s) wrote: %s" % (who, email, text))
    return RedirectResponse("/portal/orders/%s/messages?sent=1#general" % ref, status_code=303)


# ---- the desk: Encore answers the general messages (shown under Client approval and on Order and payments) ----------------

from .app import User, load   # noqa: E402


@router.post("/orders/{ref}/client-message")
def reply(ref: str, text: str = Form(""), back: str = Form(""), user=User):
    o = load(ref)
    text = " ".join(text.split())
    if not text:
        raise HTTPException(400, "Write the message first")
    with db.Session() as s:
        s.add(db.PortalMessage(order_id=o.id, side="encore", who=user.name[:200], text=text[:4000]))
        s.add(db.Message(order_id=o.id, who="desk", text="%s wrote to the client on the portal: %s" % (user.name, text[:300])))
        s.commit()
    dest = back if back.startswith("/orders/%s" % ref) else "/orders/%s/payments" % ref
    return RedirectResponse(dest + "#clientmsgs", status_code=303)
