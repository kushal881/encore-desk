"""v5 N13: "I'm not sure" -> a plain explanation -> Ask someone (Kushal or Sushil).

On the Product screen every open question and every build-check item has "I'm not sure". It opens a short explanation in
plain words and an "Ask someone" box. The ask is listed for Kushal and Sushil under Approvals > Questions from the team; their
answer comes back to the product's chat. For a red build-check item they can also keep it as it is from there (the only people
who may). Nobody else answers; nothing is sent to the client.
"""
from fastapi import APIRouter, Form, HTTPException
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from . import db

router = APIRouter()

EXPLAIN = {
    "Board size": "A board comes 2440 x 1830; after trimming its edges a part can be at most 2420 x 1810. A bigger part has to be split "
                  "into two, or made from two boards joined.",
    "Shelf span": "An 18 mm shelf wider than about 900 mm can sag under files over time. A partition in the middle, or a thicker "
                  "shelf, stops that.",
    "Stability": "If the top sticks out far past its legs, or a tall unit is shallow, it can tip when someone leans on it or opens "
                 "drawers. Moving the legs out or fixing the unit to the wall makes it safe.",
    "Clash": "Two parts are drawn in the same space. One of them has to move, or be made smaller.",
    "No clash": "Two parts are drawn in the same space. One of them has to move, or be made smaller.",
    "Isometric not a true view": "In the 3D view a part at the back is drawn over a part in front. The client would see a wrong picture.",
    "Joinery": "Two fittings (for example a hinge and a minifix) would be drilled into the same place, or a joint has no fitting. "
               "The drilling has to move.",
    "Metal shop": "The metal frame's cut list or steps could not be made cleanly for one member. The frame needs a look before cutting.",
}
QUESTION = ("This choice changes how the product is built or how it looks, so the drawing cannot guess it. If the quotation or "
            "the client does not say, Kushal or Sushil can decide.")


def explain(kind, title=""):
    return EXPLAIN.get(title, "The desk found something that needs a decision before this drawing is sent.") if kind == "b" else QUESTION


def for_line(ref, no):
    with db.Session() as s:
        return s.scalars(select(db.HelpAsk).where(db.HelpAsk.order_ref == ref, db.HelpAsk.line_no == no).order_by(db.HelpAsk.id)).all()


def open_asks():
    with db.Session() as s:
        return s.scalars(select(db.HelpAsk).where(db.HelpAsk.answer == "").order_by(db.HelpAsk.id)).all()


def _admin(user):
    from .bridge import _is_admin
    return _is_admin(user)


from .app import User, load, _view_url   # noqa: E402  (imported at the end of app.py, as aibridge is)


@router.post("/orders/{ref}/view/{no}/ask")
def ask(ref: str, no: int, about: str = Form(...), topic: str = Form(""), note: str = Form(""), user=User):
    """Ask Kushal or Sushil about one question or build-check item of this product. One open ask per item."""
    about, topic = about.strip()[:220], topic.strip()[:2000]
    if not about.startswith(("q:", "b:")) or not topic:
        raise HTTPException(400, "Say what you are not sure about.")
    o = load(ref)
    if not any(l.no == no for l in o.lines):
        raise HTTPException(404)
    with db.Session() as s:
        if not s.scalar(select(db.HelpAsk).where(db.HelpAsk.order_ref == ref, db.HelpAsk.line_no == no, db.HelpAsk.about == about,
                                                  db.HelpAsk.answer == "")):
            s.add(db.HelpAsk(order_ref=ref, line_no=no, about=about, topic=topic, note=note.strip()[:2000], asked_by=user.name))
            s.add(db.Message(order_id=o.id, who="desk", text="Product %d: %s asked Kushal or Sushil: %s%s" % (no, user.name, topic[:200], (" (" + note.strip()[:200] + ")") if note.strip() else "")))
            s.commit()
    return RedirectResponse(_view_url(ref, no) + "#help", status_code=303)


@router.post("/approvals/help/{hid}")
def answer(hid: int, text: str = Form(""), keep: str = Form(""), user=User):
    """Kushal or Sushil answers. keep=1 on a red build-check item also keeps it as it is (only they may)."""
    if not _admin(user):
        raise HTTPException(403, "Only Kushal or Sushil answer these.")
    text = text.strip()
    if not text and not keep:
        raise HTTPException(400, "Type the answer.")
    with db.Session() as s:
        h = s.get(db.HelpAsk, hid)
        if h is None:
            raise HTTPException(404)
        ref, no, about = h.order_ref, h.line_no, h.about
    if keep and about.startswith("b:"):
        from . import buildcheck
        l = next((x for x in load(ref).lines if x.no == no), None)
        if l is not None:
            buildcheck.ack(l, about[2:], user, True)
        text = text or "Keep it as it is."
    with db.Session() as s:
        h = s.get(db.HelpAsk, hid)
        h.answer, h.answered_by, h.answered_at = text[:4000], user.name, db.now()
        o = s.scalar(select(db.Order).where(db.Order.source_ref == ref))
        if o is not None:
            s.add(db.Message(order_id=o.id, who="desk", text="Product %d: %s answered %s: %s" % (no, user.name, h.asked_by, text[:300])))
        s.commit()
    return RedirectResponse("/approvals#help", status_code=303)
