"""The AI change assistant of the drawing viewer. It reads what the user typed (with the markers on the drawing) and
answers in one of three ways: values to change in the product file, an answer to a question, or "cannot".

Hard rules (CLAUDE.md): the assistant never draws or edits a PDF. It only proposes values for the product file's
"model"; the desk checks every value here, and the locked engine draws. The engine's own checks decide whether the
result can be accepted.

Claude is used when ANTHROPIC_API_KEY is set. Without it the desk's own fixed rules (changes.understand) stand in, so
the panel works for the common size / shelf / hinge / screen changes and says plainly that questions need the key."""
import base64, copy, json, os, re

from . import changes as chg

MODEL = os.environ.get("ASSISTANT_MODEL", "claude-opus-5-5")
OPTIONAL = {"interior", "raceway"}            # engine options that may be added to a product file (see the drawing rules)
LEGACY = {"model.L": "L", "model.D": "D", "model.H": "H"}   # the size is kept with the order's other values

SCHEMA = {
    "type": "object",
    "properties": {
        "kind": {"type": "string", "enum": ["change", "answer", "cannot"]},
        "said": {"type": "string", "description": "One short line in plain words: what changes, e.g. 'Screen width 900 -> 800'. Empty for an answer."},
        "changes": {"type": "array", "items": {
            "type": "object",
            "properties": {"path": {"type": "string", "description": "Dotted path inside the product file, always starting with model., e.g. model.screen.w"},
                           "value": {"type": "string", "description": "The new value as JSON, e.g. 800, true, \"left\" or {\"partitions\": 1}"}},
            "required": ["path", "value"], "additionalProperties": False}},
        "answer": {"type": "string", "description": "For kind answer or cannot: the reply to the user, plain and short."},
    },
    "required": ["kind", "said", "changes", "answer"],
    "additionalProperties": False,
}

INSTRUCTIONS = """You are the change assistant of the Encore Prime Furniture drawing desk. Staff and designers use you while
reviewing a product's drawing. You never draw and never edit a PDF: you only propose new values for the product file's
"model" section, and the locked drawing engine redraws from them and runs its checks (no clashes, true-view isometric,
approved engines). If the engine cannot build a value, it refuses and the user sees why.

How to answer:
- kind "change": the user wants something on this product changed and it can be expressed with the values in its
  "model" (shown to you), or with an optional engine key the rules below describe (interior, raceway). Give each value
  as a dotted path starting with model. and the new value as JSON. Change only what was asked. Keep "said" to one line,
  with old -> new values where you know them.
- kind "answer": the user asked a question. Answer from the rules and product knowledge below and from the product's
  values. Be short and plain; the reader is not an engineer. If the answer suggests a change, say what you would change
  and let them ask for it.
- kind "cannot": the request cannot be expressed with the product's values or the engine options in the rules (a new
  kind of part, a different product type, anything about the PDF itself). Say that it needs an engine change, which
  Kushal approves, and name what would be needed. Never invent a key the product file does not have.
Never ask again what ALREADY ANSWERED lists (the product's answered questions and confirmed changes): use those answers.
Markers: the user may refer to numbered markers ("at 1"). Each comes with the part it sits on and its note; use them
to know which part is meant. A change for one client never changes the engine or the rules: it is this product only.
Wording: products are "Product 1, 2...", never "Line 1". Sizes are in mm.

ENCORE DRAWING RULES, PRODUCT RULES AND PRODUCT KNOWLEDGE (read-only; for answers and to keep changes within the rules):
"""


def configured():
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


def _rules(engines_dir):
    """The engines' standing rules and product knowledge, read-only, in a fixed order (keeps the cached prefix stable)."""
    out = []
    for name in ("ENCORE_DRAWING_RULES.txt", "ENCORE_RULES_PRODUCTS.txt", "ENCORE_PRODUCT_KNOWLEDGE.txt"):
        p = os.path.join(engines_dir or "", name)
        if os.path.exists(p):
            out.append("=== %s ===\n%s" % (name, open(p, encoding="utf-8").read()))
    return "\n\n".join(out)


def _call(system, user, schema=None):
    """One request to Claude. -> the parsed JSON reply, or dict(kind=cannot) with the reason. schema: the reply's JSON schema
    (the change assistant's SCHEMA when not given; issue #95 passes the bridge schemas)."""
    import anthropic
    client = anthropic.Anthropic()
    try:
        r = client.beta.messages.create(
            model=MODEL, max_tokens=16000,
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",          # a declined request is retried on another model
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": schema or SCHEMA}},
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],   # the rules are the same every time: cached
            messages=[{"role": "user", "content": user}])
    except anthropic.RateLimitError:
        return dict(kind="cannot", said="", changes=[], answer="The assistant is busy. Try again in a minute.")
    except anthropic.AuthenticationError:
        return dict(kind="cannot", said="", changes=[], answer="The assistant's key is not valid. Ask Kushal to check it in Railway.")
    except (anthropic.APIStatusError, anthropic.APIConnectionError) as e:
        return dict(kind="cannot", said="", changes=[], answer="The assistant could not be reached (%s). Try again." % type(e).__name__)
    if r.stop_reason == "refusal":
        return dict(kind="cannot", said="", changes=[], answer="The assistant declined this request. Type it differently, or ask Kushal.")
    text = next((b.text for b in r.content if b.type == "text"), "")
    try:
        return json.loads(text)
    except ValueError:
        return dict(kind="cannot", said="", changes=[], answer="The assistant's reply could not be read. Try again.")


def _leaves(d, prefix="model"):
    out = {}
    for k, v in (d or {}).items():
        p = "%s.%s" % (prefix, k)
        if isinstance(v, dict):
            out.update(_leaves(v, p))
        else:
            out[p] = v
    return out


def check(values, model):
    """Keeps the assistant inside the product file. values = {path: value} from the assistant; model = the product's
    current "model". -> (clean values for the specification, list of problems in plain words).
    Allowed: an existing value of the model, of the same type; or one of the engine's optional keys (OPTIONAL)."""
    have, clean, bad = _leaves(model), {}, []
    for path, v in values.items():
        top = path.split(".")[1] if path.count(".") >= 1 else ""
        if not path.startswith("model."):
            bad.append("%s is not part of the product's model" % path)
        elif path in LEGACY:
            if isinstance(v, (int, float)) and not isinstance(v, bool) and 100 <= v <= 6000:
                clean[LEGACY[path]] = int(v)
            else:
                bad.append("%s must be a size in mm" % path[6:])
        elif path in have:
            old = have[path]
            same = (isinstance(old, bool) == isinstance(v, bool)) and (
                isinstance(v, type(old)) or (isinstance(old, (int, float)) and isinstance(v, (int, float))) or old is None)
            if same and not (isinstance(old, list) and len(v) != len(old)):
                clean[path] = v
            else:
                bad.append("%s must stay a %s" % (path[6:], type(old).__name__.replace("str", "word").replace("int", "number").replace("float", "number")))
        elif top in OPTIONAL and path.count(".") == 1:
            clean[path] = v
        else:
            bad.append("%s is not a value this product has" % path[6:])
    return clean, bad


def apply(spec, values):
    """Writes model.* values into a specification (the order's L / D / H are applied by spec.build)."""
    spec = copy.deepcopy(spec)
    for path, v in values.items():
        if not path.startswith("model."):
            continue
        keys, d = path.split(".")[1:], spec["model"]
        for k in keys[:-1]:
            d = d.setdefault(k, {})
        d[keys[-1]] = v
    return spec


def ask(text, product, model, markers, engines_dir, history=(), images=()):
    """-> dict(kind change | answer | cannot, said, values, answer, problems).
    product = plain description (Product N, name, size, issued state); markers = ["1 = note, on Part (view)"];
    history = earlier turns on this product, [(typed, reply)]."""
    hv, hs = chg.understand(text, product.get("family", ""))
    if hv and set(hv) == {"hinge"}:                     # issue #94: a hinge side is the desk's own rule, never left to the AI's guess
        return dict(kind="change", said=hs, values=hv, problems=[], answer="")
    fam = product.get("family", "")
    known_ = product.get("answered") or []
    side = next((k["answer"] for k in known_ if k.get("key") == "hinge"), "")
    if re.search(r"\bhing", text, re.I) and not hv:
        if fam in chg.HINGE_FAMILIES and not re.search(r"\b(left|right)\b", text, re.I):
            if not side:
                return dict(kind="cannot", said="", values={}, problems=[], answer="Which side should the shutter be hinged: left or right? For example: hinge left.")
            if not configured():                     # issue #142: answered already - say it, never ask it again
                return dict(kind="answer", said="", values={}, problems=[], answer=_known_side(known_))
        if fam not in chg.HINGE_FAMILIES and re.search(r"\b(left|right)\b", text, re.I):
            return dict(kind="cannot", said="", values={}, problems=[], answer="The approved engine hinges these shutters on the outer edges by rule; the side can't be chosen for this product.")
    if not configured():
        values, said = chg.understand(text, product.get("family", ""))
        if values:                                    # the desk's own change keys (L, hinge, shelves ...), applied by spec.build
            return dict(kind="change", said=said, values=values, problems=[], answer="")
        if re.search(r"\?\s*$|^(why|what|how|which|can|is|are|does|do)\b", text.strip(), re.I):
            return dict(kind="cannot", said="", values={}, problems=[], answer="Questions need the AI assistant, which is not switched on yet (no API key in Railway). Size, shelf, screen and raceway changes, and the hinge side of pedestals and side units, work without it.")
        return dict(kind="cannot", said="", values={}, problems=[], answer=said)
    user = "\n".join([
        "PRODUCT: %s" % json.dumps(product, sort_keys=True),
        "CURRENT MODEL VALUES (the product file's \"model\"):",
        json.dumps(model, sort_keys=True, indent=1),
        "MARKERS ON THE DRAWING: %s" % ("; ".join(markers) or "none"),
        "EARLIER ON THIS PRODUCT: %s" % ("; ".join("asked %r -> %s" % (t, r) for t, r in history[-6:]) or "nothing"),
        "ALREADY ANSWERED (use these answers; never ask them again): %s" % (known_text(known_) or "nothing"),
        "THE USER TYPED: %s" % text,
    ] + (["THE CLIENT'S REFERENCE PICTURES (sketches / photos) ARE ATTACHED ABOVE: read sizes or details from them only when "
          "they are clearly written; say what you read in 'said'."] if images else []))
    if images:                                                          # issue #72: the client's sketches, read when staff ticked it
        user = [{"type": "image", "source": {"type": "base64", "media_type": mt, "data": data}} for mt, data in images] + [{"type": "text", "text": user}]
    return not_reasked(_finish(_call(INSTRUCTIONS + _rules(engines_dir), user), model), known_)


# ---- issue #142: what is answered already is never asked again ---------------------------------------------------------------
# The product's answered questions (Specify, from reading the quotation line) and its confirmed changes are given to the
# assistant and to the bridge; a question the AI still asks on an answered point is answered from them, not shown.
TOPICS = (("hinge", r"\bhing\w*\b[^?]*\b(side|left|right)\b|\b(which|what)\s+side\b[^?]*\bhing"),
          ("shelves", r"\bhow many shelves\b|\bnumber of shelves\b|\bshelf count\b"),
          ("handles", r"\bhandles?\b[^?]*\bwhich units\b|\bwhich units\b[^?]*\bhandles?\b"),
          ("unit", r"\bsize of the side unit\b|\bside unit\b[^?]*\bsize\b"))
CONFIRMED = ("hinge", "shelves")                    # the desk's own change keys that answer a point (changes.understand)


def _norm(t):
    return " ".join(re.findall(r"[a-z0-9]+", (t or "").lower()))


def known(questions, confirmed=None):
    """-> [dict(key, text, answer, how)]: the product's answered questions, then its confirmed changes of the same points (a
    confirmed change is newer than the answer, so it wins). Empty or missing answers are not known."""
    out = {}
    for q in questions or []:
        g = (lambda k: q.get(k)) if isinstance(q, dict) else (lambda k: getattr(q, k, None))
        a = " ".join(str(g("answer") or "").split())
        if a:
            how = "answered in the chat" if str(g("key") or "").startswith("chat:") else "answered on Specify"     # #154
            out[g("key") or _norm(g("text"))] = dict(key=g("key") or "", text=str(g("text") or ""), answer=a, how=how)
    for k in CONFIRMED:
        v = (confirmed or {}).get(k)
        if v not in (None, "", [], {}):
            txt = out.get(k, {}).get("text") or {"hinge": "Which side is the shutter hinged?", "shelves": "How many shelves inside?"}[k]
            out[k] = dict(key=k, text=txt, answer=str(v).capitalize(), how="confirmed change")
    return list(out.values())


def known_text(known_):
    return "; ".join("%s -> %s (%s)" % (k["text"], k["answer"], k["how"]) for k in known_ or [])


def _known_side(known_):
    k = next(k for k in known_ if k.get("key") == "hinge")
    return "The shutter is hinged on the %s (%s). To change it, type: hinge %s." % (
        k["answer"].lower(), k["how"], "right" if k["answer"].lower().startswith("l") else "left")


def answered_by(text, known_):
    """The known answer to a question the AI asks, or None: the same point (TOPICS) or the same question."""
    for k in known_ or []:
        rx = dict(TOPICS).get(k.get("key"))
        if (rx and re.search(rx, text or "", re.I)) or (_norm(text) and _norm(text) == _norm(k.get("text"))):
            return k
    return None


def drop_answered(questions, known_):
    """-> (questions still open, questions answered already [dict(question, answer, known)])."""
    keep, done = [], []
    for q in questions or []:
        k = answered_by(q.get("text"), known_)
        if k is None:
            keep.append(q)
        else:
            done.append(dict(q, answer=k["answer"], known=k["how"]))
    return keep, done


def not_reasked(out, known_):
    """An assistant reply that only asks again an answered point gets the answer instead."""
    a = out.get("answer") or ""
    if out.get("kind") != "change" and a.rstrip().endswith("?"):
        k = answered_by(a, known_)
        if k is not None:
            out = dict(out, kind="answer", answer=_known_side(known_) if k.get("key") == "hinge" else "%s %s (%s)." % (k["text"], k["answer"], k["how"]))
    return out


def _finish(reply, model):
    kind = reply.get("kind") if reply.get("kind") in ("change", "answer", "cannot") else "cannot"
    out = dict(kind=kind, said=(reply.get("said") or "").strip()[:300], values={}, problems=[], answer=(reply.get("answer") or "").strip()[:2000])
    if kind != "change":
        return out
    raw = {}
    for c in reply.get("changes") or []:
        try:
            raw[str(c["path"]).strip()] = json.loads(c["value"])
        except (KeyError, TypeError, ValueError):
            out["problems"].append("a value could not be read")
    out["values"], bad = check(raw, model)
    out["problems"] += bad
    if not out["values"]:
        out["kind"] = "cannot"
        out["answer"] = out["answer"] or "I could not turn this into a change of this product's values (%s)." % "; ".join(out["problems"] or ["nothing to change"])
    return out


# ---- issue #95: AI bridge drawings ---------------------------------------------------------------------------------------
# Kushal 30-Nov-2026 (hard rule 2): the engine draws whenever it can; the AI draws a BRIDGE only for what the engine can't, or
# where the engine's drawing differs from what the user asked. The AI never draws a PDF and never changes engine code: it writes
# a "blocks" product file (boxes with names, sizes and materials) and the approved engine draws it on Encore's sheet with its
# own checks (clash, true-view isometric).

STR, NUM = {"type": "string"}, {"type": "number"}
PLAN_SCHEMA = {"type": "object", "properties": {
    "questions": {"type": "array", "items": {"type": "object", "properties": {"text": STR, "options": {"type": "array", "items": STR}, "assume": STR},
                                             "required": ["text", "options", "assume"], "additionalProperties": False}},
    "assumptions": {"type": "array", "items": STR},
    "summary": STR}, "required": ["questions", "assumptions", "summary"], "additionalProperties": False}
BLOCK = {"type": "object", "properties": {"name": STR, "box": {"type": "array", "items": NUM}, "mat": {"type": "string", "enum": ["board", "ms", "acc"]}},
         "required": ["name", "box", "mat"], "additionalProperties": False}
DRAW_SCHEMA = {"type": "object", "properties": {
    "said": STR, "remove": {"type": "array", "items": STR}, "set": {"type": "array", "items": BLOCK}, "add": {"type": "array", "items": BLOCK},
    "hardware": {"type": "array", "items": {"type": "object", "properties": {"item": STR, "qty": NUM}, "required": ["item", "qty"], "additionalProperties": False}},
    "sizes": {"type": "array", "items": NUM}}, "required": ["said", "remove", "set", "add", "hardware", "sizes"], "additionalProperties": False}
COMPARE_SCHEMA = {"type": "object", "properties": {"lines": {"type": "array", "items": {"type": "object", "properties": {
    "marker": NUM, "matches": {"type": "boolean"}, "asked": STR, "drew": STR}, "required": ["marker", "matches", "asked", "drew"], "additionalProperties": False}}},
    "required": ["lines"], "additionalProperties": False}

BRIDGE_INSTRUCTIONS = """You are the bridge assistant of the Encore Prime Furniture drawing desk. The approved drawing engine could not
draw what the user asked, or drew something else. You make the bridge drawing: a list of BLOCKS (boxes) that the approved engine
draws on Encore's sheet with its own checks. Coordinates in mm: x = width left to right, y = depth (0 = front), z = up from the floor.
A block is {"name", "box": [x0, y0, z0, x1, y1, z1], "mat": "board" | "ms" | "acc"}. Boards are 18 mm unless the rules say otherwise.
Name panels the way the engine does (side_L, side_R, top, bottom, back, shelf1, partition1, shutter1, drawer_front1, skirting ...),
so the bill of material reads them. Blocks must not overlap (touching is fine). Follow the drawing rules and product knowledge below.
Never guess a size the user did not give and the rules do not fix: ask for it.
Wording: products are "Product 1, 2...", never "Line 1". Sizes are in mm.

ENCORE DRAWING RULES, PRODUCT RULES AND PRODUCT KNOWLEDGE (read-only):
"""

PLAN_TASK = """TASK: decide whether you can draw this now. List the open points as SHORT questions, one point each, with options
where possible (e.g. "Niche width?" options ["400", "450"]). List what you would assume for everything else ("I'll keep the plinth
at 100"). For EVERY question also give "assume": what you will draw if the user doesn't answer it, as a short statement
with sizes ("LED profile under the drawer, 20 from the front"; "Toughened clear glass 8 mm, 300 deep, on 4 studs").
Never ask what ALREADY ANSWERED lists: use those answers. No questions when everything needed is known. summary: one line of
what you will draw."""

DRAW_TASK = """TASK: draw it. Start from the BASE BLOCKS (the engine's own parts; empty for a whole new product) and change only what is
needed for the request: "remove" = names of base blocks to take out, "set" = base blocks with a new box, "add" = new blocks.
"hardware" = EVERY item of the product that is not a board part, for the drawing as it will be (item, qty): hinges WITH their
crank (0 full overlay, 8 half overlay, 16 inset), drawer channels, handles, LED profiles and drivers, glass shelves, locks,
brackets. Count from the drawing, not from the engine's old list (e.g. 2 shutters up to 900 high = 4 hinges). Give every new
non-board part a name that says what it is ("led_profile", "glass_shelf"). "sizes" = every size in mm the user gave (each is
checked on the drawing for a part and gets a dimension line: draw each as a part's own size or as the distance between two
parts' edges).
OVERALL SIZE: keep the product's overall size L x D x H (OVERALL SIZE below) unless the request asks for a new one. It is
counted the way the engine counts it: width from the outside of one side to the other; depth from the face of the fronts to
the outside of the back; height from the floor (feet included) to the top. The fronts (shutters, drawer fronts, glass doors,
flaps) and the back sit INSIDE the depth: y from 0 (the face of the fronts) to D (the outside of the back), as in the base
blocks. Never put a front in front of y = 0 or a part behind y = D. Only handles, knobs and locks stand out in front of the
fronts (y below 0); they are not counted in the overall size.
said: one short line of what you drew."""

COMPARE_TASK = """TASK: the engine has redrawn the product. For each numbered request line, compare what was asked with the parts
the engine built (sizes given below). matches = true only when the engine's parts show what was asked. asked / drew: short and
plain, e.g. asked "niche 450 wide", drew "no niche, the shelf is full width"."""


def _bridge_user(product, request, markers, answers=(), assumptions=(), base=None, extra=""):
    lines = ["PRODUCT: %s" % json.dumps({k: v for k, v in product.items() if k != "answered"}, sort_keys=True), "REQUEST: %s" % request,
             "MARKERS ON THE DRAWING: %s" % ("; ".join(markers) or "none")]
    if product.get("answered"):                                       # issue #142: never asked again
        lines.append("ALREADY ANSWERED (use these answers; never ask them again): %s" % known_text(product["answered"]))
    if answers:
        lines.append("ANSWERS: %s" % "; ".join("%s -> %s" % qa for qa in answers))
    if assumptions:
        lines.append("ASSUMPTIONS ACCEPTED: %s" % "; ".join(assumptions))
    if base is not None:
        lines.append("BASE BLOCKS: %s" % json.dumps([dict(name=b["name"], box=b["box"], mat=b["mat"]) for b in base]))
    if extra:
        lines.append(extra)
    return "\n".join(lines)


def bridge_plan(product, request, markers, engines_dir):
    """-> dict(questions [dict(text, options)], assumptions [..], summary). Needs the AI key."""
    r = _call(BRIDGE_INSTRUCTIONS + _rules(engines_dir), _bridge_user(product, request, markers) + "\n" + PLAN_TASK, PLAN_SCHEMA)
    if r.get("kind") == "cannot" and "questions" not in r:
        raise RuntimeError(r.get("answer") or "The assistant could not be reached")
    qs = [dict(text=str(q.get("text", ""))[:300], options=[str(o)[:80] for o in (q.get("options") or [])][:6], assume=str(q.get("assume") or "")[:300])
          for q in r.get("questions") or [] if q.get("text")]
    qs, done = drop_answered(qs, product.get("answered"))             # issue #142: an answered point is not asked again
    return dict(questions=qs[:8], answered=done, assumptions=[str(a)[:300] for a in r.get("assumptions") or []][:10], summary=str(r.get("summary") or "")[:300])


def bridge_draw(product, request, markers, answers, assumptions, base, engines_dir, size="", correction=""):
    """-> dict(said, remove, set, add, hardware, sizes) for the blocks product file. Needs the AI key.
    size = the overall size on the sheet ("400 x 450 x 650"); correction = what the desk found wrong with the last answer
    (the AI is asked once to draw it again)."""
    extra = "\n".join(x for x in ("OVERALL SIZE (L x D x H, as on the sheet): %s" % size if size else "", correction) if x)
    r = _call(BRIDGE_INSTRUCTIONS + _rules(engines_dir), _bridge_user(product, request, markers, answers, assumptions, base, extra) + "\n" + DRAW_TASK, DRAW_SCHEMA)
    if r.get("kind") == "cannot" and "add" not in r:
        raise RuntimeError(r.get("answer") or "The assistant could not be reached")
    return dict(said=str(r.get("said") or "")[:300], remove=[str(x) for x in r.get("remove") or []], set=list(r.get("set") or []),
                add=list(r.get("add") or []), hardware=list(r.get("hardware") or []), sizes=[float(x) for x in r.get("sizes") or [] if isinstance(x, (int, float))])


def compare(product, items, parts, engines_dir):
    """items = [(marker, request line)]; parts = the engine's parts after the redraw. -> [dict(marker, matches, asked, drew)].
    Without the AI key: [] (nothing is compared)."""
    if not configured() or not items:
        return []
    sizes = "; ".join("%s %gx%gx%g" % (p["name"], p["box"][3] - p["box"][0], p["box"][4] - p["box"][1], p["box"][5] - p["box"][2]) for p in parts)
    req = "; ".join("[%d] %s" % (mk, it) for mk, it in items)
    r = _call(BRIDGE_INSTRUCTIONS + _rules(engines_dir), _bridge_user(product, req, [], extra="ENGINE PARTS (name LxDxH): " + sizes) + "\n" + COMPARE_TASK, COMPARE_SCHEMA)
    return [dict(marker=int(x.get("marker") or 0), matches=bool(x.get("matches")), asked=str(x.get("asked") or "")[:200], drew=str(x.get("drew") or "")[:200])
            for x in r.get("lines") or []]


# ---- issue #95, "sketch to drawing": read a client's hand sketch -------------------------------------------------------------
SKETCH_SCHEMA = {"type": "object", "properties": {
    "lines": {"type": "array", "items": {"type": "object", "properties": {"text": STR, "value": NUM, "unclear": {"type": "boolean"}},
                                         "required": ["text", "value", "unclear"], "additionalProperties": False}},
    "questions": {"type": "array", "items": {"type": "object", "properties": {"text": STR, "options": {"type": "array", "items": STR}},
                                             "required": ["text", "options"], "additionalProperties": False}},
    "assumptions": {"type": "array", "items": STR}, "engine": {"type": "boolean"}, "summary": STR},
    "required": ["lines", "questions", "assumptions", "engine", "summary"], "additionalProperties": False}

SKETCH_TASK = """TASK: read the client's sketch attached above, for this product. List what you see in plain words, one line each,
e.g. "Run A: 600 + 800 + 800 + 800 = 3000", "Sink in module 2" (value = the size in mm on that line, 0 when it has none). Mark
unclear = true for anything you could not read, and NEVER guess it: ask. Ask about what is missing or unclear, and where the sizes
do not add up, ask which one is right - one point per question, with options. Anything the sketch does not say comes from
Encore's standards and product knowledge: list it as an assumption ("Base units 560 deep"). engine = true only when the engine's
product file for this product (CURRENT MODEL below, when given) can show everything on the sketch by changing its values."""


def sketch_read(image, product, model, engines_dir):
    """image = (media type, base64). -> dict(lines, questions, assumptions, engine, summary). Needs the AI key."""
    text = _bridge_user(product, "Read the client's sketch.", [], extra="CURRENT MODEL: %s" % (json.dumps(model, sort_keys=True) if model else "none (the engine cannot draw this product)"))
    user = [{"type": "image", "source": {"type": "base64", "media_type": image[0], "data": image[1]}}, {"type": "text", "text": text + "\n" + SKETCH_TASK}]
    r = _call(BRIDGE_INSTRUCTIONS + _rules(engines_dir), user, SKETCH_SCHEMA)
    if r.get("kind") == "cannot" and "lines" not in r:
        raise RuntimeError(r.get("answer") or "The assistant could not be reached")
    lines = [dict(text=str(x.get("text", ""))[:300], value=float(x.get("value") or 0), unclear=bool(x.get("unclear"))) for x in r.get("lines") or [] if x.get("text")]
    qs = [dict(text=str(q.get("text", ""))[:300], options=[str(o)[:80] for o in (q.get("options") or [])][:6]) for q in r.get("questions") or [] if q.get("text")]
    return dict(lines=lines[:60], questions=qs[:8], assumptions=[str(a)[:300] for a in r.get("assumptions") or []][:10],
                engine=bool(r.get("engine")) and bool(model), summary=str(r.get("summary") or "")[:300])


# ---- v6 N4 (#260): a page or photo of an enquiry read into Requirement List lines -------------------------------------
PAGE_SCHEMA = {"type": "object", "properties": {
    "lines": {"type": "array", "items": {"type": "object", "properties": {
        "kind": {"type": "string", "enum": ["item", "term"]},
        "area": {"type": "string"}, "serial": {"type": "string"}, "text": {"type": "string"},
        "size": {"type": "string"}, "unit": {"type": "string"},
        "qty": {"type": ["number", "null"]},
        "box": {"type": "array", "items": {"type": "number"}},
        "unclear": {"type": "array", "items": {"type": "string"}}},
        "required": ["kind", "area", "serial", "text", "size", "unit", "qty", "box", "unclear"], "additionalProperties": False}},
    "summary": {"type": "string"}},
    "required": ["lines", "summary"], "additionalProperties": False}

PAGE_INSTRUCTIONS = """You read one page of a furniture client's enquiry for Encore Prime Furniture (an office and home furniture
maker in India): a scanned BOQ page, a hand sketch, a marked-up drawing, a requirement photo or a site sheet.
List every piece of furniture or fitting asked for, one line each: kind item; area = the room or section it belongs to; serial
as written; text = what it is in the client's words; size as written (mm unless the page says otherwise, e.g. "1500 x 750 x 750");
unit; qty as a number. Conditions written on the page (warranty, fabric, glass, payment, delivery) are kind term lines.
box = where the line is on the page as [left, top, right, bottom] fractions of the page width and height (0 to 1).
NEVER guess: a size, quantity or word you cannot read is left empty (qty null) and described in unclear, in plain words, as a
question for the salesperson, e.g. "Is the length 1500 or 1800?". Leave out title blocks, logos, stamps and signatures.
summary: one plain sentence on what the page is. Reply only in the JSON format given."""


def page_read(image, where):
    """image = (media type, base64); where = "Page 2 of EMC GF.pdf". -> dict(lines, summary). Needs the AI key; raises RuntimeError."""
    user = [{"type": "image", "source": {"type": "base64", "media_type": image[0], "data": image[1]}},
            {"type": "text", "text": "This is %s. Read it into lines." % where}]
    r = _call(PAGE_INSTRUCTIONS, user, PAGE_SCHEMA)
    if r.get("kind") == "cannot" and "lines" not in r:
        raise RuntimeError(r.get("answer") or "The assistant could not be reached")
    out = []
    for x in r.get("lines") or []:
        if not str(x.get("text", "")).strip():
            continue
        q = x.get("qty")
        box = [float(v) for v in (x.get("box") or [])][:4]
        out.append(dict(kind="term" if x.get("kind") == "term" else "item", area=str(x.get("area") or "")[:200],
                        serial=str(x.get("serial") or "")[:40], text=str(x["text"])[:1000], size=str(x.get("size") or "")[:120],
                        unit=str(x.get("unit") or "")[:40], qty=float(q) if isinstance(q, (int, float)) and q > 0 else None,
                        box=box if len(box) == 4 and all(0 <= v <= 1 for v in box) and box[2] > box[0] and box[3] > box[1] else None,
                        unclear=[str(u)[:200] for u in (x.get("unclear") or []) if str(u).strip()][:4]))
    return dict(lines=out[:120], summary=str(r.get("summary") or "")[:300])

# ---- v6 N2 part 2 (#258): the AI names CAD blocks the rules could not name ------------------------------------------------
BLOCKS_SCHEMA = {"type": "object", "properties": {"blocks": {"type": "array", "items": {"type": "object", "properties": {
    "n": {"type": "integer"}, "name": {"type": "string"}, "furniture": {"type": "boolean"}, "sure": {"type": "boolean"},
    "why": {"type": "string"}}, "required": ["n", "name", "furniture", "sure", "why"], "additionalProperties": False}}},
    "required": ["blocks"], "additionalProperties": False}

BLOCKS_INSTRUCTIONS = """You name furniture blocks on a client's office or home floor plan for Encore Prime Furniture. For each
numbered block you get its block name, layer, size in mm and a small drawing of it. name = the furniture it is, in two to four
plain words an Indian office furniture salesperson uses (Workstation, Manager table, Meeting table, Storage, Sofa, Chair, Pedestal,
Locker, Reception desk, Pantry counter, Wardrobe, Bed...); furniture = false for anything that is not furniture (a symbol, fixture,
equipment, plant, person, text block); sure = false when the drawing and name do not make it clear; why = a few plain words on what
you saw. Never invent: when unsure, give your best name with sure = false. Reply only in the JSON format given."""


def block_names(blocks):
    """blocks = [dict(block, layer, size, png)] (png = bytes or None). -> [dict(name, furniture, sure, why)] in the same order.
    Needs the AI key; raises RuntimeError."""
    content = []
    for i, b in enumerate(blocks, 1):
        content.append({"type": "text", "text": "Block %d: name %s, layer %s, size %s" % (i, b["block"], b["layer"], b["size"])})
        if b.get("png"):
            content.append({"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": base64.b64encode(b["png"]).decode()}})
    r = _call(BLOCKS_INSTRUCTIONS, content, BLOCKS_SCHEMA)
    if r.get("kind") == "cannot" and "blocks" not in r:
        raise RuntimeError(r.get("answer") or "The assistant could not be reached")
    got = {int(x.get("n", 0)): x for x in r.get("blocks") or []}
    out = []
    for i in range(1, len(blocks) + 1):
        x = got.get(i) or {}
        out.append(dict(name=" ".join(str(x.get("name") or "").split())[:60], furniture=bool(x.get("furniture", True)),
                        sure=bool(x.get("sure")), why=str(x.get("why") or "")[:160]))
    return out
