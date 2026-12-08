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


def _status(decision, words, acts, later, reply, closed=False):
    """Where one point stands, in the client's words. -> (status, cls)"""
    from .clientchat import client_text
    d = {"edited": "accepted", "not": "rejected"}.get(decision, decision or "")
    said = client_text(d, words) if d else ""
    if d in ("accepted", "partly"):
        if later:
            return ("Encore: done in Rev %s. %s" % (later[0].rev, said if d == "partly" or words else "")).strip(), "ok"
        return "Encore: %s Being changed." % said, "info"
    if d in ("rejected", "recommend"):
        return "Encore: " + (said if words or not reply else "Not done: " + reply), "dim"
    if any(a.kind == "reissued" for a in acts):
        return ("Encore: done in Rev %s" % later[0].rev) if later else "Encore: answered", "ok"
    if reply:
        return "Encore: " + reply, "dim"
    if closed:                                                          # answered, nothing to show (the old empty answer)
        return "Encore answered: the drawing stays as it is", "dim"
    return "Waiting for Encore", "ask"


def points(o):
    """Every point the client asked on this order's drawings, newest first, with Encore's answer: each marker, and a request
    sent without a marker as one point (v5 fix, Kushal 8-Dec-2026). -> [dict(no, product, text, status, cls, at, rid)]"""
    from .portal import hidden
    out = []
    with db.Session() as s:
        lines = {l.id: l for l in s.scalars(select(db.OrderLine).where(db.OrderLine.order_id == o.id))}
        if not lines:
            return out
        marks = s.scalars(select(db.Mark).where(db.Mark.line_id.in_(list(lines)), db.Mark.ask_id > 0).order_by(db.Mark.id.desc())).all()
        revs_all = {r.id: r for r in s.scalars(select(db.Revision).where(db.Revision.line_id.in_(list(lines))))}
        asks = s.scalars(select(db.Approval).where(db.Approval.order_id == o.id, db.Approval.outcome == "changes").order_by(db.Approval.id.desc())).all()
        aids = {m.ask_id for m in marks} | {a.id for a in asks}
        acts, closed = {}, set()
        for a in s.scalars(select(db.ClientAction).where(db.ClientAction.approval_id.in_(list(aids) or [0])).order_by(db.ClientAction.id)):
            if a.kind in ("answered", "reject"):
                closed.add(a.approval_id)
            if not hidden(a):
                acts.setdefault(a.approval_id, []).append(a)
        revs = {}

        def later_of(l, rid):
            if l.id not in revs:
                revs[l.id] = sorted([r for r in revs_all.values() if r.line_id == l.id], key=lambda r: r.id)
            return [r for r in revs[l.id] if r.id > rid]

        def reply_of(a_):
            return next((a.text for a in reversed(a_) if a.kind in ("reply", "reject", "decision", "answered")), "")

        marked = set()
        for m in marks:
            l = lines[m.line_id]
            marked.add(m.ask_id)
            shown_rid = int(m.shown[1:].split("s")[0]) if m.shown.startswith("r") and m.shown[1:].split("s")[0].isdigit() else 0
            a_ = acts.get(m.ask_id, [])
            st, cls = _status(m.decision, m.decision_text, a_, later_of(l, shown_rid), reply_of(a_), m.ask_id in closed)
            out.append(dict(no=m.client_no or m.no, product=l.no, name=(l.name or "").split("(")[0].strip(), text=m.label, status=st.strip(),
                            cls=cls, at=m.at, rid=shown_rid))
        for ap in asks:
            r = revs_all.get(ap.revision_id)
            if ap.id in marked or r is None or not (ap.note or "").strip() or ap.note.strip().startswith("["):   # old marked requests: their markers
                continue
            l = lines[r.line_id]
            a_ = acts.get(ap.id, [])
            st, cls = _status(ap.decision, ap.decision_text, a_, later_of(l, r.id), reply_of(a_), ap.id in closed)
            out.append(dict(no=0, product=l.no, name=(l.name or "").split("(")[0].strip(), text=ap.note.strip(), status=st.strip(),
                            cls=cls, at=ap.at, rid=r.id))
    fix = lambda v: v.replace(tzinfo=None) if v else None
    return sorted(out, key=lambda p: fix(p["at"]) or __import__("datetime").datetime.min, reverse=True)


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
