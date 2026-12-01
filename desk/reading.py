"""Reads one order line as Encore writes it ("Label : value" lines) and lists what must be asked before drawing.
Deterministic: no AI here. Claude is added later only for free text this cannot read."""
import re

SIZE = re.compile(r"L\s*(\d+)\s*[xX*,]?\s*D\s*(\d+)\s*[xX*,]?\s*H\s*(\d+)", re.I)
# product type from the line's name, first match wins (a conference table is checked before "Vertex" means a director table)
FAMILIES = (("kitchen", (r"kitchen",)),                                  # modular kitchen (engines v17, Encore kitchen standard)
            ("conference", (r"conference", r"meeting\s+table", r"board\s*room")),
            ("pedestal", (r"pedestal",)), ("workstation", (r"workstation", r"work\s+station")), ("storage", (r"storage", r"cabinet", r"almirah")),
            ("manager_table", (r"director", r"manager", r"executive\s+table", r"vertex")),
            ("centre_table", (r"cent(?:re|er)\s+table", r"coffee\s+table")), ("side_table", (r"side\s+table",)),
            ("desk", (r"\bdesk\b", r"office\s+table")))
# the product-type question: what the user sees -> the type (only types with an approved template, plus conference tables)
TYPE_OPTIONS = (("Workstation", "workstation"), ("Storage", "storage"), ("Pedestal", "pedestal"),
                ("Director / manager table (Vertex, with side unit)", "manager_table"), ("Desk (panel legs)", "desk"),
                ("Centre table", "centre_table"), ("Side table", "side_table"), ("Conference table", "conference"),
                ("Modular kitchen (straight wall)", "kitchen"))
UNIT_DEFAULT = "L900 D400 H750"
# the frame of a table (issue #122): read from the Frame / under structure / legs lines and the name, never guessed
FRAME_KEYS = ("frame", "under structure", "understructure", "legs", "leg", "base", "metal frame", "ms frame")
METAL = re.compile(r"\bm\.?s\b|metal|steel|powder[\s-]*coat|\bpipe\b|[cu][\s-]*leg|loop[\s-]*leg|tilted", re.I)
LEGS = (("tilted", r"tilted"), ("loop", r"loop[\s-]*leg"), ("c", r"\bc[\s-]*legs?\b"))
LEG_NAMES = {"c": "C leg", "loop": "loop leg", "tilted": "tilted leg"}


def size_of(text):
    m = SIZE.search(text or "")
    return tuple(int(v) for v in m.groups()) if m else None


def fmt(size):
    return "L%d D%d H%d" % size


def kitchen_run(fields, run):
    """The run of modules a kitchen line gives ("base units: 600 sink, 800, 800, 800"), as written; "" when not given."""
    return next((v for k, v in fields.items() if re.fullmatch(r"%s(\s+(units?|run|cabinets?))?" % run, k)), "")


def frame(name, fields):
    """-> dict(text, metal, leg, pipe, coat) for the table's frame, or {} when the line says nothing about a frame (panel legs
    as before). leg: "c" | "loop" | "tilted" | "" (a metal frame whose leg type is not one the engines know); pipe: (a, b) mm."""
    text = "; ".join(fields[k] for k in FRAME_KEYS if fields.get(k))
    coat = fields.get("powder coating") or fields.get("powder coat") or fields.get("frame colour") or fields.get("frame color") or ""
    both = "%s %s" % (name or "", text)
    if re.search(r"panel[\s-]*legs?", both, re.I) or not (METAL.search(both) or coat):
        return {}
    leg = next((k for k, rx in LEGS if re.search(rx, both, re.I)), "")
    p = re.search(r"(\d{2,3})\s*(?:mm)?\s*[xX*×]\s*(\d{2,3})\s*(?:mm)?", text)
    return dict(text=text or name, metal=True, leg=leg, pipe=tuple(sorted(int(v) for v in p.groups())) if p else None, coat=coat)


def frame_text(fr):
    """What the Specify page shows as read, e.g. "C leg, MS pipe 40 x 40, powder coated White 9010 Satin"."""
    if not fr:
        return ""
    out = [LEG_NAMES.get(fr["leg"], "metal frame, leg type not known")]
    if fr.get("pipe"):
        out.append("MS pipe %d x %d" % tuple(fr["pipe"]))
    if fr.get("coat"):
        out.append("powder coated %s" % fr["coat"])
    return ", ".join(out)


def read_line(name, description):
    """-> dict(family, size, fields {label: value}, area, notes [..], questions [dict(key, text, options)])"""
    fields, loose = {}, []
    for raw in (description or "").splitlines():
        s = raw.strip()
        if not s:
            continue
        if ":" in s:
            k, v = s.split(":", 1)
            fields[" ".join(k.split()).lower()] = v.strip().rstrip(".")
        else:
            loose.append(s)
    low = name.lower()
    family = next((f for f, keys in FAMILIES if any(re.search(k, low) for k in keys)), "other")
    title_size, body_size = size_of(name), size_of(fields.get("size", ""))
    size = body_size or title_size
    qs = []
    if title_size and body_size and title_size != body_size:
        diff = [("L", "D", "H")[i] for i in range(3) if title_size[i] != body_size[i]]
        qs.append(dict(key="size", text="The title says %s and the size line says %s (%s differs). Which is correct?" % (fmt(title_size), fmt(body_size), ", ".join(diff)),
                       options=[fmt(title_size), fmt(body_size)]))
    if not size and family != "kitchen":                                  # a kitchen's size comes from its module runs
        qs.append(dict(key="size", text="No size found on this line. What is the size (L, D, H in mm)?", options=[]))
    note = fields.get("note") or fields.get("custom")
    if note:
        qs.append(dict(key="note", text='The note says "%s". What does it mean for the drawing?' % note, options=[]))
    if family == "storage" and "shelves" not in fields:
        qs.append(dict(key="shelves", text="How many shelves inside?", options=["0", "1", "2"]))
    if family == "pedestal" and "shutter" in low and "hinge" not in fields:
        qs.append(dict(key="hinge", text="Which side is the shutter hinged?", options=["Left", "Right"]))
    if family == "manager_table" and not size_of(fields.get("side unit", "")):
        qs.append(dict(key="unit", text="What is the size of the side unit (L, D, H in mm)?", options=[UNIT_DEFAULT]))
    if family == "kitchen":                                              # only what the Encore kitchen standard doesn't decide
        if not kitchen_run(fields, "base"):
            qs.append(dict(key="base_run", text="Base units, left to right, in mm (300 / 450 / 600 / 800 / 900; write \"sink\" after the sink unit), "
                           "for example: 600 sink, 800, 800, 800", options=[]))
        if not kitchen_run(fields, "wall"):
            qs.append(dict(key="wall_run", text="Wall (overhead) units, left to right, in mm, for example: 600, 800, 800, 800. Or none.", options=["None"]))
        if not fields.get("handles"):                                     # Kushal: handles as per client, ask every order
            qs.append(dict(key="handles", text="Handles on which units?", options=["Base and wall", "Base only", "Wall only", "None"]))
    if family == "other":
        qs.append(dict(key="family", text="I could not tell the product type from the name. Which product is this?", options=[t for t, _ in TYPE_OPTIONS] + ["None of these"]))
    fr = frame(name, fields) if family == "desk" else {}
    return dict(family=family, size=size, fields=fields, area=loose[0] if loose else "", notes=[note] if note else [], questions=qs, frame=fr)
