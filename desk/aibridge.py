"""AI bridge drawings in the desk (issue #95, Kushal 30-Nov-2026, hard rule 2 as changed that day).

The engine draws whenever it can. Where it can't, or where its drawing differs from what the user asked, the AI makes a BRIDGE
drawing - without drawing a PDF and without touching engine code: it writes a "blocks" product file (named boxes with sizes and
materials, a product type the approved engines already have) and the approved engine draws it on Encore's sheet, with its own
checks (no clashes, true-view isometric), the DXF and the bill of material.

  1. Ask first: the AI lists short questions (with options) and its assumptions. It draws only when they are answered or the
     user says "Go with your assumptions"; points left open are shown as "Assumed".
  2. A change on an engine product starts from the engine's own parts (the engine's parts stay the base); a whole new product
     starts empty.
  3. The drawing becomes the product's preview as a BRIDGE drawing (#73): BRIDGE band on production copies only, an engine
     request filed with the request, answers and assumptions, issue only after the automatic checks pass and the
     "Checked by hand" tick (a designer may tick a change on an engine product; a whole new product needs an administrator).
  4. Redraw on the engine (#73) shows the engine drawing beside the bridge drawing before it replaces it.
Routes are kept here, apart from app.py; app.py includes this router at its end."""
import copy, re, datetime, logging, os, shutil
from fastapi import APIRouter, Form, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse, FileResponse
from sqlalchemy import select
from . import assistant, bridge, bridgecheck, db, engines, spec as spec_mod
from .app import T, User, ctx, load, make_spec, _shown, _view_url, _mark_part

router = APIRouter()
OPEN = ("asking", "ready")
log = logging.getLogger("desk.aibridge")


# ---- what a bridge starts from ----------------------------------------------------------------------------------------------

def is_ai(d):
    """The drawing (or revision) is an AI bridge drawing: a blocks product file the engine drew."""
    sp = getattr(d, "spec", None) or {}
    return bool(bridge.info(d).get("ai")) and (sp.get("model") or {}).get("type") == "blocks"


def _line(ref, no):
    o = load(ref)
    l = next((x for x in o.lines if x.no == no), None)
    if l is None:
        raise HTTPException(404)
    return o, l


def _product(l):
    return dict(product="Product %d" % l.no, name=l.name.split("(")[0].strip(), family=l.read["family"], qty=l.qty,
                description=(l.description or "")[:1500], issued=("Rev %s" % l.last_rev.rev) if l.last_rev else "not issued")


def _markers(l):
    cache, out = {}, []
    try:
        key = _shown(l)["key"]
    except HTTPException:
        return out
    for m in l.marks:
        if m.shown.split("s")[0] == key:
            where = _mark_part(l, m, cache)
            out.append("%d = %s%s" % (m.no, m.label or "marked on the drawing", ", on " + where if where else ""))
    return out


def _base(s, o, l):
    """-> (kind, base blocks, base specification). change: the engine drawing's parts (or the AI bridge drawing's blocks);
    new: nothing drawn yet, a specification with only the order's details."""
    d = l.drawing
    if d is not None and d.status == "preview" and (d.spec or {}).get("model"):
        if is_ai(d):
            return bridge.info(d).get("kind", "change"), copy.deepcopy(d.spec["model"]["blocks"]), copy.deepcopy(d.spec)
        if d.engine_version != bridge.BRIDGE:
            edir, _ = engines.dir_for(l.engine_for)
            return "change", engines.model_parts(d.spec["model"], edir), copy.deepcopy(d.spec)
    try:                                                              # the engine could not draw it: its own file if it builds
        sp = make_spec(s, o, l)
    except Exception:
        sp = dict(drawing=dict(number="", rev="A", drawn="", checked="", approved=""), item={}, swatches=[], hardware=[])
        spec_mod._header(sp, o, l.no, None)
    sp["item"] = dict(sp.get("item") or {}, product_name=l.name.split("(")[0].strip(), qty=int(l.qty or 0), serial="%02d" % l.no)
    return "new", [], sp


# ---- the hardware list follows the bridge drawing (Kushal's staging test, 30-Nov-2026) ---------------------------------------
COUNTED = re.compile(r"hinge|shutter|door|drawer|channel|runner|handle|knob|led|light|profile|glass|lock", re.I)
def bridge_hardware(engine_hw, blocks, reply, base=()):
    """The hardware list of an AI bridge drawing, from the drawing itself: the engine's lines for things the bridge does not
    change are kept; hinges are counted from the shutters drawn (crank as the AI or the engine said it), drawer channels from
    the drawer fronts, handles from the handles drawn; every other item the AI listed follows; every accessory the AI drew
    (LED profile, glass shelf, lock ...) that it did not list is added from its drawn size. Nothing is left from the old count."""
    out = [dict(h) for h in engine_hw if not COUNTED.search(h.get("desc", ""))]
    ai = [h for h in reply.get("hardware") or [] if h.get("item") and h.get("qty")]
    shutters = [b for b in blocks if re.search(r"shutter|door", b["name"], re.I) and b.get("mat", "board") == "board"]
    drawers = [b for b in blocks if re.search(r"(^|_)drawer_?front\d*$", b["name"], re.I)]    # the fronts only (not "handle_drawer1", the box parts)
    handles = [b for b in blocks if re.search(r"handle|knob", b["name"], re.I)]
    crank = next((m.group(0) for h in ai + [dict(item=x.get("desc", "")) for x in engine_hw]
                  for m in [re.search(r"(\d+\s*)?crank(\s*\d+)?|full overlay|half overlay|inset", h["item"], re.I)] if m and "hinge" in h["item"].lower()), "")
    lines = []
    if shutters:
        n = sum(bridgecheck.hinges_for(b["box"][5] - b["box"][2]) for b in shutters)
        lines.append("Soft-close hinge x%d, %s (%d shutter%s; 2 up to 900 high, 3 up to 1200, 4 up to 2400)" % (
            n, crank or "crank TO BE CONFIRMED in the hand check", len(shutters), "" if len(shutters) == 1 else "s"))
    if drawers:
        ch = next((h["item"] for h in ai if re.search(r"channel|runner|tandem", h["item"], re.I)), "Drawer channel (pair)")
        ch = re.sub(r",?\s*\(?pairs?\)?\s*$", "", ch, flags=re.I).strip()
        lines.append("%s, %d pair%s (1 pair per drawer)" % (ch, len(drawers), "" if len(drawers) == 1 else "s"))
    if handles:
        hd = next((h["item"] for h in ai if re.search(r"handle|knob", h["item"], re.I)), "Handle")
        lines.append("%s x%d (as drawn)" % (hd, len(handles)))
    listed = set()
    for h in ai:
        if re.search(r"hinge|channel|runner|tandem|handle|knob", h["item"], re.I):
            continue                                                 # counted from the drawing above
        lines.append("%s x%g" % (h["item"], h["qty"]))
    for ln in lines:
        listed |= bridgecheck._words(ln)
    for g in bridgecheck.drawn_items(blocks, base):                  # every non-board part drawn or changed, listed from its drawn size
        if not bridgecheck._listed(g["stem"], listed):
            lines.append("%s x%d (as drawn)" % (g["label"], g["n"]))
            listed |= bridgecheck._words(g["stem"])
    for ln in lines:
        out.append(dict(id="", desc=ln + " (bridge drawing, counted by the desk)", image=None))
    for k, h in enumerate(out, 1):
        h["id"] = "HW-%02d" % k
    return out


def apply_edits(base, reply):
    """The base blocks with the AI's edits: remove by name, set (new box for a base block), add. Each block says whether it is in
    the overall size the way the engine counts it ("overall": handles, knobs and locks out, everything else in); a base block
    keeps the engine's own flag."""
    gone = set(reply.get("remove") or [])
    sets = {b["name"]: b for b in reply.get("set") or []}
    out = []
    for b in base:
        if b["name"] in gone:
            continue
        nb = dict(b)
        if b["name"] in sets:
            nb.update(box=[float(v) for v in sets[b["name"]]["box"]][:6], mat=sets[b["name"]].get("mat", b.get("mat", "board")))
        out.append(nb)
    names = {b["name"] for b in out}
    for b in reply.get("add") or []:
        nm = b["name"] if b["name"] not in names else "%s_%d" % (b["name"], len(out) + 1)
        names.add(nm)
        out.append(dict(name=nm, box=[float(v) for v in b["box"]][:6], mat=b.get("mat", "board"), overall=bridgecheck.counts_in_overall(nm),
                        rgb=next((x.get("rgb") for x in base if x.get("mat") == b.get("mat", "board") and x.get("rgb")), [120, 101, 79])))
    for b in out:
        if len(b["box"]) != 6 or any(b["box"][i + 3] <= b["box"][i] for i in range(3)):
            raise ValueError("the part %s has no size" % b["name"])
    return out


# ---- the job -----------------------------------------------------------------------------------------------------------------

def current_job(line_id):
    with db.Session() as s:
        return s.scalars(select(db.BridgeJob).where(db.BridgeJob.line_id == line_id).order_by(db.BridgeJob.id.desc())).first()


def open_questions(j):
    return [q for q in (j.questions or []) if not (q.get("answer") or "").strip() and not q.get("assumed")]


def assumed(j):
    """What the AI assumed (Kushal's retest 30-Nov-2026): for each question left open, the AI's own answer to it ("LED profile
    under the drawer, 20 from the front"), not the question; then its other assumptions. Older requests (no answer stored)
    say which question it was."""
    return [q.get("assume") or "Assumed by the AI: %s" % q["text"] for q in (j.questions or []) if q.get("assumed")] + list(j.assumptions or [])


def _check_allowed(o, l, user):
    if not bridge._may_upload(user):
        raise HTTPException(403, "Only designers, coordinators and administrators can ask for a bridge drawing")
    if l.cancelled_at:
        raise HTTPException(400, "Product %d was cancelled" % l.no)
    why = bridge._locked(o, l)
    if why:
        raise HTTPException(400, why + " A bridge drawing too needs a new revision first.")


@router.post("/orders/{ref}/bridge/{no}/ai")
def start(ref: str, no: int, text: str = Form(""), user=User):
    """Ask AI to draw it: the request goes to the AI, which asks before drawing when it is unsure."""
    o, l = _line(ref, no)
    _check_allowed(o, l, user)
    text = " ".join((text or "").split())
    if not text:
        raise HTTPException(400, "Say what the drawing must show, for example: a 450 wide open niche in the middle")
    if not assistant.configured():
        raise HTTPException(400, "The AI is not switched on yet (no API key in Railway), so it cannot draw a bridge. Upload your own drawing instead.")
    with db.Session() as s:
        kind, _, _ = _base(s, o, l)
    edir, _ = engines.dir_for(l.engine_for)
    try:
        plan = assistant.bridge_plan(_product(l), text, _markers(l), edir)
    except RuntimeError as e:
        raise HTTPException(400, str(e))
    with db.Session() as s:
        for j in s.scalars(select(db.BridgeJob).where(db.BridgeJob.line_id == l.id, db.BridgeJob.status.in_(OPEN))):
            j.status = "cancelled"                                    # one open request per product
        j = db.BridgeJob(line_id=l.id, kind=kind, request=text[:4000], questions=[dict(q, answer="", assumed=False) for q in plan["questions"]],
                         assumptions=plan["assumptions"], said=plan["summary"], status="asking" if plan["questions"] else "ready", by=user.name)
        s.add(j); s.commit()
    return RedirectResponse(_view_url(ref, no) + "#bridgebox", status_code=303)


def _job(l, jid):
    with db.Session() as s:
        j = s.get(db.BridgeJob, jid)
    if j is None or j.line_id != l.id:
        raise HTTPException(404)
    return j


@router.post("/orders/{ref}/bridge/{no}/ai/{jid}/answer")
def answer(ref: str, no: int, jid: int, k: int = Form(...), value: str = Form(""), typed: str = Form(""), user=User):
    """One answer: an option button (value) or typed text. An empty answer keeps the question open."""
    o, l = _line(ref, no)
    _check_allowed(o, l, user)
    j = _job(l, jid)
    if j.status not in OPEN or not (0 <= k < len(j.questions or [])):
        raise HTTPException(400, "This request is not waiting for answers")
    value = " ".join((typed or value or "").split())[:300]
    with db.Session() as s:
        j = s.get(db.BridgeJob, jid)
        qs = [dict(q) for q in j.questions]
        if value:
            qs[k].update(answer=value, assumed=False)
        j.questions = qs
        j.status = "ready" if not open_questions(j) else "asking"
        s.commit()
    return RedirectResponse(_view_url(ref, no) + "#bridgebox", status_code=303)


@router.post("/orders/{ref}/bridge/{no}/ai/{jid}/assume")
def assume(ref: str, no: int, jid: int, user=User):
    """Go with your assumptions: every question still open is drawn as the AI assumed it, and listed as Assumed."""
    o, l = _line(ref, no)
    _check_allowed(o, l, user)
    j = _job(l, jid)
    if j.status not in OPEN:
        raise HTTPException(400, "This request is not waiting for answers")
    with db.Session() as s:
        j = s.get(db.BridgeJob, jid)
        j.questions = [dict(q, assumed=not (q.get("answer") or "").strip()) for q in j.questions]
        j.status = "ready"
        s.commit()
    return RedirectResponse(_view_url(ref, no) + "#bridgebox", status_code=303)


@router.post("/orders/{ref}/bridge/{no}/ai/{jid}/draw")
def draw(ref: str, no: int, jid: int, user=User):
    """The AI writes the blocks product file; the approved engine draws it; the automatic checks run; it becomes the product's
    BRIDGE preview, waiting for the hand check. An engine request is filed."""
    o, l = _line(ref, no)
    _check_allowed(o, l, user)
    j = _job(l, jid)
    if j.status == "asking" or open_questions(j):
        raise HTTPException(400, "Answer the open questions first, or press Go with your assumptions")
    if j.status != "ready":
        raise HTTPException(400, "This request is not waiting to be drawn")
    edir, _ = engines.dir_for(l.engine_for)
    answers = [(q["text"], q["answer"]) for q in j.questions if (q.get("answer") or "").strip()]
    with db.Session() as s:
        kind, base, sp = _base(s, o, l)
    size = ((sp.get("item") or {}).get("product_code") or "") if kind == "change" else ""
    try:
        reply = assistant.bridge_draw(_product(l), j.request, _markers(l), answers, assumed(j), base, edir, size=size)
        blocks = apply_edits(base, reply)
        if size and bridgecheck.size_off(blocks, size):               # the parts don't measure the size on the sheet: the AI draws it
            note = bridgecheck.redraw_note(blocks, size)              # again once, told what is wrong; the check shows what is left
            log.info("AI bridge %s Product %d request %d: %s", ref, no, jid, note)
            reply = assistant.bridge_draw(_product(l), j.request, _markers(l), answers, assumed(j), base, edir, size=size, correction=note)
            blocks = apply_edits(base, reply)
        sp = copy.deepcopy(sp)
        sp["model"] = dict(type="blocks", blocks=blocks)
        sizes = [x for x in reply["sizes"]] + [float(a) for _, a in answers if a.replace(".", "", 1).isdigit()]
        if has_block_dims(edir):                                      # engine #50 (v30): a dimension line for every size given
            dims = bridgecheck.dims_for(blocks, sizes, base)
            if dims:
                sp["model"]["dims"] = dims
        bb = bridgecheck._bbox(blocks)
        if kind == "new" or not sp["item"].get("product_code"):
            sp["item"]["product_code"] = "%d x %d x %d" % tuple(bb)
        sp["hardware"] = bridge_hardware(sp.get("hardware") or [], blocks, reply, base)
        key = "%d/line%d/aibridge/%d" % (o.id, no, jid)
        try:
            files = engines.draw(sp, key, edir)
        except RuntimeError as e:
            if "dimension" not in str(e).lower() or not sp["model"].pop("dims", None):
                raise
            log.warning("AI bridge %s Product %d request %d: drawn without dimension lines (%s)", ref, no, jid, e)
            files = engines.draw(sp, key, edir)                       # the check then says which sizes have no dimension line
    except (RuntimeError, ValueError) as e:
        with db.Session() as s:
            jj = s.get(db.BridgeJob, jid); jj.status, jj.error = "failed", str(e)[:1000]; s.commit()
        return RedirectResponse(_view_url(ref, no) + "#bridgebox", status_code=303)
    # automatic checks
    bom_why = ""
    try:
        bom_n = _bom_panels(sp, o, no, jid, edir)
    except RuntimeError as e:
        bom_n, bom_why = None, bom_reason(str(e))
        log.warning("AI bridge %s Product %d request %d: the bill of material could not be made: %s", ref, no, jid, e)
    auto = bridgecheck.run(blocks, sp, files["pdf"], bom_n, sizes, files.get("dxf"), base, bom_why)
    with db.Session() as s:
        rq = db.EngineRequest(order_ref=ref[:80], product=l.name.split("(")[0].strip(), asked_by=user.name,
                              text=("AI bridge drawing for Product %d: %s" % (no, j.request)
                                    + (". Answers: " + "; ".join("%s %s" % qa for qa in answers) if answers else "")
                                    + (". Assumed: " + "; ".join(assumed(j)) if assumed(j) else "")
                                    + (". Bill of material not made: " + bom_why if bom_why else "")
                                    + ". Bridge drawing: /orders/%s/view/%d" % (ref, no))[:2000])
        s.add(rq); s.flush()
        line = s.get(db.OrderLine, l.id)
        d = line.drawing or db.Drawing()
        line.drawing = d
        n = int(bridge.info(d).get("upload") or 0) + 1 if d.engine_version == bridge.BRIDGE else 1
        sp["bridge"] = dict(upload=n, request=rq.id, by=user.name, at=db.now().isoformat(), checked_by="", checked_at="", files=["pdf", "dxf", "bom"],
                            ai=jid, kind=kind, assumed=assumed(j), auto_ok=bridgecheck.passed(auto), said=reply["said"],
                            bom_error=bom_why)
        if bom_n is not None:
            files["bom"], files["bom_name"] = os.path.join(engines.FILES, "%d/line%d/aibridge/%d-bom.xlsx" % (o.id, no, jid)), "Bridge BOM Product %d.xlsx" % no
        d.engine_version, d.status, d.error, d.made_by, d.made_at, d.spec, d.files = bridge.BRIDGE, "preview", "", user.name, db.now(), sp, files
        jj = s.get(db.BridgeJob, jid)
        jj.status, jj.spec, jj.files, jj.auto, jj.request_id, jj.said = "drawn", sp, files, auto, rq.id, reply["said"]
        for t_ in s.scalars(select(db.AiTurn).where(db.AiTurn.line_id == l.id, db.AiTurn.status == "trial")):
            t_.status = "undone"                                      # the bridge drawing replaced the drawing they were made on
        s.add(db.Message(order_id=o.id, who="desk", text="Product %d: AI bridge drawing v%d by %s (%s). Engine request #%d filed. %s Before issue: %s." % (
            no, n, user.name, reply["said"] or j.request[:120], rq.id,
            "Automatic checks passed." if bridgecheck.passed(auto) else "Automatic checks FAILED: " + "; ".join(c["note"] for c in auto if not c["ok"]) + ".",
            "the hand check ('%s')" % bridge.CHECK)))
        s.commit()
    return RedirectResponse(_view_url(ref, no) + "#bridgebox", status_code=303)


def has_block_dims(edir):
    """True when the approved engines draw dimension lines on a blocks file (engine #50, approved in v30)."""
    try:
        return "def blocks_dims(" in open(os.path.join(edir or engines.ENGINES_DIR or "", "tool", "encore_drawing.py"), encoding="utf-8").read()
    except OSError:
        return False


def bom_reason(msg):
    """The engine's reason, in plain words for the Bridge box."""
    msg = (msg or "").strip() or "the engine gave no reason"
    if re.search(r"hinge crank could not be found", msg):
        msg += (" (The approved engine counts hinges only on its own product types, not yet on a bridge drawing with a shutter: "
                "this needs an engine change, listed for Kushal in the engine request.)")
    elif re.search(r"no hinge is listed|names no crank|names more than one crank", msg):   # engines #56 (encore-approved, 1-Dec-2026)
        msg += (" (The hinge crank of this bridge drawing is not confirmed yet: say 0 crank (full overlay), 8 crank (half overlay) "
                "or 16 crank (inset) in the request, then draw again.)")
    return msg


crank_of, bom_hinges = engines.crank_of, engines.bom_hinges    # engines #56: kept in engines.py, used by every BOM


def _product_sheet(wb):
    """The product's sheet of a BOM workbook: "Product 9 ..." (engines #58, bom-purchase-list-v2) or "09 ..." (earlier)."""
    return next((w for w in wb.worksheets if w.title[:2].isdigit() or re.match(r"Product \d+", w.title)), None)


def _bom_panels(sp, o, no, jid, edir):
    """Runs the approved BOM engine on the bridge product file. -> panel pieces of one product (the BOM is kept), or raises
    RuntimeError with the reason in plain words."""
    if not [w for w in sp.get("swatches") or [] if (w or {}).get("code")]:
        raise RuntimeError("no laminate is chosen for this product (the product file has no swatch), so the engine can't name the board")
    sp_ = copy.deepcopy(sp)
    number = "Encore-Nov-2026-00-%02d" % no
    sp_.setdefault("drawing", {})["number"] = number
    path = engines.bom({number: sp_}, "%d/line%d/aibridge/%d-bom.xlsx" % (o.id, no, jid), edir, client=o.client.name)
    import openpyxl
    try:
        wb = openpyxl.load_workbook(path)
    except Exception as e:                                            # a workbook that can't be read is a failed BOM, with the reason
        raise RuntimeError("the bill of material could not be read (%s: %s)" % (type(e).__name__, e))
    ws = _product_sheet(wb)
    if ws is None:
        return 0
    return int(sum(r[4] for r in ws.iter_rows(values_only=True) if r and isinstance(r[1], str) and r[1].startswith("PLPB") and isinstance(r[4], (int, float))))


@router.post("/orders/{ref}/bridge/{no}/ai/{jid}/cancel")
def cancel(ref: str, no: int, jid: int, user=User):
    o, l = _line(ref, no)
    j = _job(l, jid)
    if j.status in OPEN:
        with db.Session() as s:
            s.get(db.BridgeJob, jid).status = "cancelled"; s.commit()
    return RedirectResponse(_view_url(ref, no) + "#bridgebox", status_code=303)


# ---- issue: the AI bridge drawing is drawn again by the engine with its number -------------------------------------------------

def issue_files(o, l, d, key, issue):
    """The issued AI bridge drawing: the same blocks product file drawn by the approved engine with the drawing number and
    revision (no stamped box). -> (specification, files)."""
    sp = copy.deepcopy(d.spec)
    spec_mod._header(sp, o, l.no, issue)
    edir, _ = engines.dir_for(l.engine_for)
    files = engines.draw(sp, key, edir)
    for k in ("bom", "bom_name"):
        if d.files.get(k):
            files[k] = d.files[k]
    return sp, files


def production_files(r, key, title):
    """The production set of an issued AI bridge revision: the engine's production set of the blocks file, every sheet with the
    red BRIDGE band (production only; the client sees a normal Encore drawing)."""
    sp = copy.deepcopy(r.spec)
    sp["drawing_set"] = sp.get("drawing_set") or "PRODUCTION"
    out = engines.draw_set(sp, key)
    for f in out:
        tmp = f["pdf"] + ".band.pdf"
        bridge.stamp_production(f["pdf"], tmp)
        shutil.move(tmp, f["pdf"])
        f["title"] = f["title"] + " (BRIDGE)"
    return out


# ---- Redraw on the engine: compare first (issue #95 point 7) -----------------------------------------------------------------

@router.get("/orders/{ref}/bridge/{no}/candidate.png")
def candidate_png(ref: str, no: int, user=User):
    o, l = _line(ref, no)
    c = bridge.info(l.drawing).get("candidate") or {}
    p = (c.get("files") or {}).get("png")
    if not p or not os.path.exists(p):
        raise HTTPException(404)
    return FileResponse(p)


@router.get("/orders/{ref}/bridge/{no}/current.png")
def current_png(ref: str, no: int, user=User):
    o, l = _line(ref, no)
    p = (l.drawing.files or {}).get("png") if l.drawing else None
    if not p or not os.path.exists(p):
        raise HTTPException(404)
    return FileResponse(p)


def compare_page(request, user, o, l, ver):
    return T.TemplateResponse(request, "bridge_compare.html", ctx(user, o=o, l=l, ver=ver))
