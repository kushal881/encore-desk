"""v5 N12 (mockup v5, Quotation > Client approval): the desk's side of the client's answers.

List: tiles Sent / Approved / Changes asked / Waiting (each a filter), the rule "production can start once the client approves
every drawing", a table of the drawings sent, and "Record an approval" for an approval given outside the portal: which drawings,
who, how and the proof (needed).
One drawing: the client's points as numbered pins on the drawing and a list beside it. Each point: Accept change, Don't accept,
or Edit (accepted as edited); Select all / Accept ticked / Don't accept ticked. "Make Rev B" waits until every point is decided:
the accepted points (as edited) go to the product's change panel (Accept / Undo and the checks still apply, then the drawing is
sent again as the next revision); the reason for the points not accepted is sent to the client.
"""
import datetime, os, re
from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from . import db, engines, issuing, storage
from .app import T, User, ctx, load, _current, _approval_of
from .clients import cards, _card, _log

router = APIRouter()
FILTERS = (("all", "Sent"), ("approved", "Approved"), ("changes", "Changes asked"), ("waiting", "Waiting"))


def _rows(o):
    out = []
    for c in cards(o):
        n = len(c["marks"])
        out.append(dict(c=c, key=c["status"], text="Approved" if c["status"] == "approved" else
                        ("%d change%s asked" % (n, "" if n == 1 else "s") if n else "Changes asked") if c["status"] == "changes" else "Waiting",
                        cls="ok" if c["status"] == "approved" else "ask" if c["status"] == "changes" else "dim"))
    return out


@router.get("/orders/{ref}/review", response_class=HTMLResponse)
def review(request: Request, ref: str, f: str = "all", msg: str = "", user=User):
    o = load(ref)
    rows = _rows(o)
    f = f if f in dict(FILTERS) else "all"
    shown = [r for r in rows if f == "all" or r["key"] == f]
    left = [r for r in rows if r["key"] != "approved"]
    counts = {k: (len(rows) if k == "all" else sum(1 for r in rows if r["key"] == k)) for k, _ in FILTERS}
    from .portalmsg import general                                    # v5 N21: the client's general messages, answered here
    return T.TemplateResponse(request, "review.html", ctx(user, o=o, tab="review", rows=shown, all_rows=rows, counts=counts, f=f, cmsgs=general(o),
                                                         filters=FILTERS, left=len(left), msg=msg))


def _point(m):
    return dict(id=m.id, no=m.client_no or m.no, text=m.label, x=m.x, y=m.y, by=(m.by or "").replace("Client: ", ""), at=m.at,
                decision=m.decision, edited=m.decision_text, decided_by=m.decided_by)


@router.get("/orders/{ref}/review/{aid}", response_class=HTMLResponse)
def one(request: Request, ref: str, aid: int, msg: str = "", user=User):
    o = load(ref)
    c = _card(o, aid)
    pts = [_point(m) for m in c["marks"]]
    left = sum(1 for p in pts if not p["decision"])
    return T.TemplateResponse(request, "review_one.html", ctx(user, o=o, tab="review", c=c, pts=pts, left=left, msg=msg, nextrev=chr(ord(c["r"].rev or "A") + 1),
                                                             src="/orders/%s/view/%d?rev=%d" % (ref, c["l"].no, c["r"].id)))


@router.post("/orders/{ref}/review/{aid}/decide")
def decide(ref: str, aid: int, ids: str = Form(""), decision: str = Form(""), text: str = Form(""), user=User):
    """decision: accepted | not | edited (one point, with its edited text). ids: comma separated mark ids (ticked points)."""
    o = load(ref)
    c = _card(o, aid)
    if decision not in ("accepted", "not", "edited", ""):
        raise HTTPException(400)
    want = {int(x) for x in re.findall(r"\d+", ids)}
    mine = {m.id for m in c["marks"]}
    if not want or not want <= mine:
        return RedirectResponse("/orders/%s/review/%d?msg=%s" % (ref, aid, "Tick the changes first"), status_code=303)
    if decision == "edited" and not " ".join(text.split()):
        return RedirectResponse("/orders/%s/review/%d?msg=%s" % (ref, aid, "The edited change cannot be empty"), status_code=303)
    if c["status"] != "changes" or not c["open"]:
        raise HTTPException(400, "This request is closed: the drawing was sent again or the request answered")
    with db.Session() as s:
        for mid in want:
            m = s.get(db.Mark, mid)
            m.decision, m.decided_by = decision, user.name if decision else ""
            m.decision_text = " ".join(text.split())[:2000] if decision == "edited" else ""
        s.commit()
    return RedirectResponse("/orders/%s/review/%d#points" % (ref, aid), status_code=303)


@router.post("/orders/{ref}/review/{aid}/rev")
def make_rev(ref: str, aid: int, why: str = Form(""), user=User):
    """Make Rev B: every point decided; the accepted ones go to the change panel; the client is told why the others were not."""
    o = load(ref)
    c = _card(o, aid)
    pts = [_point(m) for m in c["marks"]]
    if any(not p["decision"] for p in pts):
        return RedirectResponse("/orders/%s/review/%d?msg=%s" % (ref, aid, "Decide every change first"), status_code=303)
    nots = [p for p in pts if p["decision"] == "not"]
    if nots and not why.strip():
        return RedirectResponse("/orders/%s/review/%d?msg=%s" % (ref, aid, "Say why some changes were not accepted"), status_code=303)
    yes = ["%d. %s" % (p["no"], p["edited"] if p["decision"] == "edited" else p["text"]) for p in pts if p["decision"] in ("accepted", "edited")]
    if nots:
        from .clients import reply as _reply
        _reply(ref, aid, text="Not accepted: %s. %s" % (", ".join(str(p["no"]) for p in nots), why.strip()), kind="reply", user=user)
    if yes:
        from .clients import apply_change
        apply_change(ref, aid, text="; ".join(yes), user=user)                # the change panel: trial, checks, Accept / Undo
        return RedirectResponse("/orders/%s/view/%d#waitbar" % (ref, c["l"].no), status_code=303)
    from .clients import reply as _reply
    _reply(ref, aid, text=why.strip() or "No change made.", kind="reject", user=user)     # nothing accepted: the drawing stays
    return RedirectResponse("/orders/%s/review/%d" % (ref, aid), status_code=303)


@router.post("/orders/{ref}/review/record")
async def record(request: Request, ref: str, user=User):
    """An approval given outside the portal: the drawings ticked, who, how and the proof (needed) - one approval each."""
    form = await request.form()
    o = load(ref)
    pairs = {r.id: (l, r) for l, r in _current(o)}
    rids = [int(x) for x in form.getlist("rid") if str(x).isdigit() and int(x) in pairs]
    name, how = (form.get("name") or "").strip(), (form.get("how") or "email")[:40]
    proof = form.get("proof")
    data = await proof.read() if proof is not None and getattr(proof, "filename", "") else b""
    back = "/orders/%s/review?msg=%s"
    if not rids:
        return RedirectResponse(back % (ref, "Tick the drawings first"), status_code=303)
    if not name:
        return RedirectResponse(back % (ref, "Enter who approved"), status_code=303)
    if not data:
        return RedirectResponse(back % (ref, "Attach the proof: email, screenshot or signed print"), status_code=303)
    safe = re.sub(r"[^\w.\-]+", "_", proof.filename)[-80:]
    path = os.path.join(engines.FILES, str(o.id), "approvals", "set-%d-%s" % (int(datetime.datetime.now().timestamp()), safe))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, "wb").write(data)
    with db.Session() as s:
        for rid in rids:
            l, r = pairs[rid]
            if _approval_of(r) is not None and _approval_of(r).outcome == "approved":
                continue
            pdf = storage.local(r.files.get("pdf"))
            s.add(db.Approval(order_id=o.id, revision_id=r.id, outcome="approved", name=name[:200], how=how, on=datetime.date.today().isoformat(),
                              note=(form.get("note") or "").strip()[:2000], proof=path, proof_name=proof.filename[:200],
                              pdf_sha256=issuing.fingerprint(pdf) if pdf else "", by=user.name))
        s.add(db.Message(order_id=o.id, who="desk", text="Approval recorded by %s: %d drawing%s approved by %s (%s)." % (
            user.name, len(rids), "" if len(rids) == 1 else "s", name, how)))
        s.commit()
    from .app import all_approved_step
    all_approved_step(ref, user.name, "recorded on Client approval")
    return RedirectResponse("/orders/%s/review" % ref, status_code=303)
