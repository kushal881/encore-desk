"""Builds the client specification (the product .json the engine reads) for one order line: the approved template for that
product plus what the order and the answers say. This file never changes how a product is drawn; it only fills in a specification."""
import json, os, re, math, datetime, copy

TEMPLATES = {("workstation", "loop"): "item_workstation_loop_leg.json", ("workstation", "c"): "item_workstation_c_leg.json",
             ("workstation", "tilted"): "item_workstation_tilted_leg.json", ("storage", ""): "item_cabinet_shutters_partition_shelves.json",
             ("pedestal", "1d1s"): "item_pedestal_1drawer_1shutter.json", ("pedestal", "2d"): "item_pedestal_2drawer.json",
             ("pedestal", "3d"): "item_pedestal_3drawer.json", ("manager_table", ""): "item_vertex_table_side_unit.json",
             ("desk", ""): "item_desk_panel_legs.json", ("desk", "c"): "item_workstation_c_leg.json",
             ("desk", "loop"): "item_workstation_loop_leg.json", ("desk", "tilted"): "item_workstation_tilted_leg.json", ("centre_table", ""): "item_centre_table_turned_legs.json",
             ("side_table", ""): "item_side_table_round_pedestal.json", ("kitchen", ""): "item_kitchen_straight.json",
             ("storage", "drawers"): "item_pedestal_3drawer.json", ("storage", "mixed"): "item_pedestal_1drawer_1shutter.json",
             ("planter", ""): "item_cabinet_shutters_partition_shelves.json",
             ("conference", "chancellor_uni"): "item_chancellor_conference_uni.json", ("conference", "rect"): "item_meeting_table_rect.json",
             ("conference", "round"): "item_meeting_table_round.json",
             ("storage", "open"): "item_open_storage.json", ("storage", "console"): "item_console_drawers_over_shutters.json"}
# issue #129: an all-drawer storage is the engine's drawer cabinet (builder storage_combo, one bay of drawers). There is no starter
# file for it, so its sheet (finishes, hardware) starts from the 3-drawer pedestal's and its model is the drawer cabinet's.
# issue #144: drawers and shutters side by side are the same engine builder with a drawer bay and a shutter bay; its sheet
# (finishes, hardware: channel, hinges, drawer lock, handles) starts from the 1 drawer + 1 shutter pedestal's.
TEMPLATE_LABELS = {("planter", ""): "planter storage (planter_storage)",
                   ("storage", "drawers"): "drawer cabinet (storage_combo, drawers)",
                   ("storage", "mixed"): "drawers and shutters (storage_combo, a drawer bay and a shutter bay)",
                   ("storage", "open"): "open storage (shelves, no shutters)",
                   ("storage", "console"): "drawers over shutters (one drawer over each shutter bay)"}
# engines #68 (Kushal 5-Dec-2026): open storage, every clear shelf span at most 1000, openings about 330 high to take files
OPEN_SPAN, OPEN_PITCH = 1000, 348
OPEN_NAME = re.compile(r"\bopen\s+(storage|shel(f|ves)|unit|rack|bookcase)|\bbook\s*(case|shelf)|\bopen\s+shelving", re.I)
# what the desk draws on the engine as a drawer cabinet; outside these it is an AI bridge drawing + an engine request (rule 2)
DRAWER_CABINET = dict(drawers=(1, 6), L=(300, 1000), D=(350, 650), H=(400, 1200), front=(120, 450))
# issue #144: a storage with drawers and shutters, drawn as storage_combo with the bays side by side (equal widths, in the order
# the quotation names them). The drawer bay keeps the drawer cabinet's limits; shutters are never wider than 525 (Encore rule).
COMBO = dict(L=(600, 2400), shutter_w=(150, 525), shutter_per=500)
KITCHEN_WIDTHS = (300, 450, 600, 800, 900)                                # the Encore kitchen standard (Kushal 28-Nov-2026)


def kitchen_modules(text, run):
    """"600 sink, 800, 800, 800" -> [dict(w=600, kind="sink"), dict(w=800), ...]. "" / "none" -> []. Anything else that
    can't be read, or a width that is not a kitchen standard width, is said plainly (CannotDraw), never guessed."""
    text = (text or "").strip()
    if not text or text.lower() in ("none", "no", "nil", "-", "0"):
        return []
    out = []
    for tok in re.split(r"[,;+]|\band\b", text):
        tok = tok.strip()
        if not tok:
            continue
        m = re.fullmatch(r"(\d{3})\s*(mm)?\s*(sink)?(\s*unit)?", tok, re.I)
        if not m:
            raise CannotDraw('The %s units "%s" could not be read at "%s". Write them left to right in mm, for example: 600 sink, 800, 800' % (run, text, tok))
        w = int(m.group(1))
        if w not in KITCHEN_WIDTHS:
            raise CannotDraw("A %s unit of %d mm is not a kitchen standard width (%s). Drawer, tall and other units need the next drawing version, "
                             "or the AI draws them." % (run, w, " / ".join(map(str, KITCHEN_WIDTHS))))
        out.append(dict(w=w, kind="sink") if m.group(3) else dict(w=w))
    return out


def kitchen_accessories(text):
    """"Cutlery tray x2 (B2); Double dustbin (B1)" -> [dict(item, qty, module)]: bought in, placed inside, one BOM line each."""
    out = []
    for tok in re.split(r"[;\n]", text or ""):
        tok = tok.strip().rstrip(".")
        if not tok:
            continue
        mod = re.search(r"\(([^)]*)\)\s*$", tok)
        tok_ = tok[:mod.start()].strip() if mod else tok
        q = re.search(r"\s*[xX×]\s*(\d+)$", tok_)
        out.append(dict(item=(tok_[:q.start()] if q else tok_).strip(), qty=int(q.group(1)) if q else 1, module=mod.group(1).strip() if mod else "the kitchen"))
    return out
TYPE_BY_ANSWER = {t.lower(): f for t, f in __import__("desk.reading", fromlist=["TYPE_OPTIONS"]).TYPE_OPTIONS}


class CannotDraw(Exception):
    """The desk has no approved way to draw this line. Shown to the user as it is; never worked around.
    request = the engine request to file for it (issue #129: the product goes to an AI bridge drawing meanwhile)."""

    def __init__(self, msg="", request=""):
        super().__init__(msg)
        self.request = request


def _mm(text, default=None):
    m = re.search(r"(\d+)\s*mm", text or "", re.I)
    return int(m.group(1)) if m else default


def template_label(key):
    """What Specify shows as the engine template for (family, variant)."""
    f = TEMPLATES.get(key, "")
    return TEMPLATE_LABELS.get(key) or (f[5:-5] if f.startswith("item_") else f)


def variant(family, name, fields, description=""):
    low = name.lower()
    if family == "storage":                                            # issue #129: all drawers / drawers with shutters / shutters
        from .reading import storage_parts, all_drawers
        sp = storage_parts(name, description, fields)
        if OPEN_NAME.search(name) and not re.search(r"shutter|door|drawer", name, re.I):
            return "open"                                              # engines #68: open storage
        if sp["drawers"] != 0 and sp["shutters"] and (sp["stacked"] or (sp["shutter_n"] and sp["drawers"] == sp["shutter_n"] and sp["drawers"] >= 2)):
            return "console"                                           # engines #63: drawers over the shutters, one per bay
        return "drawers" if all_drawers(sp) else "mixed" if sp["drawers"] != 0 else ""
    if family == "conference":                                         # engines #64: conference and meeting tables
        text = "%s %s" % (name, description or "")
        if re.search(r"\bround\b|circular|\bdia(meter)?\b", text, re.I):
            return "round"
        if re.search(r"chancellor", text, re.I):
            return "chancellor_uni" if re.search(r"\buni\b|36\s*mm", text, re.I) else "chancellor"
        if re.search(r"meeting|discussion", name, re.I) and not re.search(r"vertex|axis|zenith|zee|peak|modulus", name, re.I):
            return "rect"
        return ""                                                       # other conference tables: no approved template yet
    if family == "workstation":
        return "c" if re.search(r"\bc[- ]?leg", low) else "tilted" if "tilted" in low else "loop"
    if family == "pedestal":
        d = re.search(r"(\d)\s*drawer", low)
        if "shutter" in low:
            return "1d1s"
        return {"2": "2d", "3": "3d"}.get(d.group(1) if d else "", "")
    if family == "desk":                                               # issue #122: a desk / office table on a metal frame
        from .reading import frame
        fr = frame(name, fields)
        return (fr["leg"] or "metal") if fr else ""
    return ""


PLANTER_ANSWER = {"straight": "straight", "curved ends": "curved", "curved": "curved", "open shelf in the middle": "open_shelf",
                  "open shelf": "open_shelf", "artificial": "artificial", "live": "live"}


def _planter(spec, m, L, D, H, name, description, answers):
    """The engine's planter storage (engines #46): its own model (type planter_storage) on the cabinet's sheet. Style and plants
    come from the line or the answers; an MS frame only when the line asks for one. The engine lists the hardware itself."""
    from .reading import planter_style, planter_plants
    style = planter_style(name, description) or PLANTER_ANSWER.get(answers.get("style", "").strip().lower(), "")
    plants = planter_plants(name, description) or PLANTER_ANSWER.get(answers.get("plants", "").strip().lower(), "")
    if not style or not plants:
        raise CannotDraw("Answer the planter questions first (%s)." % " and ".join(w for w, v in (("which planter storage", style), ("artificial or live plants", plants)) if not v))
    keep = {k: m[k] for k in ("t", "back_t", "gap", "top_rgb", "edgeband", "edgeband_rgb") if k in m}
    m.clear()
    m.update(type="planter_storage", L=L, D=D, H=H, style=style, plants=plants, **keep)
    # Kushal 3-Dec-2026 (desk #177, engines proposal #88): the standard for every new planter storage. The storage top is the
    # planter bottom (no separate planter base; HDHMR for live plants) and, on curved planters, each end is one continuous
    # flexi wall from the base to the planter top. Issued drawings keep the drawing they were sent with (never redrawn).
    m.update(planter_on_storage=True, continuous_ends=True)
    if re.search(r"\bm\.?s\.?\s*frame|metal\s+frame", "%s %s" % (name, description), re.I):
        m["base"] = "ms_frame"
    spec["hardware"] = [dict(id="HW-01", desc="Soft-close hinge, 2 per shutter", image=None)]
    spec["swatches"] = [sw for sw in spec.get("swatches", []) if not re.search(r"handle", sw.get("use", ""), re.I)]


SCREEN_MAX = 1050                     # Kushal 2-Dec-2026: glass and magnetic fabric screens at most 1050 long


def screen_kind(name):
    """The screen the quotation line asks for: "al" (aluminium frame), "glass" (glass, magnetic glass), "fabric" (pin-up,
    magnetic fabric) or "" when it does not say."""
    low = (name or "").lower()
    if re.search(r"\b(al|alu|aluminium|aluminum)\b[^,()]*screen", low):
        return "al"
    if re.search(r"glass[^,()]*screen", low):
        return "glass"
    if re.search(r"(fabric|pin[\s-]*up|magnetic)[^,()]*screen", low):
        return "fabric"
    return ""


def _screen(spec, m, L, w, h, name, engines_dir):
    """The workstation's screen from the quotation (Kushal 2-Dec-2026): never longer than the table top; glass and magnetic
    fabric screens at most 1050 long; an aluminium (AL frame) screen may be as long as the top. An AL screen is the engine's AL
    frame screen (32 thick, on the top, 2 M8 bolts from below), centred when shorter than the top."""
    kind = screen_kind(name)
    if w > L:
        raise CannotDraw("The screen (L%d) is longer than the table top (L%d). That is not possible: correct the product variant in "
                         "Odoo, then read the quotation again." % (w, L))
    if kind != "al":
        if w > SCREEN_MAX:
            raise CannotDraw("A %s screen is at most %d long; this one is L%d. Correct the product variant in Odoo, then read the "
                             "quotation again." % ({"glass": "glass", "fabric": "magnetic fabric"}.get(kind, "glass or fabric"), SCREEN_MAX, w))
        m["screen"].update(w=w, h=h)
        return
    al = json.load(open(os.path.join(engines_dir, "templates", "item_workstation_al_screen.json"), encoding="utf-8"))
    side = (L - w) / 2
    m["screen"] = dict(al["model"]["screen"], h=h, **({"x0": side, "x1_in": side} if side else {}))
    hw = next((x for x in al.get("hardware", []) if "screen" in x.get("desc", "").lower()), None)
    spec["hardware"] = [x for x in spec.get("hardware", []) if not re.search(r"screen|bracket", x.get("desc", ""), re.I)]
    if hw:
        spec["hardware"].insert(0, dict(hw, id="HW-01"))
        for i, x in enumerate(spec["hardware"], 1):
            x["id"] = "HW-%02d" % i
    sw = next((x for x in al.get("swatches", []) if "screen" in x.get("use", "").lower()), None)
    if sw:
        spec["swatches"] = [dict(sw) if "screen" in x.get("use", "").lower() else x for x in spec.get("swatches", [])]


def build(engines_dir, order, line, read, answers, serial, changes=None, finish=None, issue=None):
    """-> the specification dict. answers = {question key: answer text}; changes = confirmed change values;
    finish(text, kind) -> a shade from the finishes library; issue = dict(number folder, serial, revisions) when issuing."""
    changes = changes or {}
    family, fields, name = read["family"], read["fields"], line.name
    if family == "other" and answers.get("family", "").strip().lower() in TYPE_BY_ANSWER:
        family = TYPE_BY_ANSWER[answers["family"].strip().lower()]
    key = (family, variant(family, name, fields, getattr(line, "description", "") or ""))
    if family == "conference" and key[1] == "chancellor":
        raise CannotDraw("The normal Chancellor (25 mm top, 18 gap, 18 board, solid wood edge) has no approved template yet: its solid wood "
                         "edge does not pass the true-view isometric check. Ask the AI to draw it (AI drawing box on the drawing page); a "
                         "drawing improvement is asked for.", request="Normal Chancellor conference table (layered top): %s" % name)
    if family == "conference" and not os.path.exists(os.path.join(engines_dir or "", "templates", TEMPLATES.get(key, "-"))):
        raise CannotDraw("Conference tables are not ready to draw yet: the approved engines can build them (Vertex conference, Peak leg, stadium, "
                         "round) but have no approved starter template for them. This needs a drawing improvement; you can ask for one below.")
    if family == "desk" and key[1] == "metal":
        raise CannotDraw('The quotation asks for this frame: "%s". There is no approved template for a table with this frame '
                         "(the engines know C leg, loop leg and tilted leg). It is not drawn with panel legs or another leg. Ask for a "
                         "drawing improvement below, or ask the AI to draw it." % read.get("frame", {}).get("text", ""))
    if key in (("storage", "open"), ("storage", "console")) and not os.path.exists(os.path.join(engines_dir or "", "templates", TEMPLATES[key])):
        key = ("storage", "old-" + key[1])                              # older approved engines: no template for it yet
    if key == ("storage", "old-console"):
        _combo_fits(name, getattr(line, "description", "") or "", fields)
        key = ("storage", "mixed")
    if key == ("storage", "old-open"):
        raise CannotDraw("No approved template for an open storage (shelves, no shutters) yet. It is not drawn as a shutter "
                         "cabinet. This needs a drawing improvement; you can ask for one below, or ask the AI to draw it.",
                         request="Open storage (floor-standing, shelves, no shutters): %s" % name)
    if key == ("storage", "mixed"):                                    # issue #144: storage_combo, unless it can't say what is asked
        _combo_fits(name, getattr(line, "description", "") or "", fields)
    if key not in TEMPLATES:
        raise CannotDraw("No approved template for this product yet (%s). This needs a drawing improvement; you can ask for one below." % (name.split("(")[0].strip()))
    if family == "kitchen":
        return _kitchen(engines_dir, order, line, read, answers, serial, finish, issue)
    size = read["size"]
    if "size" in answers:
        from .reading import size_answer
        got = size_answer(answers["size"])
        if not got:
            raise CannotDraw('"%s" is not a size. Answer the size question again, like 1200 x 450 x 750.' % answers["size"])
        size = got
    if not size:
        raise CannotDraw("No size for this product.")
    L, D, H = (changes.get(k, v) for k, v in zip("LDH", size))
    spec = json.load(open(os.path.join(engines_dir, "templates", TEMPLATES[key]), encoding="utf-8"))
    spec = copy.deepcopy(spec); spec.pop("_comment", None)
    m = spec["model"]
    m.update(L=L, D=D, H=H)
    if family == "desk" and key[1]:                                    # metal-frame table (issue #122): the approved leg, no screen
        _metal_table(spec, m, L, D, H, fields, read.get("frame") or {}, name, getattr(line, "description", "") or "", finish, engines_dir)
    elif family == "workstation":
        tt = _mm(fields.get("table top"), m.get("top_t", 25))
        m.update(top_t=tt, frame_L=L - 20, frame_D=D - 20, frame_H=H - tt)
        p = re.search(r"(\d+)\s*[*xX]\s*(\d+)", fields.get("under structure", ""))
        if p:
            m["pipe"] = sorted(int(v) for v in p.groups())
        if "grommet" in m:
            m["grommet"]["y"] = D - 100
        s = re.search(r"screen\s*L\s*(\d+)\s*H\s*(\d+)", name, re.I)
        if s and "screen" in m:
            _screen(spec, m, L, int(s.group(1)), int(s.group(2)), name, engines_dir)
        r = re.search(r"(\d+)", fields.get("raceway length", ""))
        if r and "raceway" in m:
            m["raceway"]["L"] = int(r.group(1))
        if "screen" in m:
            m["screen"].update({k: changes[c] for c, k in (("screen_w", "w"), ("screen_h", "h")) if c in changes})
        if "raceway" in m and "raceway_L" in changes:
            m["raceway"]["L"] = changes["raceway_L"]
    elif family == "conference":                                       # engines #64: conference and meeting tables
        tt = _mm(fields.get("table top"), m.get("top_t", 25))
        if key[1] == "round":
            for k in ("L", "D"):
                m.pop(k, None)
            m.update(dia=changes.get("dia", L if L == D or not D else max(L, D)), H=H, top_t=tt if tt != 36 else 25)
        elif key[1] == "rect":
            m.update(top_t=tt, frame_L=L - 20, frame_D=D - 20, frame_H=H - tt)
            if "grommet" in m:
                m["grommet"].update(x=L / 2, y=D / 2)
    elif family == "planter":                                          # engines #46: planter storage ESP 02
        _planter(spec, m, L, D, H, name, getattr(line, "description", "") or "", answers)
    elif family == "storage" and key[1] == "drawers":                 # issue #129: all drawers -> the drawer cabinet
        m = _drawer_cabinet(spec, m, L, D, H, fields, read, answers, name, getattr(line, "description", "") or "")
    elif family == "storage" and key[1] == "open":                    # engines #68: open storage
        m = _open_storage(spec, m, L, D, H, fields, read, answers, changes, engines_dir)
    elif family == "storage" and key[1] == "console":                 # engines #63: drawers over shutters
        m = _console(spec, m, L, D, H, fields, read, answers, name, getattr(line, "description", "") or "")
    elif family == "storage" and key[1] == "mixed":                   # issue #144: a drawer bay and a shutter bay
        m = _combo(spec, m, L, D, H, fields, read, answers, name, getattr(line, "description", "") or "")
    elif family == "storage":
        m["t"] = _mm(fields.get("material"), m.get("t", 18))
        m["shutters"] = max(2, math.ceil(L / 500))
        if m["shutters"] != 3:
            m.pop("partition_after", None)
        said = (read.get("storage") or {}).get("shelves")            # issue #129: a shelf count in the description is used
        if answers.get("shelves", "").strip().isdigit():
            m["shelves"] = int(answers["shelves"])
        elif said is not None:
            m["shelves"] = said
        if "shutters" in changes:
            m["shutters"] = changes["shutters"]; m.pop("partition_after", None)
        if "shelves" in changes:
            m["shelves"] = changes["shelves"]
    elif family == "manager_table":                                    # Vertex table + separate side unit (ENCORE_RULES_PRODUCTS)
        tt = _mm(fields.get("table top"), m.get("top_t", 25))
        m.update(top_t=tt, frame_L=L - 20, frame_D=D - 20, frame_H=H - tt)
        p = re.search(r"(\d+)\s*[*xX]\s*(\d+)", fields.get("under structure", ""))
        if p:
            m["pipe"] = sorted(int(v) for v in p.groups())
        from .reading import size_answer
        u = size_answer(fields.get("side unit", "")) or size_answer(answers.get("unit", ""))
        if u and isinstance(m.get("unit"), dict):
            m["unit"].update(L=u[0], D=u[1], H=u[2])
        if "hinge" in changes and isinstance(m.get("unit"), dict):     # issue #94: the side unit's shutter hinge (engine: unit.hinge)
            m["unit"]["hinge"] = changes["hinge"]
    elif family == "side_table":                                       # round: its diameter is the size's L
        m.pop("L", None)
        m["D"] = L
    elif family == "pedestal":
        m["t"] = _mm(fields.get("material"), m.get("t", 18))
        if answers.get("hinge"):
            m["hinge"] = answers["hinge"].strip().lower()
        elif read.get("hinge"):                                         # issue #129: "Hinge on right side" in the description
            m["hinge"] = read["hinge"]
        if "hinge" in changes:
            m["hinge"] = changes["hinge"]
        if "shutter_h" in m and H != 650:
            m["shutter_h"] = H - 180
    edge = (fields.get("edge band") or fields.get("edgeband") or "").upper()
    if edge and "edgeband" in m:
        m["edgeband"] = edge
    lam = (fields.get("laminate") or answers.get("laminate") or "").upper()     # not on the line: the Specify answer (issue #45)
    fab = (fields.get("fabric") or answers.get("fabric") or "").upper()
    for sw in spec.get("swatches", []):
        use = sw.get("use", "").lower()
        text, kind = (lam, "laminate") if lam and ("laminate" in use or "plpb" in use or "carcass" in use) and "white" not in sw.get("code", "").lower() \
            else (fab, "fabric") if fab and "fabric" in use else ("", "")
        sw.pop("image", None)
        if not text:
            continue
        sw["code"] = text
        f = finish(text, kind) if finish else None
        if f is not None:
            sw["hex"] = f.hex
            rgb = [int(f.hex[i:i + 2], 16) for i in (1, 3, 5)]
            if kind == "laminate" and "top_rgb" in m:
                m["top_rgb"] = rgb
            if kind == "fabric" and isinstance(m.get("screen"), dict):
                m["screen"]["rgb"] = rgb
            if f.source == "estimate":
                sw["use"] = sw.get("use", "") + " (colour indicative)"
    if family == "desk" and key[1]:
        _metal_edge(spec, m, edge)
    for hw in spec.get("hardware", []):
        hw["image"] = None
    code = "D%d x H%d" % (L, H) if family == "side_table" else "%d x %d x %d" % (L, D, H)
    if family == "manager_table" and isinstance(m.get("unit"), dict):
        code += " + Unit %d x %d x %d" % (m["unit"]["L"], m["unit"]["D"], m["unit"]["H"])
    spec["item"] = dict(serial="%02d" % serial, product_name=name.split("(")[0].strip(), product_code=code, qty=int(line.qty))
    if read["area"]:
        spec["item"]["area"] = read["area"]
    _header(spec, order, serial, issue)
    spec["notes_from_answers"] = {k: v for k, v in answers.items() if k == "note"}
    _add_line_notes(spec, read, answers)
    if soft_close_channels(line.name, getattr(line, "description", "")):
        spec["soft_close_channels"] = True                      # Kushal 28-Nov-2026: only when the quotation says so
    return spec


_KNOWS = {}
LIMITS = dict(top_span_25=1800, beam_span_ms=2400, board_length=2400)     # the Standards defaults, when the table can't be read


def _limit(key):
    try:
        from . import standards
        return standards.value(key) or LIMITS[key]
    except Exception:
        return LIMITS[key]


def _large_frame(m, L, D, fr, engines_dir=None):
    """A metal-frame table above L2100 x D1200, by Encore's rule (ENCORE_RULES_PRODUCTS "table beyond the ZEE range"): two
    beams 150 in from the front and rear ("beam_section": 50 x 50, or the quotation's pipe on an engine with the any-size joint).
    The top is joined beyond one board (2400 long, 1200 laminate wide); every joint sits on a support: a cross beam under each
    joint across the length, a centre beam under the joint along the length. More cross beams so the top never spans more than
    the Standards limit, and a pair of middle legs under cross beams so no beam runs further than the Standards limit between
    legs (fewest legs, a joint's cross beam first)."""
    lo, hi = fr["pipe"] if fr.get("pipe") and m.get("u_joint_any_size") else (50, 50)
    m["beam_section"] = [hi, lo]
    m.pop("two_beams", None)
    FL = m.get("frame_L", L - 20)
    x0, x1 = L / 2 - FL / 2, L / 2 + FL / 2
    if D > 1200:
        if D > 2400:
            raise CannotDraw("A top deeper than 2400 needs two lengthwise joints; the approved engines place one only. This needs a "
                             "drawing improvement; you can ask for one below, or ask the AI to draw it.")
        if not (knows(engines_dir, "joint_y") and knows(engines_dir, "cross_beams_split")):
            raise CannotDraw("A top deeper than 1200 is joined lengthwise, and the approved engines in use can't put that joint over a beam "
                             "yet (it comes with the engine update for 40 x 40 frames, encore-engines engine-beam-joint-any-size). "
                             "Draw it again once that version is approved, or ask the AI to draw it.")
        m.update(beams=3, joint_y=[D / 2], cross_beams_split=True)     # the middle beam is centred: the joint sits on it; cross
                                                                       # beams are cut between the lengthwise beams
    jx = []
    if L > _limit("board_length"):
        nj = math.ceil(L / _limit("board_length"))
        jx = [L * k / nj for k in range(1, nj)]                        # the engine's own joint places (equal pieces)
    if jx or D > 1200:
        m["joints"] = True
    xs, top = [], _limit("top_span_25")
    for a_, b_ in zip([x0] + jx, jx + [x1]):                           # each piece of the top between joints
        n = max(1, math.ceil((b_ - a_) / top))
        xs += [a_ + (b_ - a_) * k / n for k in range(1, n)] + ([b_] if b_ != x1 else [])
    xs = sorted(round(x) for x in xs)
    if xs:
        m["cross_beams"] = xs
    legs, at, span = [], x0, _limit("beam_span_ms")
    while x1 - at > span:                                              # fewest middle legs: the furthest cross beam within reach
        reach = [x for x in xs if at < x <= at + span]
        if not reach:
            raise CannotDraw("The frame needs a middle leg more than %d from the last one, with no cross beam there." % span)
        at = max(reach); legs.append(at)
    if legs:
        m["support_legs"] = legs


def knows(engines_dir, option):
    """True when this approved engine version reads the product option (its name appears in the drawing engine)."""
    f = os.path.join(engines_dir or "", "tool", "encore_drawing.py")
    if (f, option) not in _KNOWS:
        try:
            _KNOWS[(f, option)] = '"%s"' % option in open(f, encoding="utf-8").read()
        except OSError:
            _KNOWS[(f, option)] = False
    return _KNOWS[(f, option)]


def whole_frame(engines_dir):
    """True when this approved engine version joins beams of any section with the U bracket ("u_joint_any_size", the 40 x 40
    frame of issue #122). Older versions only joint 50 tall beams: there the beams stay 50 x 25 and only the legs take the pipe."""
    return knows(engines_dir, "u_joint_any_size")


# The MS sections the engine's "ms_section" knows (engines #58): True = the light welded 45 deg frame (C and loop legs only).
MS_WELDED = {"50x50": False, "40x40": False, "50x25": False, "40x20": False, "25x25": True, "20x20": True}


def ms_section_for(fr, m, engines_dir):
    """E58: the "ms_section" to send for the quotation's pipe, or "" to keep setting the members one by one (an engine without
    the option, a pipe size it does not know, no pipe given). A welded section on a leg other than C or loop stops plainly."""
    if not (fr and fr.get("pipe")) or not knows(engines_dir, "ms_section"):
        return ""
    lo, hi = sorted(int(v) for v in fr["pipe"])
    key = "%dx%d" % (hi, lo)
    if key not in MS_WELDED:
        return ""
    if MS_WELDED[key] and m.get("leg", "loop") not in ("loop", "c"):
        raise CannotDraw("The quotation asks for a %d x %d MS frame. That light frame is welded at 45 degrees and is made only with C or "
                         "loop legs, not with this leg." % (hi, lo))
    return key


def _metal_table(spec, m, L, D, H, fields, fr, name, description, finish, engines_dir=None):
    """A desk / office table on a metal frame, on the approved workstation leg (C, loop or tilted): the leg's approved design, with
    the pipe size and powder-coating colour the quotation gives (values in this product's file only; the engine draws it and
    its checks still apply). No pin-up screen, raceway or grommet unless the quotation asks for them."""
    tt = _mm(fields.get("table top") or fields.get("top"), m.get("top_t", 25))
    m.update(top_t=tt, frame_L=L - 20, frame_D=D - 20, frame_H=H - tt)
    sec = ms_section_for(fr, m, engines_dir)
    if sec:                                                            # E58 (engines #58): one setting, every frame member in it
        m["ms_section"] = sec
        m["pipe"] = sorted(int(v) for v in fr["pipe"])                 # legs, as before (the engine sizes every other member)
        if L <= 1200 and D <= 600 and not MS_WELDED[sec]:
            m["two_beams"] = True                                      # as below: small tables take two beams
    elif fr.get("pipe"):                                               # Kushal 1-Dec-2026: the whole frame in the quotation's pipe
        lo, hi = fr["pipe"]
        m["pipe"] = [lo, hi]                                           # legs
        if whole_frame(engines_dir):                                   # beams too, with their U-bracket joints (engine option)
            m.update(rail=[lo, hi], zee_beam=[hi, lo], u_joint_any_size=True)
            if "beam_section" in m:
                m["beam_section"] = [hi, lo]
            if L <= 1200 and D <= 600:                                 # small tables: two beams (the engine's option) in place of the
                m["two_beams"] = True                                  # fixed 50 x 25 front support and 25 x 25 rear supports
    if L > 2100 or D > 1200:                                           # beyond the ZEE range (Kushal 1-Dec-2026: no size limit)
        _large_frame(m, L, D, fr, engines_dir)
    asked = ("%s %s" % (name, description)).lower()
    gone = [k for k in ("screen", "raceway", "grommet") if k in m and k not in asked]
    for k in gone:
        m.pop(k)
    words = {"screen": ("screen", "fabric"), "raceway": ("raceway",), "grommet": ("grommet",)}
    spec["swatches"] = [sw for sw in spec.get("swatches", []) if "frame" in sw.get("use", "").lower() or not any(w in sw.get("use", "").lower() for k in gone for w in words[k])]
    spec["hardware"] = [hw for hw in spec.get("hardware", []) if not any(w in hw.get("desc", "").lower() for k in gone for w in words[k])]
    for sw in spec["swatches"]:
        if "frame" in sw.get("use", "").lower():
            sw["use"] = "MS frame, adjustors" if "raceway" in gone else sw["use"]
            if fr.get("coat"):
                sw["code"] = fr["coat"].upper() + " POWDER COAT"
                f = finish(fr["coat"], "powder coat") if finish else None
                if f is not None:
                    sw["hex"] = f.hex
                    m["frame_rgb"] = [int(f.hex[i:i + 2], 16) for i in (1, 3, 5)]
                    if f.source == "estimate":
                        sw["use"] += " (colour indicative)"
    spec["frame_read"] = dict(text=fr.get("text", ""), leg=fr.get("leg", ""), pipe=list(fr["pipe"]) if fr.get("pipe") else None,
                              coat=fr.get("coat", ""), whole_frame=bool(sec) or (bool(fr.get("pipe")) and whole_frame(engines_dir)),
                              ms_section=sec)


def _metal_edge(spec, m, edge):
    """The top's edge band on a metal-frame table: as the quotation says, else matching the top laminate (Encore's C-leg and
    conference tables, ENCORE_DRAWING_RULES 05 and 25), never the workstation template's black."""
    sw = next((x for x in spec.get("swatches", []) if "edge" in x.get("use", "").lower()), None)
    lam = next((x for x in spec.get("swatches", []) if "laminate" in x.get("use", "").lower()), None)
    if edge:
        m["edgeband"] = edge
        if sw is not None:
            sw["code"] = edge if "EDGE" in edge else edge + " PVC EDGEBAND"
        return
    if lam is None or "NAME + CODE" in lam.get("code", ""):
        return                                                         # laminate still asked on Specify: the edge follows it then
    m["edgeband"] = "MATCHING"
    if "top_rgb" in m:
        m["edgeband_rgb"] = list(m["top_rgb"])
    if sw is not None:
        sw.update(code="MATCHING PVC EDGEBAND (%s)" % lam["code"], hex=lam.get("hex", sw.get("hex")))


def _kitchen(engines_dir, order, line, read, answers, serial, finish, issue):
    """A modular kitchen (straight wall) on the approved kitchen template: the module runs, handles and accessories from the
    quotation line (or the answers); everything else is the Encore kitchen standard the engine applies."""
    from .reading import kitchen_run
    path = os.path.join(engines_dir, "templates", TEMPLATES[("kitchen", "")])
    if not os.path.exists(path):
        raise CannotDraw("The approved engines in use have no kitchen yet (it came with approved version v17). Update the engines.")
    fields, name = read["fields"], line.name
    base = kitchen_modules(kitchen_run(fields, "base") or answers.get("base_run", ""), "base")
    wall = kitchen_modules(kitchen_run(fields, "wall") or answers.get("wall_run", ""), "wall")
    if not base and not wall:
        raise CannotDraw("No kitchen units given: answer the base and wall units questions.")
    if sum(1 for b in base if b.get("kind") == "sink") > 1:
        raise CannotDraw("More than one sink unit in the base run: check the base units.")
    spec = copy.deepcopy(json.load(open(path, encoding="utf-8"))); spec.pop("_comment", None)
    m = spec["model"]
    m["base"]["modules"], m["wall"]["modules"] = base, wall
    h = (fields.get("handles") or answers.get("handles") or "").strip().lower()
    every = h in ("yes", "both", "all", "all units")
    m["handles_base"] = "base" in h or every                           # "Base and wall" / "Base only" / "Wall only" / "None"
    m["handles_wall"] = "wall" in h or every
    m["accessories"] = kitchen_accessories(fields.get("accessories", ""))
    lam = (fields.get("laminate") or answers.get("laminate") or "").upper()
    for sw in spec.get("swatches", []):
        sw.pop("image", None)
        if lam and "laminate" in sw.get("use", "").lower():
            sw["code"] = lam
            f = finish(lam, "laminate") if finish else None
            if f is not None:
                sw["hex"] = f.hex
                m["top_rgb"] = [int(f.hex[i:i + 2], 16) for i in (1, 3, 5)]
    for hw in spec.get("hardware", []):
        hw["image"] = None
    Lb, Lw = sum(b["w"] for b in base), sum(w_["w"] for w_ in wall)
    lh, Hb, Db = m["base"].get("leg_h", 100), m["base"].get("H", 740), m["base"].get("D", 560)
    code = ("%d x %d x %d" % (Lb, Db, lh + Hb) if base else "") + (" + wall units %d x %d x %d" % (Lw, m["wall"].get("D", 350), m["wall"].get("H", 600)) if wall else "")
    spec["item"] = dict(serial="%02d" % serial, product_name=name.split("(")[0].strip(), product_code=code.strip(" +"), qty=int(line.qty))
    if read["area"]:
        spec["item"]["area"] = read["area"]
    spec["notes"] = list(spec.get("notes") or [])
    if not m["accessories"]:
        spec["notes"] = [n for n in spec["notes"] if not n.startswith("Accessories")]
    _header(spec, order, serial, issue)
    spec["notes_from_answers"] = {k: v for k, v in answers.items() if k == "note"}
    _add_line_notes(spec, read, answers)
    return spec


SOFT_CLOSE = re.compile(r"soft[\s-]*clos\w*[^.\n;]{0,30}?(channel|slide|runner)|(channel|slide|runner)s?[^.\n;]{0,30}?soft[\s-]*clos", re.I)
# issue #144: another hardware item between "soft close" and the channel word means the adjective belongs to that item
# ("Telescopic channel Normal, Hinges (Soft close)": the hinges are soft close, the channels normal)
OTHER_HW = re.compile(r"hinge|handle|\block|buffer|\bnormal\b", re.I)
SOFT_CLOSE_AT = re.compile("(?=(%s))" % SOFT_CLOSE.pattern, re.I)


def soft_close_channels(name, description=""):
    """True only when the quotation line asks for soft-close drawer channels (Kushal 28-Nov-2026, engines issue #26).
    Otherwise Encore's channels are telescopic, normal. "Soft close hinges" alone does not count."""
    text = "%s\n%s" % (name or "", description or "")
    return any(not OTHER_HW.search(m.group(1)) for m in SOFT_CLOSE_AT.finditer(text))   # every start, so a later clean one counts


def _add_line_notes(spec, read, answers):
    """issue #129: the Note line and every description line asked back and answered go into the drawing notes, so production
    sees what the client said (not only Specify)."""
    from .reading import line_notes
    extra = [n for n in line_notes(read, answers) if n not in (spec.get("notes") or [])]
    if extra:
        spec["notes"] = list(spec.get("notes") or []) + extra


def _drawer_cabinet(spec, m0, L, D, H, fields, read, answers, name, description):
    """issue #129: an all-drawer storage drawn by the approved engine's drawer cabinet (storage_combo, one bay of equal drawers).
    The drawer count is read from the description (or answered). Outside DRAWER_CABINET: an AI bridge drawing + engine request."""
    from .reading import storage_parts
    n = storage_parts(name, description, fields)["drawers"]
    a = (answers.get("drawers") or "").strip()
    if a.isdigit():
        n = int(a)
    if not n:
        raise CannotDraw("How many drawers? Answer it on Specify.")
    t = _mm(fields.get("material"), 18)
    gap, foot, skirt = 3, 10, 100
    front = (H - t - gap - foot - skirt - gap * (n - 1)) / n
    lim, bad = DRAWER_CABINET, []
    for k, v in (("drawers", n), ("L", L), ("D", D), ("H", H), ("front", front)):
        lo, hi = lim[k]
        if not lo <= v <= hi:
            bad.append("%s %s (the drawer cabinet takes %s to %s%s)" % (
                {"drawers": "drawers", "front": "drawer front height", "L": "length", "D": "depth", "H": "height"}[k],
                int(v), lo, hi, "" if k == "drawers" else " mm"))
    if bad:
        raise CannotDraw("This all-drawer storage is outside what the approved drawer cabinet draws: %s. Ask the AI to draw it "
                         "(AI drawing box on the drawing page); a drawing improvement is asked for." % "; ".join(bad),
                         request="Drawer cabinet: %s, %d drawers, L%d D%d H%d (%s)" % (name.split("(")[0].strip(), n, L, D, H, "; ".join(bad)))
    m = dict(type="storage_combo", L=L, D=D, H=H, t=t, back_t=18, foot_h=foot, skirting_h=skirt, gap=gap, drawer_board_t=12,
             slide_len=450, handle=m0.get("handle", [76, 34, 10]), lock_d=m0.get("lock_d", 19), top_rgb=m0.get("top_rgb", [120, 101, 79]),
             handle_rgb=m0.get("handle_rgb", [34, 34, 36]), box_rgb=m0.get("box_rgb", [238, 238, 234]), edgeband=m0.get("edgeband", "BLACK"),
             bays=[dict(type="drawers", w=L, drawers=n, lock=True)])
    spec["model"] = m
    for hw in spec.get("hardware", []):
        if hw.get("desc", "").lower().startswith("telescopic channel"):
            hw["desc"] = "Telescopic channel, normal (%d pair%s)" % (n, "" if n == 1 else "s")
    return m


def _open_storage(spec, m, L, D, H, fields, read, answers, changes, engines_dir=None):
    """engines #68 (Kushal 5-Dec-2026): the cabinet with no fronts, by the open storage rule of ENCORE_DRAWING_RULES.txt:
    compartments so every clear shelf span is at most 1000; shelves equally spaced, openings about 330 high (files), unless the
    description or the answer gives the shelf count. "Rafix" or "adjustable" in the description sets the shelf type when the
    approved engines have it (the shelf the unit's strength needs stays fixed, by the engine's rule)."""
    t = _mm(fields.get("material"), m.get("t", 18))
    n = max(1, math.ceil((L - 2 * t - 0.01) / OPEN_SPAN))
    inner = H - m.get("foot_h", 10) - m.get("skirting_h", 100) - 2 * t
    shelves = max(1, round((inner + t) / OPEN_PITCH) - 1)
    said = (read.get("storage") or {}).get("shelves")
    if answers.get("shelves", "").strip().isdigit():
        shelves = int(answers["shelves"])
    elif said is not None:
        shelves = said
    m.update(t=t, shutters=changes.get("shutters", n), shelves=changes.get("shelves", shelves), no_fronts=True)
    if m["shutters"] > 1:
        m["groups"] = [1] * m["shutters"]
    else:
        m.pop("groups", None)
    text = " ".join(str(v) for v in fields.values()) + " " + " ".join(x.get("text", "") for x in read.get("lines", []) or [])
    kind = "rafix" if re.search(r"rafix", text, re.I) else "adjustable" if re.search(r"adjustable\s+shel|shel\w*\s+adjustable", text, re.I) else ""
    if kind:
        try:
            ok = '"rafix"' in open(os.path.join(engines_dir or "", "tool", "encore_drawing.py"), encoding="utf-8").read()
        except OSError:
            ok = False
        if ok:
            m["shelf_type"] = kind
    return m


def _console(spec, m, L, D, H, fields, read, answers, name, description):
    """engines #63 (Kushal 2-Dec-2026): drawers in a row across the top, one per bay (fronts 200), shutters below, one per bay
    (shutters_per_bay 1), or a pair per bay when the quotation names twice as many shutters as drawers."""
    from .reading import storage_parts
    sp = storage_parts(name, description, fields)
    n = sp["drawers"]
    a = (answers.get("drawers") or "").strip()
    if a.isdigit():
        n = int(a)
    if not n:
        raise CannotDraw("How many drawers? Answer it on Specify.")
    ns = sp["shutter_n"] or n
    if ns not in (n, 2 * n):
        raise CannotDraw("%d drawers over %d shutters: the engine puts one drawer over one shutter, or over a pair. Ask the AI to "
                         "draw it (AI drawing box on the drawing page); a drawing improvement is asked for." % (n, ns),
                         request="Drawers over shutters: %s, %d drawers, %d shutters" % (name.split("(")[0].strip(), n, ns))
    m.update(t=_mm(fields.get("material"), m.get("t", 18)), bays=n)
    if ns == n:
        m["shutters_per_bay"] = 1
    else:
        m.pop("shutters_per_bay", None)
    said = sp["shelves"]
    if answers.get("shelves", "").strip().isdigit():
        m["shelves"] = int(answers["shelves"])
    elif said is not None:
        m["shelves"] = said
    sh = n * (1 if ns == n else 2)
    hinges = sh * (2 if H - m.get("drawer_h", 200) <= 900 else 3)
    for hw in spec.get("hardware", []):                                  # the counts of this unit, not the template's
        d = hw.get("desc", "").lower()
        if "channel" in d:
            hw["desc"] = "Telescopic channel %d, normal (%d pair%s)" % (m.get("slide_len", 400), n, "" if n == 1 else "s")
        elif "hinge" in d:
            hw["desc"] = "Soft-close hinge x%d, %d shutter%s" % (hinges, sh, "" if sh == 1 else "s")
        elif "lock" in d:
            hw["desc"] = "Drawer lock x%d|%s" % (n, hw["desc"].split("|", 1)[1]) if "|" in hw["desc"] else "Drawer lock x%d" % n
    return m


def _combo_fits(name, description, fields):
    """issue #144: what storage_combo can't express goes to an AI bridge drawing with an engine request (rule 2): drawers above or
    below shutters in one bay (the engine puts bays side by side), and open bays beside drawers (not read from a description yet)."""
    from .reading import storage_parts
    sp = storage_parts(name, description, fields)
    why = "drawers above or below the shutters (the engine's storage puts the bays side by side)" if sp["stacked"] \
        else "an open bay beside the drawers" if sp["open"] else "drawers with open bays" if not sp["shutters"] else ""
    if why:
        raise CannotDraw("This storage has %s. The approved engine can't draw that yet, so its drawing would differ from the quotation. "
                         "Ask the AI to draw it (AI drawing box on the drawing page); a drawing improvement is asked for with it." % why,
                         request="Storage with drawers and shutters: %s (%s)" % (name.split("(")[0].strip(), why))


def _combo(spec, m0, L, D, H, fields, read, answers, name, description):
    """issue #144: a storage with drawers and shutters drawn by the approved engine's storage_combo: one bay of equal drawers and
    one bay of shutters, side by side, equal widths, in the order the quotation names them. Drawer count and shutter count from
    the title / description (drawers answered when not given; shutters by the cabinet's rule, one per 500 of bay width). Shelves
    in the shutter bay from the description or the answer. Outside what it draws: an AI bridge drawing + engine request."""
    from .reading import storage_parts
    sp = storage_parts(name, description, fields)
    n = sp["drawers"]
    a = (answers.get("drawers") or "").strip()
    if a.isdigit():
        n = int(a)
    if not n:
        raise CannotDraw("How many drawers? Answer it on Specify.")
    t = _mm(fields.get("material"), 18)
    gap, foot, skirt = 3, 10, 100
    wd = L // 2 if sp["first"] == "drawers" else L - L // 2
    ws = L - wd
    ns = sp["shutter_n"] or max(1, math.ceil(ws / COMBO["shutter_per"]))
    front = (H - t - gap - foot - skirt - gap * (n - 1)) / n
    fw = ((ws - (gap / 2)) - gap * (ns - 1)) / ns                      # each shutter (the bay's fronts end at half a gap)
    lim, bad = dict(DRAWER_CABINET, L=COMBO["L"], shutter_w=COMBO["shutter_w"], drawer_w=DRAWER_CABINET["L"]), []
    names = {"drawers": "drawers", "front": "drawer front height", "L": "length", "D": "depth", "H": "height",
             "shutter_w": "shutter width", "drawer_w": "drawer bay width"}
    for k, v in (("drawers", n), ("L", L), ("D", D), ("H", H), ("front", front), ("drawer_w", wd), ("shutter_w", fw)):
        lo, hi = lim[k]
        if not lo <= v <= hi:
            bad.append("%s %s (the engine's storage takes %s to %s%s)" % (names[k], int(v), lo, hi, "" if k == "drawers" else " mm"))
    if bad:
        raise CannotDraw("This storage with drawers and shutters is outside what the approved engine draws: %s. Ask the AI "
                         "to draw it (AI drawing box on the drawing page); a drawing improvement is asked for." % "; ".join(bad),
                         request="Storage with drawers and shutters: %s, %d drawers, %d shutters, L%d D%d H%d (%s)" % (
                             name.split("(")[0].strip(), n, ns, L, D, H, "; ".join(bad)))
    shutters = dict(type="shutters", w=ws, n=ns)
    said = sp["shelves"]
    if answers.get("shelves", "").strip().isdigit():
        shutters["shelves"] = int(answers["shelves"])
    elif said is not None:
        shutters["shelves"] = said
    drawers = dict(type="drawers", w=wd, drawers=n, lock=True)
    m = dict(type="storage_combo", L=L, D=D, H=H, t=t, back_t=18, foot_h=foot, skirting_h=skirt, gap=gap, drawer_board_t=12,
             slide_len=450, handle=m0.get("handle", [76, 34, 10]), lock_d=m0.get("lock_d", 19), top_rgb=m0.get("top_rgb", [120, 101, 79]),
             handle_rgb=m0.get("handle_rgb", [34, 34, 36]), box_rgb=m0.get("box_rgb", [238, 238, 234]), edgeband=m0.get("edgeband", "BLACK"),
             bays=[drawers, shutters] if sp["first"] == "drawers" else [shutters, drawers])
    spec["model"] = m
    soft = soft_close_channels(name, description)
    for hw in spec.get("hardware", []):
        d = hw.get("desc", "").lower()
        if d.startswith("telescopic channel"):
            hw["desc"] = "Telescopic channel, %s (%d pair%s)" % ("soft close" if soft else "normal", n, "" if n == 1 else "s")
        elif "hinge" in d:
            hw["desc"] = "Soft-close hinges, %d shutter%s (counted by crank on the BOM)" % (ns, "" if ns == 1 else "s")
    return m


def _header(spec, order, serial, issue):
    """The parts of a specification that belong to this order and this issue, not to the product."""
    today = datetime.date.today().strftime("%d %b %Y").upper()
    spec["client"] = dict(company=order.client.name, delivery=list(order.delivery) or [""], drawing_id=order.source_ref)
    if issue:
        spec["drawing"].update(quotation=order.source_ref, date=issue["revisions"][0]["date"], rev=issue["revisions"][-1]["rev"], status="FOR APPROVAL", issued=True)
        spec["revisions"] = issue["revisions"]
        spec["numbering"] = dict(folder=issue["folder"], serial=issue["serial"], company_short=order.client.name)
        spec["item"]["serial"] = "%02d" % serial                       # ITEM = the product number, not the issue order (Kushal 30-Nov-2026);
                                                                        # the drawing number's serial runs per client folder, as before
    else:
        spec["drawing"].update(quotation=order.source_ref, date=today, rev="A", status="PREVIEW - NOT ISSUED", issued=False)
        spec["revisions"] = [dict(rev="A", date=today, desc="Preview from the drawing desk", by="")]
        spec["numbering"] = dict(folder="DESK", serial="%02d" % serial, company_short=order.client.name)


def remake(order, line, past, serial, issue=None):
    """A product made again exactly as a past issued drawing: the product part of that drawing's specification,
    under this order's client details, quantity, number and date."""
    spec = copy.deepcopy(past)
    for k in ("revisions", "numbering", "notes_from_answers", "client"):
        spec.pop(k, None)
    spec["item"] = dict(past["item"], serial="%02d" % serial, qty=int(line.qty))
    _header(spec, order, serial, issue)
    spec["notes_from_answers"] = {}
    return spec
