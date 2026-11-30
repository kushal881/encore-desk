"""A made-up floor plan for the layout tests (no client file): 10 m x 6 m, a partition making a work hall and a cabin,
a door with its swing, a window, a column, room names. Units mm."""
import ezdxf


def make(path, wall_layer="A-WALL", names=True, units=4, door_gap=True):
    doc = ezdxf.new("R2010"); doc.header["$INSUNITS"] = units
    msp = doc.modelspace()
    for n in (wall_layer, "A-PARTITION", "A-DOOR", "A-GLAZ", "A-COLS", "A-ANNO"):
        doc.layers.add(n)
    outer = [(0, 0), (10000, 0), (10000, 6000), (0, 6000)]
    msp.add_lwpolyline(outer, close=True, dxfattribs={"layer": wall_layer})
    # partition at x = 7000 with a 900 door gap from y = 1000 to 1900
    if door_gap:
        msp.add_line((7000, 0), (7000, 1000), dxfattribs={"layer": "A-PARTITION"})
        msp.add_line((7000, 1900), (7000, 6000), dxfattribs={"layer": "A-PARTITION"})
        msp.add_arc((7000, 1000), 900, 0, 90, dxfattribs={"layer": "A-DOOR"})
    else:
        msp.add_line((7000, 0), (7000, 6000), dxfattribs={"layer": "A-PARTITION"})
    blk = doc.blocks.new("DOOR900")
    blk.add_line((0, 0), (900, 0)); blk.add_arc((0, 0), 900, 0, 90)
    msp.add_blockref("DOOR900", (3000, 0), dxfattribs={"layer": "A-DOOR", "rotation": 0})
    msp.add_line((4000, 6000), (6000, 6000), dxfattribs={"layer": "A-GLAZ"})
    msp.add_lwpolyline([(3000, 3000), (3450, 3000), (3450, 3450), (3000, 3450)], close=True, dxfattribs={"layer": "A-COLS"})
    if names:
        msp.add_text("WORK HALL", dxfattribs={"layer": "A-ANNO", "insert": (2000, 4500)})
        msp.add_text("MD CABIN", dxfattribs={"layer": "A-ANNO", "insert": (8000, 3000)})
    doc.saveas(path)
    return path


def make_sheet(path):
    """A made-up architect's sheet with the faults of the Lab file (#106), no client data: two floor plans side by side
    (GROUND FLOOR, FIRST FLOOR), a title block, room labels as name + W x L (one text, or a room tag with its size just below),
    pipe notes and room-number tags that are not rooms, door blocks and loose door arcs, prefab partitions, columns drawn as a
    hatch and an outline (and a hatched rectangle on the wall layer), and a busy layer nobody knows."""
    doc = ezdxf.new("R2010"); doc.header["$INSUNITS"] = 4
    m = doc.modelspace()
    for n in ("WALL", "prefab wall", "50MM PREFAB", "PFD", "(Col)", "TEXT", "A-ROOM-TAG-TEXT", "ROOM SIZE", "ROOM NO.", "EQP", "A-TITL-BLOK-TEXT", "XLINES"):
        doc.layers.add(n)
    blk = doc.blocks.new("PFD1000")
    blk.add_line((0, 0), (1000, 0)); blk.add_arc((0, 0), 1000, 0, 90)
    for ox, title in ((0, "GROUND FLOOR"), (20000, "FIRST FLOOR")):
        for off in (0, 230):                                          # walls drawn as their two faces, 230 thick
            m.add_lwpolyline([(ox + off, off), (ox + 12000 - off, off), (ox + 12000 - off, 8000 - off), (ox + off, 8000 - off)], close=True,
                             dxfattribs={"layer": "WALL"})
        m.add_lwpolyline([(ox + 6000, 230), (ox + 6050, 230), (ox + 6050, 7770), (ox + 6000, 7770)], close=True, dxfattribs={"layer": "prefab wall"})
        m.add_line((ox + 230, 4000), (ox + 6000, 4000), dxfattribs={"layer": "50MM PREFAB"})
        m.add_blockref("PFD1000", (ox + 6050, 1000), dxfattribs={"layer": "PFD", "rotation": 90})
        m.add_arc((ox + 2000, 4000), 900, 270, 360, dxfattribs={"layer": "0"})        # a loose door swing on layer 0
        sq = [(ox + 9000, 4000), (ox + 9400, 4000), (ox + 9400, 4400), (ox + 9000, 4400)]
        m.add_lwpolyline(sq, close=True, dxfattribs={"layer": "(Col)"})
        h = m.add_hatch(dxfattribs={"layer": "(Col)"}); h.paths.add_polyline_path(sq, is_closed=True)
        h = m.add_hatch(dxfattribs={"layer": "WALL"}); h.paths.add_polyline_path([(ox + 230, 7400), (ox + 600, 7400), (ox + 600, 7770), (ox + 230, 7770)], is_closed=True)
        m.add_mtext("MD CABIN\\P5770 X 3770", dxfattribs={"layer": "TEXT", "insert": (ox + 3000, 6000)})
        m.add_mtext("STORE", dxfattribs={"layer": "A-ROOM-TAG-TEXT", "insert": (ox + 3000, 2200)})
        m.add_mtext("5770 X 3770", dxfattribs={"layer": "ROOM SIZE", "insert": (ox + 3000, 1975)})
        m.add_mtext("OPEN OFFICE | 5700X7500", dxfattribs={"layer": "TEXT", "insert": (ox + 9000, 6000)})
        m.add_mtext('3/4" OD TC', dxfattribs={"layer": "TEXT", "insert": (ox + 4000, 5000)})
        m.add_text("F- 01", dxfattribs={"layer": "ROOM NO.", "insert": (ox + 4500, 3000)})
        m.add_text("CHAIR", dxfattribs={"layer": "EQP", "insert": (ox + 8000, 3000)})
        m.add_text(title, dxfattribs={"layer": "TEXT", "insert": (ox + 500, -900)})
        for i in range(35):
            m.add_line((ox + 7000 + i * 100, 1000), (ox + 7000 + i * 100, 1500), dxfattribs={"layer": "XLINES"})
    m.add_text("SCHEMATIC GROUND & FIRST FLOOR PLAN", dxfattribs={"layer": "A-TITL-BLOK-TEXT", "insert": (10000, -5000)})
    doc.saveas(path)
    return path
