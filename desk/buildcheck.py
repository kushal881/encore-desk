"""v5 N20: the hidden build check of every drawing (mockup v5, Product screen).

It runs on what the approved engine drew and adds nothing to the engine itself:
  * red   = must be fixed before the drawing is sent: a clash, an isometric that is not a true view, a joinery or metal-shop
            problem the engine reported (it always builds and warns), a board bigger than one sheet, a shelf span over 1000;
  * amber = confirm before sending: a shelf span over 900, a top that overhangs its legs a lot (toppling), a tall narrow
            storage (fix it to the wall).
Amber items are confirmed by whoever is drawing; a red item may be kept as it is only by Kushal or Sushil. An answer holds for
the drawing it was given on: a new drawing is checked again. Drawings made before this check (old data) show "not checked".
"""
import re
from sqlalchemy import select
from . import db, engines

BOARD_MAX = (2420, 1810)                 # 2440 x 1830 board after trimming (Encore panel saw)
SPAN_AMBER, SPAN_RED = 900, 1000         # 18 mm shelf span (Standards; Kushal 4/5-Dec-2026)
OVERHANG_AMBER = 400                     # top beyond its supports, any side
TALL_H, TALL_D = 1800, 450               # tall storage that should be fixed to the wall

ENGINE_KIND = (("CLASH", "Clash"), ("ISO TRUE VIEW", "Isometric not a true view"), ("PRODUCTION JOINERY", "Joinery"),
               ("METAL SHOP STEPS", "Metal shop"), ("MARK", "Sheet marks"))


def _names(text):
    return re.findall(r"'([^']+)'", text or "")


def from_engine(files):
    """Red items from what the engine reported while drawing (failed checks and always-build warnings)."""
    out = []
    for c in (files or {}).get("checks") or []:
        if c.get("ok") is False:
            out.append(dict(key="engine:%s" % c.get("key"), level="red", title=c.get("title") or "Automatic check",
                            text=c.get("note") or "Failed", parts=_names(c.get("note"))))
    for w in (files or {}).get("warnings") or []:
        title = next((t for k, t in ENGINE_KIND if w.upper().startswith(k)), "Design rule")
        if title == "Clash" and any(i["key"] == "engine:clash" for i in out):
            continue                                                    # already said by the clash check
        out.append(dict(key="warn:%s" % w[:120], level="red", title=title, text=w, parts=_names(w)))
    return out


def _dims(b):
    return b[3] - b[0], b[4] - b[1], b[5] - b[2]


def from_parts(model, parts):
    """Amber and red items from the 3D parts of the model (engines.model_parts)."""
    out = []
    boards = [p for p in parts if p.get("mat") == "board"]
    for p in boards:
        x, y, z = _dims(p["box"])
        a, b, t = sorted((x, y, z), reverse=True)
        if t <= 40 and (a > BOARD_MAX[0] + 0.5 or b > BOARD_MAX[1] + 0.5):
            out.append(dict(key="board:%s" % p["name"], level="red", title="Board size", parts=[p["name"]],
                            text="%s is %d x %d: bigger than one board (%d x %d after trimming). Split it or join two boards."
                                 % (p["name"], round(a), round(b), BOARD_MAX[0], BOARD_MAX[1])))
        if re.search(r"shelf", p["name"], re.I) and z <= 19.5:
            span = max(x, y)
            if span > SPAN_AMBER + 0.5:
                red = span > SPAN_RED + 0.5
                out.append(dict(key="span:%s" % p["name"], level="red" if red else "amber", title="Shelf span", parts=[p["name"]],
                                text="%s spans %d mm (%s %d). %s" % (p["name"], round(span), "over" if red else "more than", SPAN_RED if red else SPAN_AMBER,
                                     "Add a partition or use a thicker shelf." if red else "Confirm it will not sag, or add a partition.")))
    tops = [p for p in parts if re.match(r"top(_|$)", p["name"]) and p.get("mat") in ("board", "acc")]
    feet = [p for p in parts if p["box"][2] <= 25 and p not in tops and not re.match(r"top", p["name"])]
    if tops and feet:
        t = (min(p["box"][0] for p in tops), min(p["box"][1] for p in tops), max(p["box"][3] for p in tops), max(p["box"][4] for p in tops))
        f = (min(p["box"][0] for p in feet), min(p["box"][1] for p in feet), max(p["box"][3] for p in feet), max(p["box"][4] for p in feet))
        over = dict(left=f[0] - t[0], front=f[1] - t[1], right=t[2] - f[2], back=t[3] - f[3])
        side, mm = max(over.items(), key=lambda kv: kv[1])
        if mm > OVERHANG_AMBER:
            out.append(dict(key="overhang:%s" % side, level="amber", title="Stability", parts=[tops[0]["name"]],
                            text="The top overhangs its supports by %d mm at the %s. Check it cannot tip when leant on." % (round(mm), side)))
    if parts and (model or {}).get("type") in ("storage", "cabinet", "wardrobe", "shutter_storage", "planter_storage"):
        H = max(p["box"][5] for p in parts) - min(p["box"][2] for p in parts)
        D = max(p["box"][4] for p in parts) - min(p["box"][1] for p in parts)
        if H > TALL_H and D < TALL_D:
            out.append(dict(key="tall", level="amber", title="Stability", parts=[],
                            text="%d high and only %d deep: fix it to the wall (anti-tip bracket)." % (round(H), round(D))))
    return out


def rules(d):
    """The part rules of drawing d, worked out once and kept on the drawing (old drawings: worked out on first look).
    -> list, or None when the engine cannot list the parts."""
    files = d.files or {}
    if "build_rules" in files:
        return files["build_rules"]
    model = (d.spec or {}).get("model")
    if not model or d.status != "preview":
        return None
    try:
        got = from_parts(model, engines.model_parts(model, engines.dir_for(d.engine_version)[0]))
    except Exception:                                                   # an engine that cannot list the parts: not checked
        return None
    with db.Session() as s:
        dd = s.get(db.Drawing, d.id)
        if dd is not None:
            dd.files = dict(dd.files or {}, build_rules=got)
            s.commit()
    return got


def drawing_at(d):
    return d.made_at.isoformat() if d is not None and d.made_at else ""


def items(l):
    """The build check of product l's current drawing. -> dict(state, items, red, amber) where each item has
    key, level, title, text, parts, ack (None | dict(state, by)). state: checked | not_checked | none."""
    d = l.drawing
    if d is None or d.status != "preview":
        return dict(state="none", list=[], red=0, amber=0)
    got = from_engine(d.files)
    r = rules(d)
    got += r or []
    with db.Session() as s:
        acks = {a.key: a for a in s.scalars(select(db.BuildAck).where(db.BuildAck.line_id == l.id, db.BuildAck.drawing_at == drawing_at(d)))}
    for i in got:
        a = acks.get(i["key"])
        i["ack"] = dict(state=a.state, by=a.by) if a else None
    open_ = [i for i in got if not i["ack"]]
    return dict(state="checked" if r is not None or "checks" in (d.files or {}) else "not_checked", list=got,
                red=sum(1 for i in open_ if i["level"] == "red"), amber=sum(1 for i in open_ if i["level"] == "amber"))


def blocking(l):
    """Why the build check stops sending, in plain words, or ''."""
    b = items(l)
    if b["red"]:
        return "the build check found %d thing%s to fix" % (b["red"], "s" if b["red"] != 1 else "")
    if b["amber"]:
        return "the build check has %d thing%s to confirm" % (b["amber"], "s" if b["amber"] != 1 else "")
    return ""


def ack(l, key, user, is_admin):
    """Confirms an amber item, or (Kushal or Sushil only) keeps a red item as it is. -> '' or the reason it was refused."""
    b = items(l)
    it = next((i for i in b["list"] if i["key"] == key), None)
    if it is None:
        return "That check is not on this drawing any more."
    if it["ack"]:
        return ""
    if it["level"] == "red" and not is_admin:
        return "Only Kushal or Sushil can keep a red check as it is. Fix it, or ask them."
    with db.Session() as s:
        s.add(db.BuildAck(line_id=l.id, drawing_at=drawing_at(l.drawing), key=key[:200], state="kept" if it["level"] == "red" else "confirmed", by=user.name))
        s.commit()
    return ""


def pins(b, part_map):
    """Red and amber pins on sheet 1 for the open items that name a part on the part map."""
    from .parts import PIN_VIEWS, _clear_spot
    out = []
    if not part_map:
        return out
    for i in b["list"]:
        if i["ack"] or not i["parts"]:
            continue
        for view in PIN_VIEWS:
            q = next((q for q in part_map if q.get("view") == view and q.get("part") in i["parts"] and q.get("box")), None)
            if q:
                x, y = _clear_spot(part_map, q)
                out.append(dict(x=round(x * 100, 2), y=round(y * 100, 2), level=i["level"], text=i["text"], key=i["key"]))
                break
    return out
