"""v5 N12 (mockup v5, Quotation > Client approval): the desk's side of the client's answers.

List: tiles Sent / Approved / Changes asked / Waiting (each a filter), the rule "production can start once the client approves
every drawing", a table of the drawings sent, and "Record an approval" for an approval given outside the portal: which drawings,
who, how and the proof (needed).
One drawing: v5 N30 (Kushal 8-Dec-2026): opens the product chat, where each point is decided and the drawing sent again
(desk/clientchat.py). "Make Rev B" and the separate points page are gone.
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


@router.get("/orders/{ref}/review/{aid}")
def one(ref: str, aid: int, user=User):
    """v5 N30: one drawing's change request is answered in the product chat (drawing page, #client)."""
    o = load(ref)
    c = _card(o, aid)
    return RedirectResponse("/orders/%s/view/%d#client" % (ref, c["l"].no), status_code=303)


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
