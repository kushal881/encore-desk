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
from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, FileResponse
from sqlalchemy import func, select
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
    """The product as the AI sees it, with what is answered already (issue #142: never asked again)."""
    return dict(product="Product %d" % l.no, name=l.name.split("(")[0].strip(), family=l.read["family"], qty=l.qty,
                description=(l.description or "")[:1500], issued=("Rev %s" % l.last_rev.rev) if l.last_rev else "not issued",
                answered=assistant.known(l.questions, getattr(l, "confirmed", None)))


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


# ---- the hinges of the shutters (issue #135, follows engines #56) -----------------------------------------------------------
# From approved engine v39 the BOM of a bridge ("blocks") file counts a shutter's hinges only from the hardware list in the file,
# each hinge naming its crank; without them it stops. The desk lists them on each shutter block: the count by the shutter's
# height and the crank by how the shutter sits. When the drawing does not tell the crank, the user picks it (recommended first).
CRANKS = {"0": "0 crank (full overlay)", "8": "8 crank (half overlay)", "16": "16 crank (inset)"}     # as the engine names them
HINGE = "Soft-close hinge, %s"
NO_CRANK = "Soft-close hinge, crank to be confirmed"                  # the engine stops on it ("names no crank"): never guessed
_CRANK_RX = (("16", r"\b16\s*(mm\s*)?crank\b|\bcrank\s*16\b|\binset\b"), ("8", r"\b8\s*(mm\s*)?crank\b|\bcrank\s*8\b|\bhalf[\s-]*overlay\b"),
             ("0", r"\b0\s*(mm\s*)?crank\b|\bcrank\s*0\b|\bfull[\s-]*overlay\b"))


def crank_of(text):
    """"Soft-close hinge, crank 8" -> "8"; '' when the text names no crank or more than one."""
    got = [k for k, rx in _CRANK_RX if re.search(rx, text or "", re.I)]
    return got[0] if len(got) == 1 else ""


def _zover(a, b):
    return min(a[5], b[5]) - max(a[2], b[2])


def _panels(blocks):
    """Sides and partitions: upright board parts, thin along the length (drawer boxes, fronts and backs are not)."""
    return [b for b in blocks if b.get("mat", "board") == "board" and not bridgecheck.FRONTS.search(b["name"])
            and 8 <= b["box"][3] - b["box"][0] <= 40 and b["box"][4] - b["box"][1] >= 100 and b["box"][5] - b["box"][2] >= 100]


def _fronts(blocks):
    return [b for b in blocks if b.get("mat", "board") == "board" and re.search(r"shutter|door|drawer_?front", b["name"], re.I)]


def _hinge_edges(s, blocks):
    """The edge(s) the shutter may be hinged on: 0 = left, 1 = right. The handle sits on the other edge; no handle (or one in
    the middle): both edges."""
    x0, y0, z0, x1, y1, z1 = s["box"]
    hs = [b for b in blocks if b["name"].lower() in ("handle_" + s["name"].lower(), "knob_" + s["name"].lower())]
    hs = hs or [b for b in blocks if re.search(r"handle|knob", b["name"], re.I) and _zover(b["box"], s["box"]) > 0
                and b["box"][0] >= x0 - 1 and b["box"][3] <= x1 + 1 and b["box"][4] <= y0 + 1]
    if len(hs) != 1:
        return [0, 1]
    cx, mid, w = (hs[0]["box"][0] + hs[0]["box"][3]) / 2.0, (x0 + x1) / 2.0, x1 - x0
    return [1] if cx < mid - 0.05 * w else [0] if cx > mid + 0.05 * w else [0, 1]


def _edge_crank(s, edge, panels, fronts):
    """The crank of hinges on one edge of the shutter, from the panel behind it: covers the whole panel = 0 (full overlay);
    shares it with the front on its other side = 8 (half overlay); sits against its inner face, inside the depth = 16 (inset).
    '' when the drawing doesn't tell."""
    x0, y0, z0, x1, y1, z1 = s["box"]
    e = x1 if edge else x0
    for p in panels:
        P = p["box"]
        if _zover(P, s["box"]) < 0.5 * (z1 - z0) or not (P[0] - 2 <= e <= P[3] + 2):
            continue
        if y0 >= P[1] - 1 and abs(e - (P[0] if edge else P[3])) <= 4:
            return "16"                                               # inside the carcass, against the panel's inner face
        if y1 > P[1] + 1:
            continue
        if min(x1, P[3]) - max(x0, P[0]) >= (P[3] - P[0]) - 4:
            return "0"
        for f in fronts:
            F = f["box"]
            if f is s or _zover(F, s["box"]) <= 0 or F[4] > P[1] + 1:
                continue
            other = F[0] if edge else F[3]
            if P[0] - 2 <= other <= P[3] + 2 and (F[0] >= x1 - 1 if edge else F[3] <= x0 + 1):
                return "8"                                            # a partition shared with the next front
        return ""
    return ""


def shutter_crank(s, blocks):
    """The crank of a shutter's hinges as the drawing shows it, '' when it can't be told."""
    panels, fronts = _panels(blocks), _fronts(blocks)
    edges = _hinge_edges(s, blocks)
    got = {e: _edge_crank(s, e, panels, fronts) for e in edges}
    vals = {v for v in got.values() if v}
    if len(edges) == 1:
        return got[edges[0]]
    return vals.pop() if len(vals) == 1 else ""


def _recommend(s, blocks):
    """The likely crank when the drawing doesn't tell: 16 when the shutter sits inside the depth of the sides, else 0."""
    ps = [p for p in _panels(blocks) if _zover(p["box"], s["box"]) > 0]
    return "16" if ps and s["box"][1] >= min(p["box"][1] for p in ps) - 1 else "0"


def crank_hint(reply, engine_hw):
    """A crank the AI or the engine's own list named for the hinges: only ever a recommendation, never used without asking."""
    for t in [h.get("item", "") for h in (reply or {}).get("hardware") or []] + [h.get("desc", "") for h in engine_hw or []]:
        if "hinge" in (t or "").lower() and crank_of(t):
            return crank_of(t)
    return ""


def hinge_plan(blocks, hint="", chosen=None):
    """-> one row per shutter: dict(name, width, height, n, crank ('' = can't tell), how (drawing | chosen), recommend)."""
    chosen = chosen or {}
    out = []
    for s in bridgecheck.shutters(blocks):
        b = s["box"]
        c, how = shutter_crank(s, blocks), "drawing"
        if not c and chosen.get(s["name"]) in CRANKS:
            c, how = chosen[s["name"]], "chosen"
        out.append(dict(name=s["name"], width=round(b[3] - b[0]), height=round(b[5] - b[2]), n=bridgecheck.hinges_for(b[5] - b[2]),
                        crank=c, how=how, recommend=c or hint or _recommend(s, blocks)))
    return out


def put_hinges(blocks, plan):
    """The blocks with each shutter's hinges on its own hardware list (the engine counts them from there); any hinge listed
    there before is replaced, other items stay."""
    by = {p["name"]: p for p in plan}
    out = []
    for b in blocks:
        nb = dict(b)
        if b["name"] in by or b.get("hardware"):
            hw = [dict(h) for h in b.get("hardware") or [] if "hinge" not in str(h.get("item", "")).lower()]
            if b["name"] in by:
                p = by[b["name"]]
                hw.append(dict(item=HINGE % CRANKS[p["crank"]] if p["crank"] else NO_CRANK, qty=int(p["n"])))
            nb["hardware"] = hw
        out.append(nb)
    return out


def hinges_missing(blocks):
    """True when a shutter of the drawing has no hinge with a crank on its hardware list (made before issue #135, or the
    crank is still to be picked)."""
    return any(not any("hinge" in str(h.get("item", "")).lower() and crank_of(h.get("item", "")) for h in s.get("hardware") or [])
               for s in bridgecheck.shutters(blocks))


def hinge_lines(plan):
    """The hinge lines of the sheet's hardware list, one per crank."""
    groups = {}
    for p in plan:
        groups.setdefault(p["crank"], []).append(p)
    return ["Soft-close hinge x%d, %s (%d shutter%s; %s)" % (
        sum(p["n"] for p in ps), CRANKS[c] if c else "crank TO BE CONFIRMED (pick it in the AI drawing box)", len(ps), "" if len(ps) == 1 else "s",
        bridgecheck.HINGE_RULE) for c, ps in groups.items()]


# ---- bought-in items on each part's hardware list (issue #142, the same way as the hinges of #135) ----------------------------
# The engine's BOM of a bridge ("blocks") file lists the bought-in items only from the hardware lists in the file (engines #50).
# Every non-board part the AI drew (glass shelf, LED profile, supports, lock ...) is listed on its own block with its drawn size,
# 1 per piece; the LED driver on the first LED part; the supports of a glass shelf the AI did not draw (it assumed them) on the
# glass shelf; drawn handles on the handle, a pair of drawer channels on each drawer front. Hinges stay as #135 writes them.
SUPPORTS = re.compile(r"support|stud|pin|grip|clip|bracket|cleat", re.I)
GLASS_SUPPORT = "Glass shelf support stud (glass grip)"
SUPPORTS_PER_SHELF = 4                                                # as the AI assumes them ("on 4 studs"), stated as assumed


def _ai_items(reply):
    return [h for h in (reply or {}).get("hardware") or [] if str(h.get("item") or "").strip() and h.get("qty")]


def _glassy(g, reply, request=""):
    """A thin (12 mm or less) non-board shelf is glass when its name says so, or the AI or the request says glass."""
    st = g["stem"]
    if "shelf" not in st or SUPPORTS.search(st) or not g["dims"] or g["dims"][2] > 12:
        return False
    said = " ".join([str((reply or {}).get("said") or ""), request or ""] + [str(h.get("item")) for h in _ai_items(reply)])
    return "glass" in st or bool(re.search(r"glass", said, re.I))


def _whole(q):
    try:
        return max(1, int(round(float(q))))
    except (TypeError, ValueError):
        return 1


def bought_in(blocks, base=(), reply=None, request=""):
    """-> (items per block {name: [dict(item, qty[, unit])]}, sheet lines [text], assumed [text], AI items used [ids]).
    Never guesses an item that is not drawn, except the supports a drawn glass shelf needs (listed as assumed, or as the AI
    named them)."""
    per, lines, assumed_, used = {}, [], [], set()
    ai = _ai_items(reply)
    groups = bridgecheck.drawn_items(blocks, base)
    glass = []
    for g in groups:
        if g.get("needed_by") == "LED":
            leds = [n for x in groups if re.search(r"led|light", x["stem"]) for n in x.get("names") or []]
            if leds:
                per.setdefault(leds[0], []).append(dict(item=g["label"], qty=1))
                lines.append("%s x1" % g["label"])
            continue
        label = g["label"]
        if _glassy(g, reply, request):
            if "glass" not in g["stem"]:
                L, W, T = g["dims"]
                label = "Glass %s %d x %d, %d mm thick" % (g["stem"], L, W, T)
            glass.append(g)
        for n in g["names"]:
            per.setdefault(n, []).append(dict(item=label, qty=1))
        lines.append("%s x%d (as drawn)" % (label, g["n"]))
        sw = bridgecheck._words(g["stem"]) or set(re.findall(r"[a-z]{3,}", g["stem"]))
        for h in ai:                                                  # the AI's own line for it is not listed twice
            if id(h) not in used and sw and sw <= set(re.findall(r"[a-z]{3,}", h["item"].lower())) and not (
                    SUPPORTS.search(h["item"]) and not SUPPORTS.search(g["stem"])):
                used.add(id(h))
    if glass and not any(SUPPORTS.search(g["stem"]) for g in groups):  # the supports were not drawn: the AI assumed them
        shelves = [n for g in glass for n in g["names"]]
        named = next((h for h in ai if SUPPORTS.search(h["item"]) and id(h) not in used), None)
        if named is not None:
            used.add(id(named))
            total, item = _whole(named["qty"]), named["item"].strip()
            each = [total // len(shelves) + (1 if k < total % len(shelves) else 0) for k in range(len(shelves))]
            note = "as the AI listed them"
        else:
            item, each, total = GLASS_SUPPORT, [SUPPORTS_PER_SHELF] * len(shelves), SUPPORTS_PER_SHELF * len(shelves)
            note = "%d per glass shelf, ASSUMED" % SUPPORTS_PER_SHELF
            assumed_.append("%s: %d per glass shelf (not drawn)" % (GLASS_SUPPORT, SUPPORTS_PER_SHELF))
        for n, q in zip(shelves, each):
            if q:
                per.setdefault(n, []).append(dict(item=item, qty=q))
        lines.append("%s x%d (%s)" % (item, total, note))
    drawers = [b["name"] for b in blocks if re.search(r"(^|_)drawer_?front\d*$", b["name"], re.I)]
    if drawers:
        ch = next((h["item"] for h in ai if re.search(r"channel|runner|tandem", h["item"], re.I)), "Drawer channel (pair)")
        ch = re.sub(r",?\s*\(?pairs?\)?\s*$", "", ch, flags=re.I).strip()
        for n in drawers:
            per.setdefault(n, []).append(dict(item=ch, qty=1, unit="pairs"))
    handles = [b["name"] for b in blocks if re.search(r"handle|knob", b["name"], re.I)]
    if handles:
        hd = next((h["item"] for h in ai if re.search(r"handle|knob", h["item"], re.I)), "Handle")
        for n in handles:
            per.setdefault(n, []).append(dict(item=hd, qty=1))
    return per, lines, assumed_, used


def put_bought(blocks, per):
    """The blocks with the bought-in items on their own hardware lists. The hinges (#135) stay; any other item listed on a block
    before is replaced by the desk's count (nothing is left from an old count)."""
    out = []
    for b in blocks:
        nb = dict(b)
        hinges = [dict(h) for h in b.get("hardware") or [] if "hinge" in str(h.get("item", "")).lower()]
        hw = hinges + [dict(h) for h in per.get(b["name"]) or []]
        if hw or "hardware" in b:
            nb["hardware"] = hw
        out.append(nb)
    return out


def bought_missing(blocks):
    """True when a bought-in part of the bridge drawing is not on its own hardware list (a drawing made before issue #142)."""
    per = bought_in(blocks)[0]
    return any(per.get(b["name"]) and not any("hinge" not in str(h.get("item", "")).lower() for h in b.get("hardware") or []) for b in blocks)


# ---- the hardware list follows the bridge drawing (Kushal's staging test, 30-Nov-2026) ---------------------------------------
COUNTED = re.compile(r"hinge|shutter|door|drawer|channel|runner|handle|knob|led|light|profile|glass|lock", re.I)
def bridge_hardware(engine_hw, blocks, reply, base=(), plan=None, request=""):
    """The hardware list of an AI bridge drawing, from the drawing itself: the engine's lines for things the bridge does not
    change are kept; hinges are counted from the shutters drawn (crank as the drawing shows it or as the user picked it,
    issue #135), drawer channels from the drawer fronts, handles from the handles drawn; every other item the AI listed
    follows; every accessory the AI drew (LED profile, glass shelf, lock ...) that it did not list is added from its drawn size.
    Nothing is left from the old count."""
    out = [dict(h) for h in engine_hw if not COUNTED.search(h.get("desc", ""))]
    ai = [h for h in reply.get("hardware") or [] if h.get("item") and h.get("qty")]
    drawers = [b for b in blocks if re.search(r"(^|_)drawer_?front\d*$", b["name"], re.I)]    # the fronts only (not "handle_drawer1", the box parts)
    handles = [b for b in blocks if re.search(r"handle|knob", b["name"], re.I)]
    if plan is None:
        plan = hinge_plan(blocks, crank_hint(reply, engine_hw))
    lines = hinge_lines(plan)
    if drawers:
        ch = next((h["item"] for h in ai if re.search(r"channel|runner|tandem", h["item"], re.I)), "Drawer channel (pair)")
        ch = re.sub(r",?\s*\(?pairs?\)?\s*$", "", ch, flags=re.I).strip()
        lines.append("%s, %d pair%s (1 pair per drawer)" % (ch, len(drawers), "" if len(drawers) == 1 else "s"))
    if handles:
        hd = next((h["item"] for h in ai if re.search(r"handle|knob", h["item"], re.I)), "Handle")
        lines.append("%s x%d (as drawn)" % (hd, len(handles)))
    _, drawn, _, used = bought_in(blocks, base, reply, request)       # issue #142: every non-board part drawn, with its drawn size,
    for h in ai:                                                      # as on its own hardware list (the AI's line for it is not repeated)
        if re.search(r"hinge|channel|runner|tandem|handle|knob", h["item"], re.I) or id(h) in used:
            continue                                                 # counted from the drawing above
        lines.append("%s x%g" % (h["item"], h["qty"]))
    lines += drawn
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
            nb.update(box=[float(v) for v in sets[b["name"]]["box"]][:6], mat=sets[b["name"]].get("mat", b.get("mat", "board")), ai=True)
        out.append(nb)
    names = {b["name"] for b in out}
    for b in reply.get("add") or []:
        nm = b["name"] if b["name"] not in names else "%s_%d" % (b["name"], len(out) + 1)
        names.add(nm)
        out.append(dict(name=nm, ai=True, box=[float(v) for v in b["box"]][:6], mat=b.get("mat", "board"), overall=bridgecheck.counts_in_overall(nm),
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
    qs = j.get("questions") if isinstance(j, dict) else j.questions
    return [q for q in (qs or []) if not (q.get("answer") or "").strip() and not q.get("assumed")]


def fill_known(j, l):
    """A request still waiting for answers (made before issue #142, or answered on Specify since): every open question the
    product has answered already is answered from it, never asked again. -> the request as it is now."""
    if j is None or j.status not in OPEN or not open_questions(j):
        return j
    kn = assistant.known(l.questions, getattr(l, "confirmed", None))
    qs, changed = [], False
    for q in j.questions or []:
        k = None if (q.get("answer") or "").strip() or q.get("assumed") else assistant.answered_by(q.get("text"), kn)
        if k is not None:
            q, changed = dict(q, answer=k["answer"], known=k["how"]), True
        qs.append(dict(q))
    if not changed:
        return j
    with db.Session() as s:
        jj = s.get(db.BridgeJob, j.id)
        jj.questions = qs
        jj.status = "ready" if not open_questions(jj) else "asking"
        s.commit()
    return _job(l, j.id)


def assumed(j):
    """What the AI assumed (Kushal's retest 30-Nov-2026): for each question left open, the AI's own answer to it ("LED profile
    under the drawer, 20 from the front"), not the question; then its other assumptions. Older requests (no answer stored)
    say which question it was."""
    return [q.get("assume") or "Assumed by the AI: %s" % q["text"] for q in (j.questions or []) if q.get("assumed")] + list(j.assumptions or [])


def _check_allowed(o, l, user):
    if not bridge._may_upload(user):
        raise HTTPException(403, "Only designers, coordinators and administrators can ask the AI to draw a product")
    if l.cancelled_at:
        raise HTTPException(400, "Product %d was cancelled" % l.no)
    why = bridge._locked(o, l)
    if why:
        raise HTTPException(400, why + " An AI drawing too needs a new revision first.")


@router.post("/orders/{ref}/bridge/{no}/ai")
def start(ref: str, no: int, text: str = Form(""), user=User):
    """Ask AI to draw it: the request goes to the AI, which asks before drawing when it is unsure."""
    o, l = _line(ref, no)
    _check_allowed(o, l, user)
    text = " ".join((text or "").split())
    if not text:
        raise HTTPException(400, "Say what the drawing must show, for example: a 450 wide open niche in the middle")
    if not assistant.configured():
        raise HTTPException(400, "The AI is not switched on yet (no API key in Railway), so it cannot draw this. Upload your own drawing instead.")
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
        qs = [dict(q, assumed=False) for q in plan.get("answered") or []] + [dict(q, answer="", assumed=False) for q in plan["questions"]]
        j = db.BridgeJob(line_id=l.id, kind=kind, request=text[:4000], questions=qs,
                         assumptions=plan["assumptions"], said=plan["summary"], status="asking" if open_questions(dict(questions=qs)) else "ready", by=user.name)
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
    if value:
        keep_answer(l.id, qs[k].get("text") or "", qs[k].get("options") or [], value, user.name)
    return _auto_draw(ref, no, jid, user)


def chat_key(text):
    """The key a chat answer is kept under on the product: the same question gets the same key."""
    import hashlib
    return "chat:" + hashlib.sha1(assistant._norm(text or "").encode("utf-8")).hexdigest()[:12]


def keep_answer(line_id, text, options, value, by):
    """#154 / v5 N18: an answer given in the chat is kept on the product as an answered question (who, when), so it shows on
    the product's details and is never asked again by the AI or on the next request. The same question answered again
    replaces the earlier answer. Empty text or answer: nothing kept."""
    text, value = " ".join((text or "").split())[:500], " ".join((value or "").split())[:300]
    if not text or not value:
        return None
    key = chat_key(text)
    with db.Session() as s:
        q = s.scalar(select(db.Question).where(db.Question.line_id == line_id, db.Question.key == key))
        if q is None:
            q = db.Question(line_id=line_id, key=key, text=text, options=[str(o)[:120] for o in options or []][:8])
            s.add(q)
        q.answer, q.answered_by, q.answered_at = value, (by or "")[:120], db.now()
        s.commit()
        return q.id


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


def _auto_draw(ref, no, jid, user):
    """v5 N30 (Kushal 8-Dec-2026): once the last question is answered, the drawing is made by itself (no Draw button to find).
    A failure is logged; the AI drawing box still offers Draw."""
    try:
        with db.Session() as s:
            j = s.get(db.BridgeJob, jid)
            ready = j is not None and j.status == "ready"
        if ready and assistant.configured():
            return draw(ref, no, jid, user=user)
    except HTTPException as e:
        log.info("AI bridge %s Product %d request %d: not drawn by itself (%s)", ref, no, jid, e.detail)
    except Exception:
        log.exception("AI bridge %s Product %d request %d: not drawn by itself", ref, no, jid)
    return RedirectResponse(_view_url(ref, no) + "#bridgebox", status_code=303)


@router.post("/orders/{ref}/bridge/{no}/ai/{jid}/draw")
def draw(ref: str, no: int, jid: int, user=User):
    """The AI writes the blocks product file; the approved engine draws it; the automatic checks run; it becomes the product's
    BRIDGE preview, waiting for the hand check. An engine request is filed."""
    o, l = _line(ref, no)
    _check_allowed(o, l, user)
    j = fill_known(_job(l, jid), l)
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
        hint = crank_hint(reply, sp.get("hardware"))                  # issue #135: each shutter's hinges on its own hardware list
        chosen = _carried_cranks(l.drawing, blocks)
        plan = hinge_plan(blocks, hint, chosen)
        blocks = put_hinges(blocks, plan)
        per, _, assumed_hw, _ = bought_in(blocks, base, reply, j.request)    # issue #142: bought-in items on each part's own list
        blocks = put_bought(blocks, per)
        sp["model"] = dict(type="blocks", blocks=blocks)
        if has_panel_build(edir) and panel_build_ok(blocks):          # v5 N25 (#193): boards built as panels: joints, drilling, cutting
            sp["model"]["panel_build"] = True
        sizes = [x for x in reply["sizes"]] + [float(a) for _, a in answers if a.replace(".", "", 1).isdigit()]
        if has_block_dims(edir):                                      # engine #50 (v30): a dimension line for every size given
            dims = bridgecheck.dims_for(blocks, sizes, base)
            if dims:
                sp["model"]["dims"] = dims
        bb = bridgecheck._bbox(blocks)
        if kind == "new" or not sp["item"].get("product_code"):
            sp["item"]["product_code"] = "%d x %d x %d" % tuple(bb)
        sp["hardware"] = bridge_hardware(sp.get("hardware") or [], blocks, reply, base, plan=plan, request=j.request)
        key = "%d/line%d/aibridge/%d" % (o.id, no, jid)
        try:
            try:
                files = engines.draw(sp, key, edir)
            except RuntimeError as e:
                if "parts list" not in str(e).lower() or not sp["model"].pop("panel_build", None):
                    raise
                log.warning("AI bridge %s Product %d request %d: drawn without panel build (%s)", ref, no, jid, e)
                files = engines.draw(sp, key, edir)                   # the parts list did not suit the panel rules: drawn as before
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
        from . import improvements                                    # v5 N24: grouped, with the parts list and a picture
        rq = improvements.file(s, ref, l.name.split("(")[0].strip(), kind, j.request, user.name,
                              parts=parts_table(blocks), picture=files.get("png") or "",
                              text=("AI drawing for Product %d: %s" % (no, j.request)
                                    + (". Answers: " + "; ".join("%s %s" % qa for qa in answers) if answers else "")
                                    + (". Assumed: " + "; ".join(assumed(j) + assumed_hw) if assumed(j) + assumed_hw else "")
                                    + (". Bill of material not made: " + bom_why if bom_why else "")
                                    + ". AI drawing: /orders/%s/view/%d" % (ref, no))[:2000])
        s.flush()
        line = s.get(db.OrderLine, l.id)
        d = line.drawing or db.Drawing()
        line.drawing = d
        n = int(bridge.info(d).get("upload") or 0) + 1 if d.engine_version == bridge.BRIDGE else 1
        sp["bridge"] = dict(upload=n, request=rq.id, by=user.name, at=db.now().isoformat(), checked_by="", checked_at="", files=["pdf", "dxf", "bom"],
                            ai=jid, kind=kind, assumed=assumed(j) + assumed_hw, auto_ok=bridgecheck.passed(auto), said=reply["said"],
                            bom_error=bom_why, sizes=sizes, crank_hint=hint, cranks=chosen, bought=True,
                            panel_build=bool(sp["model"].get("panel_build")))
        if bom_n is not None:
            _bom_file(files, o, no, jid)
        d.engine_version, d.status, d.error, d.made_by, d.made_at, d.spec, d.files = bridge.BRIDGE, "preview", "", user.name, db.now(), sp, files
        jj = s.get(db.BridgeJob, jid)
        jj.status, jj.spec, jj.files, jj.auto, jj.request_id, jj.said = "drawn", sp, files, auto, rq.id, reply["said"]
        for t_ in s.scalars(select(db.AiTurn).where(db.AiTurn.line_id == l.id, db.AiTurn.status == "trial")):
            t_.status = "undone"                                      # the bridge drawing replaced the drawing they were made on
        if sp["model"].get("panel_build"):                            # v5 N25 part 3: the first ones built as boards, for Kushal's review
            _ask_review(s, ref, l, user)
        s.add(db.Message(order_id=o.id, who="desk", text="Product %d: AI drawing v%d by %s (%s). Drawing improvement #%d asked for. %s Before sending: %s." % (
            no, n, user.name, reply["said"] or j.request[:120], rq.id,
            "Automatic checks passed." if bridgecheck.passed(auto) else "Automatic checks FAILED: " + "; ".join(c["note"] for c in auto if not c["ok"]) + ".",
            "the hand check ('%s')" % bridge.CHECK)))
        s.commit()
    return RedirectResponse(_view_url(ref, no) + "#bridgebox", status_code=303)


def _bom_file(files, o, no, jid):
    files["bom"], files["bom_name"] = os.path.join(engines.FILES, "%d/line%d/aibridge/%d-bom.xlsx" % (o.id, no, jid)), "Bridge BOM Product %d.xlsx" % no


def _carried_cranks(d, blocks):
    """The cranks the user picked on the last bridge drawing, for the shutters drawn again exactly where they were."""
    if d is None or not is_ai(d):
        return {}
    was = {b["name"]: [round(v) for v in b["box"]] for b in (d.spec.get("model") or {}).get("blocks") or []}
    now = {b["name"]: [round(v) for v in b["box"]] for b in blocks}
    return {k: v for k, v in (bridge.info(d).get("cranks") or {}).items() if v in CRANKS and k in now and was.get(k) == now[k]}


MADE_OF = dict(board="Board", ms="MS", acc="Bought-in")
BAND_WORD = {"2": "2 mm", "0.8": "0.8 mm", "": "none"}


def _touch(a, b, tol=0.6):
    """Two boxes touch face to face: they meet on one axis and overlap on the other two."""
    meet = sum(1 for i in range(3) if abs(a[i + 3] - b[i]) <= tol or abs(b[i + 3] - a[i]) <= tol)
    over = sum(1 for i in range(3) if min(a[i + 3], b[i + 3]) - max(a[i], b[i]) > tol)
    return meet >= 1 and over >= 2


def parts_table(blocks):
    """v5 N25 (#193): the AI's parts list as a table beside the drawing: [dict(name, size, made, band, joins, hardware)].
    Size is length x width x thickness for a board, the box size otherwise; Joins lists the boards it meets face to face.
    A part without a box (an outline) shows its name only. Never fails on old or empty data."""
    rows, boxes = [], {}
    for b in blocks or []:
        bx = b.get("box") if isinstance(b.get("box"), (list, tuple)) and len(b.get("box")) == 6 else None
        if bx:
            boxes[b.get("name")] = [min(bx[0], bx[3]), min(bx[1], bx[4]), min(bx[2], bx[5]), max(bx[0], bx[3]), max(bx[1], bx[4]), max(bx[2], bx[5])]
    for b in blocks or []:
        n = str(b.get("name") or "")
        made = MADE_OF.get(b.get("mat") or "board", "Board")
        bx = boxes.get(n)
        size = ""
        if bx:
            d = sorted([round(bx[3] - bx[0]), round(bx[4] - bx[1]), round(bx[5] - bx[2])], reverse=True)
            size = "%d x %d x %d" % tuple(d)
        band = ""
        if made == "Board":
            e4 = b.get("band4")
            band = " / ".join(BAND_WORD.get(str(e), str(e)) for e in e4) if e4 else "standard"
        joins = []
        if made == "Board" and bx:
            joins = [m for m, o in boxes.items() if m != n and _touch(bx, o)
                     and MADE_OF.get(next((x.get("mat") or "board") for x in blocks if x.get("name") == m), "Board") == "Board"]
        hw = ", ".join("%s x %s" % (h.get("item", ""), h.get("qty", 1)) for h in b.get("hardware") or [] if h.get("item"))
        rows.append(dict(name=n.replace("_", " "), size=size, made=made, band=band, joins=", ".join(j.replace("_", " ") for j in joins), hardware=hw))
    return rows


def ai_boxes(blocks, part_map, kind="change"):
    """v5 N25 / hard rule 2: where the parts the AI built sit on the sheet, as blue boxes: [dict(x, y, w, h, name)] in % of the
    sheet. A change marks the parts it added or moved ("ai" on the block); a whole product drawn by the AI marks every part.
    Old drawings (no "ai" marks) and drawings without a part map show none."""
    if not blocks or not part_map:
        return []
    names = {b.get("name") for b in blocks if b.get("ai") or kind == "new"}
    out = []
    for q in part_map:
        if q.get("part") not in names or q.get("view") not in ("front", "side", "top", "iso") or q.get("kind") in ("hole", "bore", "drill", "opening"):
            continue
        x0, y0, x1, y1 = q["box"]
        out.append(dict(x=round(x0 * 100, 2), y=round(y0 * 100, 2), w=round(max(x1 - x0, 0.004) * 100, 2), h=round(max(y1 - y0, 0.004) * 100, 2),
                        name=q["part"].replace("_", " ")))
    return out


def has_panel_build(edir):
    """True when the approved engines build a blocks parts list as panels (engine proposal engine-parts-list-boards, desk #193):
    joints, hinges by crank, drilling and cutting list found from the boards, as on an engine product."""
    try:
        return "def panel_blocks(" in open(os.path.join(edir or engines.ENGINES_DIR or "", "tool", "encore_drawing.py"), encoding="utf-8").read()
    except OSError:
        return False


def panel_build_ok(blocks):
    """The AI's parts list can go through the panel rules: at least two boards, each a plain box 3 to 40 mm thick, every part
    named once. Anything else (a solid wood top, an outline, a name used twice) is drawn as before, so nothing stops."""
    names = [b.get("name") for b in blocks or []]
    if len(set(names)) != len(names):
        return False
    boards = [b for b in blocks or [] if (b.get("mat") or "board") == "board"]
    if len(boards) < 2:
        return False
    for b in boards:
        if b.get("poly") or not b.get("box") or len(b["box"]) != 6:
            return False
        x0, y0, z0, x1, y1, z1 = b["box"]
        if not 3 <= min(abs(x1 - x0), abs(y1 - y0), abs(z1 - z0)) <= 40:
            return False
    return True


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
    elif re.search(r"names no crank|names more than one crank", msg):
        msg += " (Pick the hinge crank in the AI drawing box.)"
    elif re.search(r"no hinge is listed in its hardware list", msg):
        msg += " (Press Add the hinges in the AI drawing box.)"
    return msg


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
    # the product's own sheet: "09 T" up to engine v39, "Product 9 T" from v40 (encore-approved #58); the cut-list columns are the same
    ws = next((w for w in wb.worksheets if w.title[:2].isdigit() or re.match(r"Product \d+\b", w.title)), None)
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


# ---- hinges on a bridge drawing already made (issue #135) ---------------------------------------------------------------------

def needs_bought(d):
    """True when an AI bridge drawing made before issue #142 has a bought-in part that is not on its own hardware list."""
    return not bridge.info(d).get("bought") and bought_missing((d.spec.get("model") or {}).get("blocks") or [])


def hinge_box(o, l, sh, user):
    """What the Bridge box shows about the hinges and bought-in items of the AI bridge drawing shown, or None when there is
    nothing to do: the shutters whose crank the user must pick (recommended first), or one button ("Add the hinges", "Add the
    bought-in items" or both) for a drawing made before the desk listed them (issues #135, #142). Never for an issued or
    client-approved drawing."""
    d = l.drawing
    if sh.get("r") is not None or d is None or d.status != "preview" or not is_ai(d) or getattr(l, "issued_current", False):
        return None
    blocks = (d.spec.get("model") or {}).get("blocks") or []
    need_h, need_b = hinges_missing(blocks), needs_bought(d)
    if not (need_h or need_b) or bridge._locked(o, l):
        return None
    b = bridge.info(d)
    plan = hinge_plan(blocks, b.get("crank_hint", ""), b.get("cranks"))
    why = ("Accept or Undo the change first." if getattr(l, "ai_waiting", False) else
           "" if bridge._may_upload(user) else "A designer, coordinator or administrator adds the hinges.")
    label = "Add the hinges and bought-in items" if need_h and need_b else "Add the hinges" if need_h else "Add the bought-in items"
    return dict(plan=plan, ask=[p for p in plan if not p["crank"]] if need_h else [], cranks=list(CRANKS.items()), may=not why, why=why,
                hinges=need_h, bought=need_b, label=label)


def _fix_hardware(hw, plan):
    """The sheet's hardware list with the hinge lines counted again (the desk's lines replace any hinge line there)."""
    keep = [dict(h) for h in hw or [] if "hinge" not in (h.get("desc") or "").lower()]
    at = next((k for k, h in enumerate(hw or []) if "hinge" in (h.get("desc") or "").lower()), 0)
    at = min(at, len(keep))
    out = keep[:at] + [dict(id="", desc=ln + " (bridge drawing, counted by the desk)", image=None) for ln in hinge_lines(plan)] + keep[at:]
    for k, h in enumerate(out, 1):
        h["id"] = "HW-%02d" % k
    return out


def _fix_bought(hw, lines):
    """The sheet's hardware list with the bought-in lines of issue #142: the desk's old "(as drawn)" lines of the drawn parts
    (not the handles) are replaced by the lines with the size and quantity, as on each part's own list."""
    keep = [dict(h) for h in hw or [] if not re.search(r"\(as drawn\) \(bridge drawing, counted by the desk\)$|^LED driver", h.get("desc") or "")
            or re.search(r"handle|knob", h.get("desc") or "", re.I)]
    out = keep + [dict(id="", desc=ln + " (bridge drawing, counted by the desk)", image=None) for ln in lines]
    for k, h in enumerate(out, 1):
        h["id"] = "HW-%02d" % k
    return out


def _recheck(auto, blocks, sp, pdf, bom_n, bom_why, bought=False):
    """The automatic checks after the hinges changed: the bill of material, the hinge count of the hardware list and the sheet
    are checked again; the sizes and parts did not change, so their checks stand. bought: the bought-in items were listed
    again (issue #142), so the whole hardware check runs again."""
    out, seen = [], set()
    for c in auto or []:
        t = c.get("title")
        seen.add(t)
        if t == "Bill of material matches the drawing":
            c = bridgecheck.bom_matches(blocks, bom_n, bom_why)
        elif t == "Hardware list follows the drawing" and bought:
            c = bridgecheck.hardware_listed(blocks, sp)
        elif t == "Hardware list follows the drawing":
            why = [w for w in (c.get("note") or "").split("; ") if w and not re.search(r"need \d+ hinges", w)]
            why = [x for x in [bridgecheck.hinge_reason(blocks, sp)] if x] + why
            c = dict(c, ok=not why, note="; ".join(why))
        elif t == "Sheet format and title block":
            c = bridgecheck.sheet_format(pdf, sp)
        out.append(dict(c))
    if "Bill of material matches the drawing" not in seen:
        out.append(bridgecheck.bom_matches(blocks, bom_n, bom_why))
    return out


@router.post("/orders/{ref}/bridge/{no}/hinges")
def add_hinges(ref: str, no: int, name: str = Form(""), crank: str = Form(""), user=User):
    """Add the hinges (issue #135): lists each shutter's hinges on the AI bridge drawing's hardware list - with the crank the
    drawing shows, or the one the user picks here for a shutter (name) the drawing doesn't tell - draws it again on the
    engine and makes the bill of material again. The hand check is needed again. Issued or approved drawings never change."""
    o, l = _line(ref, no)
    _check_allowed(o, l, user)
    d = l.drawing
    if d is None or d.status != "preview" or not is_ai(d):
        raise HTTPException(400, "Product %d has no AI drawing to add hinges to" % no)
    if getattr(l, "issued_current", False):
        raise HTTPException(400, "This drawing is issued, so it never changes. Raise a new revision first.")
    if getattr(l, "ai_waiting", False):
        raise HTTPException(400, "Accept or Undo the change first")
    crank, name = (crank or "").strip(), (name or "").strip()
    if crank and crank not in CRANKS:
        raise HTTPException(400, "Pick 0 crank (full overlay), 8 crank (half overlay) or 16 crank (inset)")
    blocks = copy.deepcopy((d.spec.get("model") or {}).get("blocks") or [])
    b = bridge.info(d)
    chosen = dict(b.get("cranks") or {})
    names = [x["name"] for x in bridgecheck.shutters(blocks)]
    need_b = needs_bought(d)                                          # issue #142: made before the bought-in items were listed
    if not names and not need_b:
        raise HTTPException(400, "This drawing has no shutter, so it needs no hinges")
    if name:
        if name not in names:
            raise HTTPException(400, "There is no shutter %s on this drawing" % name)
        if not crank:
            raise HTTPException(400, "Pick the hinge crank for %s" % name)
        chosen[name] = crank
    plan = hinge_plan(blocks, b.get("crank_hint", ""), chosen)
    new = put_hinges(blocks, plan)
    jid = int(b["ai"])
    with db.Session() as s:
        jj = s.get(db.BridgeJob, jid)
        request = jj.request if jj else ""
    assumed_hw, lines = [], []
    if need_b:                                                        # the engine's own parts are not known any more: every
        per, lines, assumed_hw, _ = bought_in(new, (), dict(said=b.get("said", "")), request)   # non-board part is listed
        new = put_bought(new, per)
    if new == blocks:
        raise HTTPException(400, "The hinges are already on the hardware list")
    sp = copy.deepcopy(d.spec)
    sp["model"]["blocks"] = new
    sp["hardware"] = _fix_hardware(sp.get("hardware"), plan) if names else [dict(h) for h in sp.get("hardware") or []]
    if need_b:
        sp["hardware"] = _fix_bought(sp["hardware"], lines)
    edir, _ = engines.dir_for(l.engine_for)
    try:
        files = engines.draw(sp, "%d/line%d/aibridge/%d-hinges-%d" % (o.id, no, jid, int(datetime.datetime.now().timestamp() * 1000)), edir)
    except RuntimeError as e:
        raise HTTPException(400, "The desk could not draw it again: %s" % e)
    bom_why = ""
    try:
        bom_n = _bom_panels(sp, o, no, jid, edir)
    except RuntimeError as e:
        bom_n, bom_why = None, bom_reason(str(e))
        log.warning("AI bridge %s Product %d request %d (hinges): the bill of material could not be made: %s", ref, no, jid, e)
    with db.Session() as s:
        jj = s.get(db.BridgeJob, jid)
        auto = _recheck(jj.auto if jj else [], new, sp, files["pdf"], bom_n, bom_why, bought=need_b)
        sp["bridge"] = dict(b, auto_ok=bridgecheck.passed(auto), bom_error=bom_why, cranks=chosen, checked_by="", checked_at="", bought=True,
                            assumed=list(b.get("assumed") or []) + [a for a in assumed_hw if a not in (b.get("assumed") or [])])
        if bom_n is not None:
            _bom_file(files, o, no, jid)
        dd = s.get(db.OrderLine, l.id).drawing
        dd.spec, dd.files, dd.made_by, dd.made_at = sp, files, user.name, db.now()
        if jj:
            jj.auto, jj.spec, jj.files = auto, sp, files
        s.add(db.Message(order_id=o.id, who="desk", text="Product %d: %s listed on the AI drawing by %s: %s. %s" % (
            no, "hinges and bought-in items" if names and need_b else "hinges" if names else "bought-in items", user.name,
            "; ".join((hinge_lines(plan) if names else []) + lines),
            "Bill of material made." if bom_n is not None else "Bill of material not made: " + bom_why)))
        s.commit()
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


# ---- v5 N25 part 3 (#193): rebuild an AI drawing as boards -------------------------------------------------------------------

REVIEW_TAG = "Built as boards - for Kushal's review"
REVIEW_FIRST = 3                                   # the first products built this way wait for Kushal's review (Approvals)


def boards_offer(l, edir=None):
    """True when the AI drawing of this product can be drawn again as boards: an AI drawing (blocks) not built as boards yet,
    never sent to the client, on engines that have the board rules, with a parts list that suits them."""
    d = l.drawing
    if d is None or not is_ai(d) or d.status != "preview" or l.revisions:
        return False
    sp = d.spec or {}
    m = sp.get("model") or {}
    if m.get("type") != "blocks" or m.get("panel_build") or (sp.get("bridge") or {}).get("panel_build"):
        return False
    if not has_panel_build(edir or engines.dir_for(l.engine_for)[0]):
        return False
    return panel_build_ok(m.get("blocks") or [])


def review_count():
    with db.Session() as s:
        return s.scalar(select(func.count()).select_from(db.EngineRequest).where(db.EngineRequest.text.startswith(REVIEW_TAG))) or 0


def _ask_review(s, ref, l, user):
    """The first REVIEW_FIRST products built as boards go to Approvals for Kushal's look before the old way is switched off."""
    if review_count() >= REVIEW_FIRST:
        return
    s.add(db.EngineRequest(order_ref=ref[:80], product=l.name.split("(")[0].strip(), asked_by=user.name,
                           text=("%s: Product %d. Check the joints, drilling and cutting list of this AI-built product. /orders/%s/view/%d"
                                 % (REVIEW_TAG, l.no, ref, l.no))[:2000]))


@router.post("/orders/{ref}/aibridge/{no}/boards")
def rebuild_boards(request: Request, ref: str, no: int, confirm: str = Form(""), user=User):
    """Draws the same AI parts again with the board rules (joints, hinges by crank, drilling, cutting list). First shown beside
    the current drawing; Replace makes it the product's drawing (hand check again). Sent drawings are never redrawn."""
    o, l = _line(ref, no)
    _check_allowed(o, l, user)
    edir, ver = engines.dir_for(l.engine_for)
    if not boards_offer(l, edir):
        raise HTTPException(400, "Product %d cannot be drawn again as boards (sent already, not an AI drawing, or the parts do not suit the board rules)" % no)
    d = l.drawing
    b = bridge.info(d)
    cand = b.get("candidate") or {}
    with db.Session() as s:
        if confirm and cand.get("kind") == "boards" and cand.get("files"):
            sp, files = cand["spec"], cand["files"]
        else:
            sp = copy.deepcopy(d.spec)
            sp["model"]["panel_build"] = True
            sp.pop("bridge", None)
            try:
                files = engines.draw(sp, "%d/line%d/aibridge/boards" % (o.id, no), edir)
            except RuntimeError as e:
                s.add(db.Message(order_id=o.id, who="desk", text="Product %d: could not be drawn as boards, so the AI drawing stays. %s" % (no, str(e)[:300])))
                s.commit()
                return RedirectResponse(_view_url(ref, no) + "#bridgebox", status_code=303)
            dd = s.get(db.OrderLine, l.id).drawing
            bb = bridge.info(dd); bb["candidate"] = dict(kind="boards", ver=ver, spec=sp, files=files)
            dd.spec = dict(dd.spec, bridge=bb)
            s.commit()
            if not confirm:
                return T.TemplateResponse(request, "bridge_compare.html", ctx(user, o=o, l=s.get(db.OrderLine, l.id), ver=ver, boards=True))
        dd = s.get(db.OrderLine, l.id).drawing
        bb = dict(bridge.info(dd)); bb.pop("candidate", None)
        bb.update(panel_build=True, checked_by="", checked_at="")        # the hand check is done again on the new drawing
        sp = dict(sp, bridge=bb)
        try:
            bom_n = _bom_panels(sp, o, no, int(bb.get("ai") or 0), edir)
        except RuntimeError:
            bom_n = None
        if bom_n is not None:
            _bom_file(files, o, no, int(bb.get("ai") or 0))
        dd.spec, dd.files, dd.made_by, dd.made_at = sp, files, user.name, db.now()
        _ask_review(s, ref, l, user)
        s.add(db.Message(order_id=o.id, who="desk", text="Product %d drawn again as boards by %s: joints, drilling and cutting list made. Check it by hand again before sending." % (no, user.name)))
        s.commit()
    return RedirectResponse(_view_url(ref, no) + "#bridgebox", status_code=303)
