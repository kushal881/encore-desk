"""v5 N30 (Kushal 8-Dec-2026, guide "Client changes and approvals, click by click"): the client's change request is answered
in the product's own chat, on the drawing page. The bell and the Client approval tab both open it (#client); the Client
approvals box under Project details and "Make Rev B" are gone.

In the chat: the client's request pinned on top, one decision per point: Accept, Partly, Reject or Recommend (Partly, Reject
and Recommend need words: what was done, why not, or the suggestion). A line shows what the client will read. The change itself
is made by talking to the chat as usual (the drawing rebuilds itself).

Send to client: every point decided and no red check. A waiting change whose checks pass is accepted first. When a point is
accepted (or partly) the drawing must have changed: the next revision is issued and emailed (the normal re-issue). When no
point is accepted, no new revision: the client gets the answers. Each answer shows in the client's portal chat.
Old data: decisions made before (accepted / edited / not) count as Accept / Accept / Reject."""
from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from urllib.parse import quote
from . import db
from .app import User, load, _view_url
from .clients import cards, _card, _log

router = APIRouter()
LABEL = dict(accepted="Accept", partly="Partly", rejected="Reject", recommend="Recommend")
NEEDS = dict(partly="What was done", rejected="Why not", recommend="Your suggestion")
OLD = dict(edited="accepted", **{"not": "rejected"})                    # v5 N12 decisions (old data)


def _norm(decision, text):
    d = OLD.get(decision, decision or "")
    return d, (text or "").strip()


def client_text(decision, text):
    """What the client reads for one point."""
    d, t = _norm(decision, text)
    if d == "accepted":
        return "Accepted." + (" " + t if t else "")
    if d == "partly":
        return "Partly done: " + t
    if d == "rejected":
        return ("Not done: " + t) if t else "Not done."
    if d == "recommend":
        return "We recommend: " + t
    return ""


def points(c):
    """-> [dict(id, no, text, decision, words, said)]: one per client marker, or one for the whole message when there is none
    (id 0, decided on the request itself)."""
    out = []
    for m in c["marks"]:
        d, t = _norm(m.decision, m.decision_text)
        out.append(dict(id=m.id, no=m.client_no or m.no, text=m.label, decision=d, words=t, said=client_text(d, t), old=m.decision in OLD))
    if not out:
        ap = c["ap"]
        d, t = _norm(getattr(ap, "decision", ""), getattr(ap, "decision_text", ""))
        out.append(dict(id=0, no=1, text=(ap.note or "").strip() or "Changes asked (no message)", decision=d, words=t, said=client_text(d, t), old=False))
    return out


def _complete(p):
    return bool(p["decision"]) and (p["decision"] == "accepted" or bool(p["words"]) or p["old"])   # old decisions: their reason went as a reply


def for_view(o, l):
    """The open change request on this product's current drawing for the chat, or None."""
    c = next((c for c in cards(o) if c["l"].no == l.no and c["open"]), None)
    if c is None:
        return None
    pts = points(c)
    left = sum(1 for p in pts if not _complete(p))
    yes = any(p["decision"] in ("accepted", "partly") for p in pts)
    last = l.last_rev.rev if l.last_rev is not None else "A"
    return dict(c=c, pts=pts, left=left, yes=yes, labels=LABEL, nextrev=chr(ord(last or "A") + 1), needs=NEEDS, note=(c["ap"].note or "").strip() if c["marks"] else "")


def _back(ref, no, msg=""):
    return RedirectResponse(_view_url(ref, no) + ("&" if "?" in _view_url(ref, no) else "?") + ("cmsg=" + quote(msg) if msg else "") + "#client", status_code=303)


@router.post("/orders/{ref}/client/{aid}/point")
def point(ref: str, aid: int, mid: int = Form(0), decision: str = Form(...), text: str = Form(""), user=User):
    """One point's decision. mid 0 = the request without markers."""
    o = load(ref)
    c = _card(o, aid)
    if not c["open"]:
        raise HTTPException(400, "This request is closed: it was answered or the drawing sent again")
    if decision not in LABEL:
        raise HTTPException(400)
    text = " ".join(text.split())[:2000]
    if decision != "accepted" and not text:
        return _back(ref, c["l"].no, "%s: write it first" % NEEDS[decision])
    with db.Session() as s:
        if mid:
            if mid not in {m.id for m in c["marks"]}:
                raise HTTPException(404)
            m = s.get(db.Mark, mid)
            m.decision, m.decision_text, m.decided_by = decision, text, user.name
        else:
            if c["marks"]:
                raise HTTPException(400, "Decide each marker")
            ap = s.get(db.Approval, aid)
            ap.decision, ap.decision_text, ap.decided_by = decision, text, user.name
        s.commit()
    return _back(ref, c["l"].no)


def _answers(pts):
    return " ".join("[%d] %s" % (p["no"], p["said"]) for p in pts) if len(pts) > 1 or pts[0]["id"] else pts[0]["said"]


def _ready_to_send(request, o, c, user):
    """Checks before anything goes to the client. -> (problem in plain words or "", pts, yes, plan)."""
    from . import buildcheck
    from .clients import _plan
    pts = points(c)
    if any(not _complete(p) for p in pts):
        return "Decide every point first", pts, False, None
    yes = any(p["decision"] in ("accepted", "partly") for p in pts)
    plan = _plan(request, o, c, user)
    if not plan["to"]:
        return "Nobody is on the portal access list of this order. Add the client's email on the Send to client step first.", pts, yes, plan
    if not yes:
        return "", pts, yes, plan
    l = c["l"]
    if getattr(l, "ai_waiting", False):
        return "", pts, yes, plan                                        # a waiting change is accepted on Send (checks must pass)
    if l.issued_current:
        return "The drawing is the same as Rev %s. Make the change in the chat first, or Reject the point." % l.last_rev.rev, pts, yes, plan
    if buildcheck.items(l).get("red"):
        return "A red check is open: fix it first (or Ask someone)", pts, yes, plan
    if not c["can_reissue"]:
        return "It cannot be sent yet: %s" % (c["why_not"] or "it is locked"), pts, yes, plan
    return "", pts, yes, plan


def answers_text(c, pts):
    return "Our answers to your change request on Product %d (%s):\n%s" % (
        c["l"].no, (c["l"].name or "").split("(")[0].strip(), "\n".join(("[%d] %s: %s" % (p["no"], p["text"], p["said"])) if p["id"] else ("%s: %s" % (p["text"], p["said"])) for p in pts))


def _answer_mail(o, c, pts, user):
    """Subject and body of the email when there is no new revision."""
    contact = (o.client.contact or "").split(",")[0].strip() or "Sir / Madam"
    subject = "Our answer to your change request: %s, Product %d" % (o.source_ref, c["l"].no)
    body = "Dear %s,\n\n%s\n\nThe drawing stays as Rev %s. Please approve it on the portal, or mark what still needs changing.\n\nRegards,\n%s\nEncore Prime Furniture" % (
        contact, answers_text(c, pts), c["r"].rev, user.name)
    return subject, body


@router.get("/orders/{ref}/client/{aid}/send", response_class=HTMLResponse)
def send_page(request: Request, ref: str, aid: int, user=User):
    """Kushal 8-Dec-2026: nothing goes to the client before you have seen it. Shows who gets it, the email and each answer,
    and whether a new revision is issued; Send on this page sends it."""
    from .app import T, ctx
    o = load(ref)
    c = _card(o, aid)
    if not c["open"]:
        return _back(ref, c["l"].no, "This request is closed: it was answered or the drawing sent again")
    why, pts, yes, plan = _ready_to_send(request, o, c, user)
    if why:
        return _back(ref, c["l"].no, why)
    if yes:
        subject, body = plan["subject"], __import__("desk.portal", fromlist=["_before_regards"])._before_regards(plan["body"], answers_text(c, pts))
    else:
        subject, body = _answer_mail(o, c, pts, user)
    return T.TemplateResponse(request, "client_send.html", ctx(user, o=o, c=c, pts=pts, yes=yes, to=plan["to"], subject=subject, body=body,
                                                               nextrev=plan["next"], mail_on=plan["mail_on"], tab="p%d" % c["l"].no))


@router.post("/orders/{ref}/client/{aid}/send")
def send(request: Request, ref: str, aid: int, user=User):
    """Send to client, after the check page: the answers, and the next revision when a point was accepted."""
    from . import viewer, issuing, portal
    from .app import ai_accept, _shown
    from .clients import reissue
    o = load(ref)
    c = _card(o, aid)
    no = c["l"].no
    if not c["open"]:
        raise HTTPException(400, "This request is closed: it was answered or the drawing sent again")
    why, pts, yes, plan = _ready_to_send(request, o, c, user)
    if why:
        return _back(ref, no, why)
    if not yes:                                                         # nothing to change: the answers only, no new revision
        subject, body = _answer_mail(o, c, pts, user)
        base, failed = portal.base_url(request), []
        for e in plan["to"]:
            try:
                issuing.send([e], [], subject, portal.personal_body(body, portal.link_for(e, o.id, base)))
            except RuntimeError as x:
                failed.append(str(x))
        _log(o, aid, "answered", _answers(pts), user, "Product %d: answers sent to the client by %s (no new revision)%s: %s" % (
            no, user.name, "; the email could not be sent: " + failed[0] if failed else ", emailed to " + ", ".join(plan["to"]), _answers(pts)))
        return _back(ref, no, "Sent to the client. No new revision: nothing was changed." + (" The email could not be sent; the answer shows on the portal." if failed else ""))
    l = c["l"]
    if getattr(l, "ai_waiting", False):                                 # a waiting change: accepted when its checks pass
        from sqlalchemy import select
        with db.Session() as s:
            tr = s.scalars(select(db.AiTurn).where(db.AiTurn.line_id == l.id, db.AiTurn.status == "trial").order_by(db.AiTurn.id.desc())).first()
        if tr is None or not viewer.all_pass(tr.files.get("checks")) or tr.shown != _shown(l)["key"]:
            return _back(ref, no, "A change in the chat has not passed its checks: change it or Undo it first")
        try:
            ai_accept(ref, no, tr.id, user=user)
        except HTTPException as e:
            return _back(ref, no, str(e.detail))
        o = load(ref)
        c = _card(o, aid)
        why, pts, yes, plan = _ready_to_send(request, o, c, user)
        if why:
            return _back(ref, no, why)
    _log(o, aid, "decision", _answers(pts), user, "Product %d: answers to the client by %s: %s" % (no, user.name, _answers(pts)))
    try:
        reissue(request, ref, aid, user=user, answers=answers_text(c, pts))
    except HTTPException as e:
        from sqlalchemy import select
        with db.Session() as s:                                         # not sent: the answers are taken back
            a_ = s.scalars(select(db.ClientAction).where(db.ClientAction.approval_id == aid, db.ClientAction.kind == "decision").order_by(db.ClientAction.id.desc())).first()
            if a_ is not None:
                s.delete(a_)
                s.commit()
        return _back(ref, no, str(e.detail))
    o2 = load(ref)
    l2 = next(x for x in o2.lines if x.no == no)
    return _back(ref, no, "Sent to the client as Rev %s." % l2.last_rev.rev)
