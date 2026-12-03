"""Read this sketch (issue #95 "sketch to drawing", placed on the drawing page by #103 part 6, Kushal 30-Nov-2026).

On a client reference picture (#72) of a product, "Read this sketch" runs five steps in the right-hand panel of the drawing page:
  1. Read: the AI lists what it sees in plain words ("Run A: 600 + 800 + 800 + 800 = 3000") and marks what it could not read.
  2. Ask: one question per open point, with options; where the sizes don't add up it asks which one is right. Anything the
     sketch doesn't say comes from Encore's standards and is shown as "assumed". It never guesses.
  3. Confirm: the designer sees the full list, can correct any line, and confirms. Nothing is drawn before.
  4. Draw: when the engine knows the product, the AI changes values in the product file and the engine draws (the usual AI
     change, waiting for Accept); otherwise it becomes an AI bridge drawing (issue #95).
  5. Compare: the sketch beside the drawing; every size read from the sketch is ticked off against the drawing (found on it,
     or ticked by hand after looking). A size not ticked blocks issuing.
The AI never draws a PDF and never changes engine code. Routes are kept here; app.py includes this router at its end."""
import base64, io
from fastapi import APIRouter, Form, HTTPException
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from . import assistant, bridge, bridgecheck, db, engines, references, storage
from .app import User, load, _view_url

router = APIRouter()
OPEN = ("asking", "confirm", "confirmed")
TOL = 2                                                                  # mm: a sketch size counts as on the drawing within this


def current(line_id):
    """The product's latest sketch reading (not cancelled), or None."""
    with db.Session() as s:
        return s.scalars(select(db.SketchRead).where(db.SketchRead.line_id == line_id, db.SketchRead.status != "cancelled")
                         .order_by(db.SketchRead.id.desc())).first()


def open_questions(sr):
    return [k for k, q in enumerate(sr.questions or []) if not (q.get("answer") or "").strip()]


def unclear(sr):
    return [k for k, x in enumerate(sr.lines or []) if x.get("unclear")]


def sized(sr):
    """Lines that carry a size: the ones the compare ticks off."""
    return [k for k, x in enumerate(sr.lines or []) if (x.get("value") or 0) >= 10]


def unticked(sr):
    return [k for k in sized(sr) if not (sr.ticks or {}).get(str(k))]


def blocking(l):
    """Why the product cannot be issued because of a sketch compare, or "" (used by the issue check)."""
    sr = current(l.id)
    if sr is None or sr.status != "drawn":
        return ""
    left = unticked(sr)
    if not left:
        return ""
    return "the sketch compare is not finished: %s not ticked off against the drawing" % ", ".join(
        "%g" % sr.lines[k]["value"] for k in left[:6])


def _line(ref, no):
    o = load(ref)
    l = next((x for x in o.lines if x.no == no), None)
    if l is None:
        raise HTTPException(404)
    return o, l


def _allowed(o, l, user):
    if not bridge._may_upload(user):
        raise HTTPException(403, "Only designers, coordinators and administrators can read a sketch into a drawing")
    if l.cancelled_at:
        raise HTTPException(400, "Product %d was cancelled" % l.no)
    why = bridge._locked(o, l)
    if why:
        raise HTTPException(400, why + " Reading a sketch into it needs a new revision first.")


def _image(r):
    """The reference picture for the AI: (media type, base64), at most 1568 px."""
    from PIL import Image
    path = storage.local(r.path)
    if not path:
        raise HTTPException(400, "The sketch file could not be opened")
    try:
        im = Image.open(path); im = im.convert("RGB"); im.thumbnail((1568, 1568))
    except Exception:                                                    # noqa: BLE001
        raise HTTPException(400, "This file is not a picture the AI can read. Upload the sketch as a photo (jpg or png).")
    buf = io.BytesIO(); im.save(buf, "JPEG", quality=85)
    return "image/jpeg", base64.b64encode(buf.getvalue()).decode()


def _back(ref, no):
    return RedirectResponse(_view_url(ref, no) + "#sketchbox", status_code=303)


def _sr(l, sid):
    with db.Session() as s:
        sr = s.get(db.SketchRead, sid)
    if sr is None or sr.line_id != l.id:
        raise HTTPException(404)
    return sr


@router.post("/orders/{ref}/sketch/{no}/{rid}/read")
def read(ref: str, no: int, rid: int, user=User):
    """Step 1 and 2: the AI reads the sketch, lists what it sees and asks about what it could not read."""
    o, l = _line(ref, no)
    _allowed(o, l, user)
    with db.Session() as s:
        r = s.get(db.Reference, rid)
    if r is None or r.order_id != o.id or r.line_no not in (0, no):
        raise HTTPException(404, "There is no such client reference on this product")
    if r.kind != "image":
        raise HTTPException(400, "Only a picture can be read (a photo or a scan as jpg / png)")
    if not assistant.configured():
        raise HTTPException(400, "The AI is not switched on yet (no API key in Railway), so it cannot read the sketch.")
    model = ((l.drawing.spec or {}).get("model") if l.drawing is not None and l.drawing.engine_version != bridge.BRIDGE else None) or None
    edir, _ = engines.dir_for(l.engine_for)
    product = dict(product="Product %d" % l.no, name=l.name.split("(")[0].strip(), family=l.read["family"], qty=l.qty,
                   description=(l.description or "")[:1500], issued=("Rev %s" % l.last_rev.rev) if l.last_rev else "not issued")
    try:
        got = assistant.sketch_read(_image(r), product, model, edir)
    except RuntimeError as e:
        raise HTTPException(400, str(e))
    qs = [dict(q, answer="") for q in got["questions"]]
    asked = " ".join(q["text"].lower() for q in qs)
    for x in got["lines"]:                                               # never a guess: an unread line is always a question
        if x["unclear"] and x["text"].lower()[:30] not in asked:
            qs.append(dict(text="What does the sketch say here: %s?" % x["text"], options=[], answer=""))
    if not got["lines"]:
        qs.append(dict(text="Nothing could be read on this sketch. Is it the right picture? Upload a clearer photo, or type the sizes.", options=[], answer=""))
    with db.Session() as s:
        for x in s.scalars(select(db.SketchRead).where(db.SketchRead.line_id == l.id, db.SketchRead.status.in_(OPEN))):
            x.status = "cancelled"                                       # one reading open per product
        sr = db.SketchRead(line_id=l.id, reference_id=rid, lines=[dict(x, fixed_by="") for x in got["lines"]], questions=qs,
                           assumptions=got["assumptions"], engine=got["engine"], summary=got["summary"],
                           status="asking" if qs else "confirm", by=user.name)
        s.add(sr)
        s.add(db.Message(order_id=o.id, who="desk", text="Product %d: sketch %s read by the AI for %s (%d lines, %d questions)." % (
            no, r.name, user.name, len(got["lines"]), len(qs))))
        s.commit()
    return _back(ref, no)


@router.post("/orders/{ref}/sketch/{no}/job/{sid}/answer")
def answer(ref: str, no: int, sid: int, k: int = Form(...), value: str = Form(""), typed: str = Form(""), user=User):
    """One answer (an option or typed). An empty answer keeps the question open."""
    o, l = _line(ref, no)
    _allowed(o, l, user)
    sr = _sr(l, sid)
    if sr.status not in ("asking", "confirm") or not 0 <= k < len(sr.questions or []):
        raise HTTPException(400, "This reading is not waiting for answers")
    value = " ".join((typed or value or "").split())[:300]
    with db.Session() as s:
        x = s.get(db.SketchRead, sid)
        qs = [dict(q) for q in x.questions]
        if value:
            qs[k]["answer"] = value
        x.questions = qs
        x.status = "confirm" if not open_questions(x) else "asking"
        s.commit()
    return _back(ref, no)


@router.post("/orders/{ref}/sketch/{no}/job/{sid}/line/{k}")
def correct(ref: str, no: int, sid: int, k: int, text: str = Form(""), value: str = Form(""), user=User):
    """Step 3: the designer corrects one line of the list (its words and its size). It is no longer unclear."""
    o, l = _line(ref, no)
    _allowed(o, l, user)
    sr = _sr(l, sid)
    if sr.status not in ("asking", "confirm") or not 0 <= k < len(sr.lines or []):
        raise HTTPException(400, "This list can no longer be changed: read the sketch again")
    text = " ".join((text or "").split())[:300]
    if not text:
        raise HTTPException(400, "A line cannot be empty")
    v = (value or "").strip()
    try:
        num = float(v) if v else 0.0
    except ValueError:
        raise HTTPException(400, "The size must be a number in mm, or left empty")
    if num < 0 or num > 20000:
        raise HTTPException(400, "The size must be between 0 and 20000 mm")
    with db.Session() as s:
        x = s.get(db.SketchRead, sid)
        ls = [dict(y) for y in x.lines]
        ls[k].update(text=text, value=num, unclear=False, fixed_by=user.name)
        x.lines = ls
        s.commit()
    return _back(ref, no)


@router.post("/orders/{ref}/sketch/{no}/job/{sid}/confirm")
def confirm(ref: str, no: int, sid: int, user=User):
    """Step 3: the list is right. Nothing is drawn before this."""
    o, l = _line(ref, no)
    _allowed(o, l, user)
    sr = _sr(l, sid)
    if sr.status not in ("asking", "confirm"):
        raise HTTPException(400, "This reading is not waiting to be confirmed")
    if open_questions(sr):
        raise HTTPException(400, "Answer the open questions first")
    if unclear(sr):
        raise HTTPException(400, "Correct the lines that could not be read first")
    if not sr.lines:
        raise HTTPException(400, "Nothing was read: read a clearer sketch")
    with db.Session() as s:
        x = s.get(db.SketchRead, sid); x.status = "confirmed"
        s.add(db.Message(order_id=o.id, who="desk", text="Product %d: sketch reading confirmed by %s." % (no, user.name)))
        s.commit()
    return _back(ref, no)


def request_text(sr):
    """What is drawn: the confirmed list, the answers and the assumptions, as one request."""
    out = ["Draw it as the client's sketch shows (confirmed by the designer):"] + ["- " + x["text"] for x in sr.lines or []]
    qa = [(q["text"], q["answer"]) for q in sr.questions or [] if (q.get("answer") or "").strip()]
    if qa:
        out.append("Answers: " + "; ".join("%s %s" % p for p in qa))
    if sr.assumptions:
        out.append("Assumed from Encore's standards: " + "; ".join(sr.assumptions))
    return "\n".join(out)


@router.post("/orders/{ref}/sketch/{no}/job/{sid}/draw")
def draw(ref: str, no: int, sid: int, user=User):
    """Step 4: an engine product gets an AI change of its product file (the engine draws it, waiting for Accept); anything
    else becomes an AI bridge drawing."""
    from . import aibridge
    from .app import ai_ask, _shown
    o, l = _line(ref, no)
    _allowed(o, l, user)
    sr = _sr(l, sid)
    if sr.status != "confirmed":
        raise HTTPException(400, "Confirm the list first: nothing is drawn before it is confirmed")
    text = request_text(sr)
    d = l.drawing
    on_engine = bool(sr.engine and d is not None and d.status == "preview" and d.engine_version != bridge.BRIDGE and not _shown(l)["failed"])
    route, turn_id, job_id, err = ("engine" if on_engine else "bridge"), 0, 0, ""
    try:
        if on_engine:
            ai_ask(ref, no, text=text[:3900], marker=0, use_refs="", user=user)
            with db.Session() as s:
                tr = s.scalars(select(db.AiTurn).where(db.AiTurn.line_id == l.id).order_by(db.AiTurn.id.desc())).first()
            turn_id = tr.id if tr else 0
            if tr is not None and tr.kind != "change":
                err = "The desk could not draw what the sketch shows: use the AI drawing box (Ask the AI to draw it)."
        else:
            with db.Session() as s:
                kind, _, _ = aibridge._base(s, o, l)
            with db.Session() as s:
                for j in s.scalars(select(db.BridgeJob).where(db.BridgeJob.line_id == l.id, db.BridgeJob.status.in_(aibridge.OPEN))):
                    j.status = "cancelled"
                j = db.BridgeJob(line_id=l.id, kind=kind, request=text[:4000], questions=[], assumptions=list(sr.assumptions or []),
                                 said=sr.summary or "From the client's sketch", status="ready", by=user.name)
                s.add(j); s.commit(); job_id = j.id
            aibridge.draw(ref, no, job_id, user=user)
            with db.Session() as s:
                j = s.get(db.BridgeJob, job_id)
            if j.status != "drawn":
                err = j.error or "The AI drawing could not be made"
    except HTTPException as e:
        err = str(e.detail)
    with db.Session() as s:
        x = s.get(db.SketchRead, sid)
        x.route, x.turn_id, x.job_id, x.error = route, turn_id, job_id, err[:1000]
        x.status = "failed" if err else "drawn"
        if not err:
            x.ticks = auto_ticks(x, _drawn(l.id, x))
        s.commit()
    return _back(ref, no)


def _drawn(line_id, sr):
    """What the sketch is compared with: (dxf path, blocks). Engine route: the AI change's drawing; bridge route: the bridge drawing."""
    with db.Session() as s:
        if sr.route == "engine" and sr.turn_id:
            tr = s.get(db.AiTurn, sr.turn_id)
            return (tr.files or {}).get("dxf") if tr else None, []
        line = s.get(db.OrderLine, line_id)
        d = line.drawing if line else None
        if d is None:
            return None, []
        return (d.files or {}).get("dxf"), ((d.spec or {}).get("model") or {}).get("blocks") or []


def found_sizes(dxf, blocks):
    have = set(bridgecheck._distances(blocks)) if blocks else set()
    dims = bridgecheck.dimensions(dxf) if dxf else None
    return have | set(dims or ())


def auto_ticks(sr, drawn):
    """Every sized line found on the drawing (a dimension line, or a drawn size of a bridge drawing) is ticked "drawing"."""
    have = found_sizes(*drawn)
    t = dict(sr.ticks or {})
    for k in sized(sr):
        if any(abs(sr.lines[k]["value"] - h) <= TOL for h in have):
            t[str(k)] = "drawing"
    return t


@router.post("/orders/{ref}/sketch/{no}/job/{sid}/tick/{k}")
def tick(ref: str, no: int, sid: int, k: int, user=User):
    """Step 5: a size checked on the drawing by eye (not found by the desk) is ticked by hand; the name is recorded."""
    o, l = _line(ref, no)
    _allowed(o, l, user)
    sr = _sr(l, sid)
    if sr.status != "drawn" or k not in sized(sr):
        raise HTTPException(400, "There is no such size to tick")
    with db.Session() as s:
        x = s.get(db.SketchRead, sid)
        t = dict(x.ticks or {}); t[str(k)] = t.get(str(k)) or user.name
        x.ticks = t
        s.add(db.Message(order_id=o.id, who="desk", text="Product %d: sketch size %g checked on the drawing by %s." % (no, x.lines[k]["value"], user.name)))
        s.commit()
    return _back(ref, no)


@router.post("/orders/{ref}/sketch/{no}/job/{sid}/cancel")
def cancel(ref: str, no: int, sid: int, user=User):
    o, l = _line(ref, no)
    _allowed(o, l, user)
    sr = _sr(l, sid)
    with db.Session() as s:
        s.get(db.SketchRead, sid).status = "cancelled"; s.commit()
    return _back(ref, no)


def box(l):
    """What the sketch box on the drawing page shows, or None."""
    sr = current(l.id)
    if sr is None:
        return None
    with db.Session() as s:
        r = s.get(db.Reference, sr.reference_id)
    return dict(sr=sr, ref=r, open=open_questions(sr), unclear=unclear(sr), sized=sized(sr), left=unticked(sr) if sr.status == "drawn" else [])
