"""Layout tool (issues #102 / #103), step 1: the client's floor plan in, read, and on screen.

- The plan comes from New project ("Client floor plan (.dwg) or sketch" + "This project needs a layout") or from the Layout tab.
- The file is kept as a client reference (#72, private storage). A .dwg is converted to .dxf on the server (LibreDWG);
  if that fails, the designer is told plainly and can upload a .dxf instead.
- A .dxf is read by desk/plan.py: walls, partitions, glass, doors with swings, windows, columns, beams, rooms with names.
- A sketch (photo / PDF) is read by the AI into rooms with sizes: it asks about what it cannot read, never guesses.
- Anything unclear is a question; nothing goes on to the next step until the designer confirms "The plan is right".
Later steps (rooms and site sizes, brief per room, furniture, approve and send) come in the next PRs.
Routes are kept here, apart from app.py; app.py includes this router at its end."""
import json, os, shutil
from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import select
from . import assistant, auth, db, engines, plan as planmod, references, standards, storage
from .app import T, User, ctx, load

router = APIRouter()
STEPS = (("plan", "Floor plan"), ("rooms", "Rooms"), ("brief", "Brief"), ("furniture", "Furniture"), ("check", "Check"), ("approval", "Client approval"))
AT = {"plan": 0, "rooms": 1, "brief": 2, "furniture": 3, "check": 3, "approval": 4}   # the step each one needs reached (v5: Check after Furniture)
PLAN_EXT = (".dwg", ".dxf", ".jpg", ".jpeg", ".png", ".pdf")


def current(order_id):
    """The order's latest layout, or None."""
    with db.Session() as s:
        return s.scalars(select(db.Layout).where(db.Layout.order_id == order_id).order_by(db.Layout.id.desc())).first()


def has_layout(o):
    """The project has a layout started: a plan, or "needs a layout" was ticked."""
    return bool(getattr(o, "needs_layout", False)) or current(o.id) is not None


def gate(o):
    """v5 N29 (Kushal 5-Dec-2026): the layout comes before the product drawings go to the client.
    -> "approved" (the client approved it) | "none" (marked "No layout needed") | "open" (a layout not approved yet: sending
    waits) | "missing" (no layout and not marked: the Send page asks, old orders still send)."""
    if getattr(o, "no_layout", ""):
        return "none"
    lay = current(o.id)
    if lay is None:
        return "missing"
    return "approved" if lay.status == "approved" or lay.client_ok else "open"     # Kushal 06-Dec-2026: a warning only, never a stop


T.env.globals["has_layout"] = has_layout
T.env.globals["layout_gate"] = gate


def _may(user):
    return references.may_upload(user)


def take_plan(o, name, data, user):
    """Keeps the client's plan as a client reference and reads it. -> the Layout (a new revision of the plan step)."""
    ext = os.path.splitext(name or "")[1].lower()
    if ext not in PLAN_EXT:
        raise HTTPException(400, "The floor plan must be a .dwg or .dxf drawing, or a sketch as a photo (jpg, png) or PDF")
    ref = references.add(o, 0, name, data, "Client floor plan", user.name)
    lay = db.Layout(order_id=o.id, reference_id=ref.id, source_kind="dwg" if ext == ".dwg" else "dxf" if ext == ".dxf" else "sketch", by=user.name)
    folder = os.path.join(engines.FILES, str(o.id), "layout")
    os.makedirs(folder, exist_ok=True)
    src = storage.local(ref.path) or ref.path
    try:
        if ext == ".dwg":
            lay.dxf_path = planmod.dwg_to_dxf(src, folder, name="plan-%d.dxf" % ref.id)
        elif ext == ".dxf":
            lay.dxf_path = os.path.join(folder, "plan-%d.dxf" % ref.id); shutil.copy(src, lay.dxf_path)
        if lay.dxf_path:
            lay.plan, qs = planmod.read_dxf(lay.dxf_path, table=standards.layer_table())
            lay.questions = [dict(q, answer="") for q in qs]
        else:
            lay.plan, lay.questions = read_sketch(o, src, ext)
    except (RuntimeError, ValueError) as e:
        lay.error, lay.plan, lay.questions = str(e)[:500], {}, []
    with db.Session() as s:
        od = s.get(db.Order, o.id)
        od.needs_layout = True
        s.add(lay)
        s.add(db.Message(order_id=o.id, who="desk", text="Client floor plan %s added by %s%s." % (
            name, user.name, (": " + planmod.summary(lay.plan)) if lay.plan.get("rooms") is not None and not lay.error else " (%s)" % lay.error if lay.error else "")))
        s.commit(); s.refresh(lay); s.expunge(lay)
    return lay


SKETCH_SCHEMA = {"type": "object", "properties": {
    "rooms": {"type": "array", "items": {"type": "object", "properties": {"name": {"type": "string"}, "w": {"type": "number"}, "l": {"type": "number"},
                                                                       "unclear": {"type": "boolean"}},
                                         "required": ["name", "w", "l", "unclear"], "additionalProperties": False}},
    "questions": {"type": "array", "items": {"type": "object", "properties": {"text": {"type": "string"}, "options": {"type": "array", "items": {"type": "string"}}},
                                             "required": ["text", "options"], "additionalProperties": False}}},
    "required": ["rooms", "questions"], "additionalProperties": False}
SKETCH_TASK = """You read a client's hand sketch of a floor plan for an office furniture layout. List each room you can see with its
width (w) and length (l) in mm as written on the sketch. Mark unclear = true where a size or name cannot be read, and NEVER guess it:
ask about it in questions (one point each, options where possible). Where sizes do not add up, ask which one is right."""


def read_sketch(o, path, ext):
    """A sketch into rooms (rectangles side by side, to be checked on the Rooms step). -> (plan, questions)."""
    if not assistant.configured():
        raise RuntimeError("Reading a sketch needs the AI key in Railway. Upload the plan as a .dxf, or enter the rooms by hand on the Rooms step.")
    import base64, io
    from PIL import Image
    if ext == ".pdf":
        import pymupdf
        with pymupdf.open(path) as doc:
            png = doc[0].get_pixmap(dpi=110).tobytes("png")
        im = Image.open(io.BytesIO(png))
    else:
        im = Image.open(path)
    im = im.convert("RGB"); im.thumbnail((1568, 1568)); buf = io.BytesIO(); im.save(buf, "JPEG", quality=85)
    user = [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": base64.b64encode(buf.getvalue()).decode()}},
            {"type": "text", "text": "Project %s for %s. Read this sketch." % (o.source_ref, o.client.name)}]
    r = assistant._call(SKETCH_TASK, user, SKETCH_SCHEMA)
    if "rooms" not in r:
        raise RuntimeError(r.get("answer") or "The sketch could not be read")
    rooms, x, qs = [], 0.0, [dict(key="sketch", text=q["text"], options=q.get("options") or [], answer="") for q in r.get("questions") or []]
    for i, rm in enumerate(r.get("rooms") or [], 1):
        w, l = float(rm.get("w") or 0), float(rm.get("l") or 0)
        unclear = bool(rm.get("unclear") or w <= 0 or l <= 0)
        if unclear:
            qs.append(dict(key="room%d" % i, text="What is the size of %s? It could not be read on the sketch." % (rm.get("name") or "room %d" % i), options=[], answer=""))
            w, l = w or 3000, l or 3000
        rooms.append(dict(id=i, name=(rm.get("name") or "Room %d" % i)[:60], poly=[[x, 0], [x + w, 0], [x + w, l], [x, l]], area_m2=round(w * l / 1e6, 2),
                          w=round(w), l=round(l), from_sketch=True, unclear=unclear))
        x += w + 500
    if not rooms:
        qs.append(dict(key="rooms", text="No rooms could be read on the sketch. Is it a floor plan? Upload a clearer picture or a .dxf.", options=[], answer=""))
    walls = [dict(a=a, b=b, kind="wall") for rm in rooms for a, b in zip(rm["poly"], rm["poly"][1:] + rm["poly"][:1])]
    pts = [p for rm in rooms for p in rm["poly"]] or [[0, 0], [1000, 1000]]
    return dict(units="mm", bbox=[min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)],
                walls=walls, doors=[], windows=[], columns=[], beams=[], rooms=rooms, layers={}, sketch=True), qs


def _lay(o):
    lay = current(o.id)
    if lay is None:
        raise HTTPException(404, "This project has no floor plan yet")
    return lay


def open_questions(lay):
    """Questions that block "The plan is right" (notes such as unnamed rooms, named later on the Rooms step, do not)."""
    return [q for q in lay.questions or [] if not (q.get("answer") or "").strip() and q.get("key") not in ("room_names", "rooms", "wall_layers_done")]


@router.get("/orders/{ref}/layout", response_class=HTMLResponse)
def page(request: Request, ref: str, room: int = 0, step: str = "", item: int = 0, error: str = "", user=User):
    from . import layoutrooms as LR, layoutfurn as LF, furniture as F, layoutapprove as LA, layoutcheck as LC
    o = load(ref)
    lay = current(o.id)
    far = LR.reached(lay)
    if step not in AT or AT[step] > far:                                 # a step not reached yet opens the furthest one reached
        step = LR.ORDER[far]
    rooms = (lay.plan or {}).get("rooms") or [] if lay else []
    rows = LR.rooms(lay) if far >= 1 else []
    sel = next((r for r in rooms if r["id"] == room), None)
    fv = LF.view(lay, rows) if step in ("furniture", "check", "approval") else None
    sitem = next((i for its in fv["by_room"].values() for i in its if i.id == item), None) if fv else None
    if sitem is not None and not room:
        room = next((r.room for r in rows if r.id == sitem.room_id), 0)
    srow = next((r for r in rows if r.room == room), rows[0] if rows and step in ("brief", "furniture") else None)
    if srow is not None and sel is None:
        sel = next((r for r in rooms if r["id"] == srow.room), None)
        room = srow.room
    logs = []
    if rows:
        with db.Session() as s:
            logs = list(s.scalars(select(db.LayoutRoomLog).where(db.LayoutRoomLog.room_id.in_([r.id for r in rows])).order_by(db.LayoutRoomLog.id.desc()).limit(40)))
    names = {r.id: r.name for r in rows}
    return T.TemplateResponse(request, "layout.html", ctx(user, o=o, tab="layout", lay=lay, steps=STEPS, at=AT, checks=LC.rows(lay, rows, fv) if step == "check" else None, lib=LF.photos() if step == "furniture" else {}, step=step, far=far, order=LR.ORDER, rows=rows, srow=srow,
                                                           LR=LR, logs=logs, names=names, locked=bool(lay and lay.status in LR.LOCKED),
                                                           rooms=rooms, sel=sel, error=error[:300],
                                                           fv=fv, sitem=sitem, ap=LA.state(lay, rows) if step == "approval" else None,
                                                           odoo=__import__("desk.layoutout", fromlist=["odoo_list"]).odoo_list(lay, rows) if step == "approval" and LR.reached(lay) >= 4 else [],
                                                           svg=planmod.svg(lay.plan, room, items=LF.svg_items(lay, rows, item, fv["clash"]) if fv else None,
                                                                           outlines=[F.room_box(p, r) for r in rows for p in rooms if p["id"] == r.room and LR.differs(r)],
                                                                           future=LC.future_seats(lay, rows, LF.items(lay), F.clearances())[0] if fv else None)
                                                               if lay and (lay.plan or {}).get("walls") else "",
                                                           summary=planmod.summary(lay.plan) if lay and lay.plan else "", may=_may(user),
                                                           open_q=open_questions(lay) if lay else [], converter=bool(planmod.converter()), dwg_out=planmod.dwg_out_ready()))


@router.post("/orders/{ref}/layout/plan")
async def upload(ref: str, file: UploadFile = File(None), user=User):
    if not _may(user):
        raise HTTPException(403, "Only designers, coordinators, sales and administrators can add a floor plan")
    o = load(ref)
    lay = current(o.id)
    if lay is not None and lay.status in ("sent", "approved", "changes"):
        raise HTTPException(400, "The layout has been sent to the client; a new plan needs a new revision of the layout")
    if file is None or not file.filename:
        raise HTTPException(400, "Choose the floor plan file")
    take_plan(o, file.filename, await file.read(), user)
    return RedirectResponse("/orders/%s/layout" % ref, status_code=303)


@router.post("/orders/{ref}/layout/start")
def start(ref: str, user=User):
    """"This project needs a layout" from the Overview: the Layout tab appears, waiting for the plan."""
    if not _may(user):
        raise HTTPException(403)
    o = load(ref)
    with db.Session() as s:
        s.get(db.Order, o.id).needs_layout = True; s.commit()
    return RedirectResponse("/orders/%s/layout" % ref, status_code=303)


@router.post("/orders/{ref}/layout/site")
def site_facts(ref: str, ceiling: str = Form(""), lift_w: str = Form(""), lift_d: str = Form(""), lift_h: str = Form(""), door_w: str = Form(""),
               wheelchair: str = Form(""), growth: str = Form(""), sprinklers: str = Form(""), user=User):
    """Site facts asked once per project (Kushal 06-Dec-2026): clear height under the beam / false ceiling, lift and door size,
    and whether the client asked for a wheelchair route. Empty = not known (the check asks)."""
    if not _may(user):
        raise HTTPException(403)
    o = load(ref)
    lay = current(o.id)
    if lay is None:
        raise HTTPException(404)
    def mm(v):
        v = (v or "").strip()
        if not v:
            return None
        if not v.isdigit() or not 300 <= int(v) <= 20000:
            raise HTTPException(400, "Give sizes in mm, for example 2700")
        return int(v)
    with db.Session() as s:
        x = s.get(db.Layout, lay.id)
        g = (growth or "").strip().rstrip("%")
        if g and (not g.isdigit() or not 0 <= int(g) <= 50):
            raise HTTPException(400, "Future seats: a percentage from 0 to 50")
        x.site = dict(ceiling=mm(ceiling), lift_w=mm(lift_w), lift_d=mm(lift_d), lift_h=mm(lift_h), door_w=mm(door_w), wheelchair=bool(wheelchair),
                      growth=int(g) if g else 0, sprinklers=bool(sprinklers))
        s.commit()
    return RedirectResponse("/orders/%s/layout?step=check#site" % ref, status_code=303)


@router.post("/orders/{ref}/layout/none")
def no_layout(ref: str, undo: str = Form(""), user=User):
    """v5 N29: "No layout needed" for this order (e.g. a few loose products): the drawings can go to the client. Undo clears it."""
    if not _may(user):
        raise HTTPException(403)
    o = load(ref)
    with db.Session() as s:
        od = s.get(db.Order, o.id)
        od.no_layout = "" if undo else user.name
        s.add(db.Message(order_id=o.id, who="desk", text=("Layout needed again (%s)." if undo else "No layout needed, marked by %s.") % user.name))
        s.commit()
    return RedirectResponse("/orders/%s/layout" % ref, status_code=303)


@router.post("/orders/{ref}/layout/answer")
def answer(ref: str, k: int = Form(...), value: str = Form(""), user=User):
    """One answer. The walls' layer reads the plan again with that layer as walls. An empty answer keeps the question open."""
    o = load(ref)
    lay = _lay(o)
    if lay.status in ("sent", "approved"):
        raise HTTPException(400, "The layout has been sent to the client; its plan no longer changes")
    value = " ".join((value or "").split())[:200]
    if not (0 <= k < len(lay.questions or [])):
        raise HTTPException(400, "There is no such question")
    if not value:
        return RedirectResponse("/orders/%s/layout" % ref, status_code=303)
    qs = [dict(q) for q in lay.questions]
    qs[k]["answer"] = value
    plan = lay.plan
    key = qs[k]["key"]
    if (key in ("wall_layers", "plan_area") or key.startswith("layer:")) and lay.dxf_path:
        try:                                                          # read the plan again with every answer that changes the reading
            plan, more = planmod.read_dxf(lay.dxf_path, table=standards.layer_table(), **planmod.reader_answers(qs))
            if key == "wall_layers":
                qs[k] = dict(key="wall_layers_done", text="Walls are on layer %s" % value, options=[], answer=value)
            kept = [q for q in qs if (q.get("answer") and (q["key"] in ("wall_layers_done", "plan_area") or q["key"].startswith("layer:")))
                    or (q["key"] not in planmod.READER_KEYS and not q["key"].startswith("layer:"))]
            have = {q["key"] for q in kept}
            qs = kept + [dict(q, answer="") for q in more if q["key"] not in have and not (q["key"] == "wall_layers" and "wall_layers_done" in have)]
        except ValueError as e:
            qs[k]["answer"] = ""
            with db.Session() as s:
                s.get(db.Layout, lay.id).error = str(e)[:500]; s.commit()
    with db.Session() as s:
        x = s.get(db.Layout, lay.id)
        x.questions, x.plan = qs, plan
        s.commit()
    return RedirectResponse("/orders/%s/layout" % ref, status_code=303)


@router.post("/orders/{ref}/layout/plan-ok")
def plan_ok(ref: str, user=User):
    """The designer confirms the plan as read: nothing goes on to the next step before this."""
    if not _may(user):
        raise HTTPException(403)
    o = load(ref)
    lay = _lay(o)
    if lay.error or not (lay.plan or {}).get("rooms"):
        raise HTTPException(400, "The plan has no rooms yet: answer the questions, or upload another file")
    if open_questions(lay):
        raise HTTPException(400, "Answer the open questions first")
    with db.Session() as s:
        x = s.get(db.Layout, lay.id)
        x.plan_ok, x.status = True, "rooms"
        s.add(db.Message(order_id=o.id, who="desk", text="Floor plan confirmed by %s: %s." % (user.name, planmod.summary(lay.plan))))
        s.commit()
    return RedirectResponse("/orders/%s/layout" % ref, status_code=303)


@router.get("/orders/{ref}/layout/plan.svg")
def plan_svg(ref: str, room: int = 0, user=User):
    o = load(ref)
    lay = _lay(o)
    if not (lay.plan or {}).get("walls"):
        raise HTTPException(404)
    return Response(planmod.svg(lay.plan, room), media_type="image/svg+xml")
