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
