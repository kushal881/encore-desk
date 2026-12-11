"""v6 N2 (desk #258): reads an enquiry's CAD plan (.dxf, or .dwg converted on the server) into BOQ lines.

Rules, not guesses: every furniture block placed on the plan is counted by room, with its size from the block and a small
picture of it. A block is named by the words in its block name or layer (workstation, chair, storage...). A block the rules
cannot name is still listed, under its own block name, with a check "Name this block". Part 2 (Kushal 11-Dec build): when
the AI key is set, the blocks the rules could not name are sent to the AI in one call (block name, layer, size, picture); its
name goes on the line with "Named by the AI from the block drawing: check it" (and "not sure" when it is not), and a block it
thinks is not furniture is kept with "The AI thinks this is not furniture: remove it if so". Nothing is dropped; without
the key, or when the AI fails, the line stays as before with "Name this block". Doors, windows, columns, title
blocks and the like are left out. Rooms come from the layout tool's plan reader (plan.read_dxf); when it can't find rooms
the whole plan is one area.

read(path, name, work_dir) -> [dict(kind, area, serial, text, size, unit, qty, where, picture_data, flags)] like boqread."""
import io, os, re
from . import assistant, plan
from .boqread import NotReadable

# A block is what the first row whose words its block name (or else its layer) contains says. "" = not furniture.
NAMES = [
    ("door, window, wndw, column, pillar, north, title, logo, grid, arrow, level, section, elev, dimension, symbol, "
     "light, lamp, fan, ac-, a/c, hvac, wc, toilet, urinal, basin, sink, tap, shower, sprinkler, smoke, socket, switch, "
     "tree, person, people, human, stair, lift, elevator", ""),
    ("workstation, work station, w/s, ws-, ws_, linear, l-shape, l shape, cluster, bench", "Workstation"),
    ("conference, conf, meeting, board", "Meeting table"),
    ("reception", "Reception desk"),
    ("pantry, counter, kitchen", "Pantry counter"),
    ("wardrobe", "Wardrobe"),
    ("sofa, lounge, couch, settee", "Sofa"),
    ("chair, seat, stool", "Chair"),
    ("pedestal, ped", "Pedestal"),
    ("locker", "Locker"),
    ("storage, cabinet, cupboard, credenza, almirah, filing, shelf, rack, bookcase, book case, sto-", "Storage"),
    ("planter, plant", "Planter"),
    ("bed", "Bed"),
    ("table, desk, tbl", "Table"),
]
SKIP_ROLES = ("wall", "partition", "glass", "door", "window", "column", "beam", "power", "panel", "trench", "room_name", "room_size")
MIN_MM, MAX_MM = 250, 12000                         # smaller is a symbol, bigger is a room or a sheet


def name_of(block, layer):
    """-> "Workstation" etc., "" for not furniture, None when the rules don't know it."""
    for text in (block, layer):
        t = (text or "").lower()
        for words, what in NAMES:
            if any(w.strip() and w.strip() in t for w in words.split(",")):
                return what
    return None


def _picture(ref):
    """A small PNG of one placed block, -> bytes or None."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from ezdxf.addons.drawing import Frontend, RenderContext
        from ezdxf.addons.drawing.matplotlib import MatplotlibBackend
        fig = plt.figure(figsize=(1.6, 1.6), dpi=90)
        ax = fig.add_axes([0.04, 0.04, 0.92, 0.92]); ax.set_axis_off()
        Frontend(RenderContext(ref.doc), MatplotlibBackend(ax)).draw_entities(ref.virtual_entities())
        ax.set_aspect("equal"); ax.autoscale()
        out = io.BytesIO(); fig.savefig(out, format="png", facecolor="white"); plt.close(fig)
        return out.getvalue()
    except Exception:                                            # noqa: BLE001 -- a picture is a help, never a stop
        return None


def read(path, name, work_dir):
    ext = os.path.splitext(name or path)[1].lower()
    if ext == ".dwg":
        try:
            path = plan.dwg_to_dxf(path, work_dir, name=re.sub(r"[^\w\- ]", "", os.path.splitext(os.path.basename(path))[0]) + ".dxf")
        except RuntimeError as x:
            raise NotReadable("%s: %s" % (name, x))
    elif ext != ".dxf":
        raise NotReadable("%s: only .dxf and .dwg plans are read." % name)
    try:
        doc = plan._open_dxf(path)
    except ValueError as x:
        raise NotReadable("%s: %s" % (name, x))
    from ezdxf import bbox
    from shapely.geometry import Point, Polygon
    k = plan.MM.get(int(doc.header.get("$INSUNITS", 0) or 0), 1.0)
    try:
        rooms = [(r.get("name") or "Room %d" % i, Polygon(r["poly"])) for i, r in enumerate(plan.read_dxf(path)[0].get("rooms") or [], 1)]
    except Exception:                                            # noqa: BLE001 -- no rooms: one area for the whole plan
        rooms = []
    groups, sizes = {}, {}
    for ref in doc.modelspace().query("INSERT"):
        blk = ref.dxf.name
        layer = ref.dxf.layer if ref.dxf.hasattr("layer") else "0"
        if blk.startswith("*") or plan.role_of(layer) in SKIP_ROLES:
            continue
        what = name_of(blk, layer)
        if what == "":
            continue
        if blk not in sizes:
            try:
                ext_ = bbox.extents(doc.blocks[blk])
                sizes[blk] = (ext_.size.x * k, ext_.size.y * k) if ext_.has_data else None
            except Exception:                                    # noqa: BLE001
                sizes[blk] = None
        if not sizes[blk]:
            continue
        sx, sy = abs(ref.dxf.xscale or 1), abs(ref.dxf.yscale or 1)
        w, d = sorted((round(sizes[blk][0] * sx), round(sizes[blk][1] * sy)), reverse=True)
        if w < MIN_MM or w > MAX_MM:
            continue
        try:
            c = bbox.extents([ref]).center
            at = Point(c.x * k, c.y * k)
        except Exception:                                        # noqa: BLE001
            at = Point(ref.dxf.insert.x * k, ref.dxf.insert.y * k)
        area = next((n for n, poly in rooms if poly.contains(at)), "Plan" if not rooms else "Outside the rooms read")
        key = (area, what or blk, blk, w, d)
        g = groups.setdefault(key, dict(qty=0, ref=ref, named=what is not None, layer=layer))
        g["qty"] += 1
    out = []
    for (area, text, blk, w, d), g in sorted(groups.items(), key=lambda x: (x[0][0], x[0][1], x[0][3])):
        flags = [] if g["named"] else ["Name this block"]
        pic = _picture(g["ref"])
        out.append(dict(kind="item", area=area, serial="", text=text if g["named"] else blk, size="%d x %d mm" % (w, d), unit="Nos",
                        qty=float(g["qty"]), where="%s, block %s, layer %s" % (name, blk, g["layer"]),
                        picture_data=(pic, "png") if pic else None, flags=flags, _block=blk, _layer=g["layer"]))
    _ai_names([l for l in out if "Name this block" in l["flags"]])
    for l in out:
        l.pop("_block"); l.pop("_layer")
    return out


AI_MAX = 30                                          # blocks per plan sent to the AI; the rest keep "Name this block"


def _ai_names(lines):
    """Part 2: one AI call names the blocks the rules could not (the same block in two rooms is asked once)."""
    if not lines or not assistant.configured():
        return
    uniq = list(dict.fromkeys(l["_block"] for l in lines))[:AI_MAX]
    first = {b: next(l for l in lines if l["_block"] == b) for b in uniq}
    try:
        got = assistant.block_names([dict(block=b, layer=first[b]["_layer"], size=first[b]["size"],
                                          png=(first[b]["picture_data"] or (None,))[0]) for b in uniq])
    except RuntimeError as x:
        for l in lines:
            l["flags"].append("The AI could not name it (%s)" % x)
        return
    names = dict(zip(uniq, got))
    for l in lines:
        n = names.get(l["_block"])
        if not n or not n["name"]:
            continue
        l["flags"].remove("Name this block")
        if not n["furniture"]:
            l["flags"].append("The AI thinks this is not furniture (%s): remove it if so" % (n["why"] or n["name"]))
        else:
            l["text"] = n["name"]
            l["flags"].append("Named by the AI from the block drawing (block %s): check it" % l["_block"] +
                              ("" if n["sure"] else ". The AI is not sure: %s" % (n["why"] or "look at the picture")))
