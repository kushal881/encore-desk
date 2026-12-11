"""v6 N2 (#258): an enquiry's CAD plan is read into BOQ lines: furniture blocks counted per room with size and picture,
doors / columns / title left out, an unknown block listed with "Name this block", .dwg without the converter said plainly,
a plan with no furniture, reading again replaces the lines (no doubles). Made-up plan only, no client file."""
import os, sys, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ezdxf
from fastapi.testclient import TestClient
import planfixture
from desk.app import app
from desk import db, cadread
from desk.boqread import NotReadable

c = TestClient(app)
D = tempfile.mkdtemp()


def furnished(path):
    planfixture.make(path)
    doc = ezdxf.readfile(path); m = doc.modelspace()
    doc.layers.add("A-FURN")
    ws = doc.blocks.new("WS_1500x600"); ws.add_lwpolyline([(0, 0), (1500, 0), (1500, 600), (0, 600)], close=True)
    ch = doc.blocks.new("CHAIR-EXEC"); ch.add_circle((300, 300), 300)
    x = doc.blocks.new("BLK-77A"); x.add_lwpolyline([(0, 0), (1800, 0), (1800, 900), (0, 900)], close=True)
    nt = doc.blocks.new("NORTH-ARROW"); nt.add_lwpolyline([(0, 0), (800, 0), (400, 900)], close=True)
    for i in range(4):
        m.add_blockref("WS_1500x600", (500 + i * 1600, 1000), dxfattribs={"layer": "A-FURN"})
        m.add_blockref("CHAIR-EXEC", (800 + i * 1600, 1700), dxfattribs={"layer": "A-FURN"})
    m.add_blockref("BLK-77A", (7800, 4000), dxfattribs={"layer": "A-FURN"})
    m.add_blockref("CHAIR-EXEC", (8200, 3000), dxfattribs={"layer": "A-FURN"})
    m.add_blockref("NORTH-ARROW", (9000, 5000), dxfattribs={"layer": "A-FURN"})
    doc.saveas(path)
    return path


def test_rules():
    rows = cadread.read(furnished(os.path.join(D, "plan.dxf")), "plan.dxf", D)
    got = {(r["area"], r["text"], r["size"]): r for r in rows}
    assert got[("WORK HALL", "Workstation", "1500 x 600 mm")]["qty"] == 4
    assert got[("WORK HALL", "Chair", "600 x 600 mm")]["qty"] == 4
    assert got[("MD CABIN", "Chair", "600 x 600 mm")]["qty"] == 1
    odd = got[("MD CABIN", "BLK-77A", "1800 x 900 mm")]
    assert odd["flags"] == ["Name this block"] and odd["picture_data"][1] == "png"
    assert not any("NORTH" in r["text"] or "DOOR" in r["text"] for r in rows)


def test_dwg_and_empty():
    bad = os.path.join(D, "x.dwg"); open(bad, "wb").write(b"not a drawing")
    try:
        cadread.read(bad, "x.dwg", D); assert False
    except NotReadable as x:
        assert "x.dwg" in str(x)
    assert cadread.read(planfixture.make(os.path.join(D, "empty.dxf")), "empty.dxf", D) == []


def test_enquiry_reads_plan_twice():
    c.post("/login/dev/1")
    data = open(furnished(os.path.join(D, "p2.dxf")), "rb").read()
    loc = c.post("/enquiries/new", data=dict(client="CAD Client", kind="office"), files=[("files", ("Floor plan.dxf", data, "application/octet-stream"))],
                 follow_redirects=False).headers["location"]
    n = loc.rsplit("/", 1)[1]
    for _ in range(2):
        r = c.post(loc + "/read", follow_redirects=True)
        assert "Floor plan.dxf" in r.text
    with db.Session() as s:
        e = s.query(db.Enquiry).filter_by(number=n).one()
        lines = s.query(db.ReqLine).filter_by(enquiry_id=e.id).all()
        assert e.status == "list" and len(lines) == 4
        assert {l.tag for l in lines if l.text == "Chair"} == {"bought"}
        assert all(l.picture and os.path.exists(l.picture) for l in lines)
    assert "Name this block" in c.get("/enquiries/%s/list" % n).text


def test_ai_names_unknown_blocks(monkeypatch):
    """Part 2: the AI names the blocks the rules could not; nothing dropped; unsure and not-furniture said on the line."""
    from desk import assistant
    p = furnished(os.path.join(D, "ai.dxf"))
    doc = ezdxf.readfile(p); m = doc.modelspace()
    fx = doc.blocks.new("ZZ-9"); fx.add_lwpolyline([(0, 0), (900, 0), (900, 900), (0, 900)], close=True)
    m.add_blockref("ZZ-9", (8800, 4500), dxfattribs={"layer": "A-FURN"}); doc.saveas(p)
    asked = []
    def names(blocks):
        asked.append([b["block"] for b in blocks]); assert all(b["png"] for b in blocks)
        return [dict(name="Manager table" if b["block"] == "BLK-77A" else "Floor box", furniture=b["block"] == "BLK-77A",
                     sure=False, why="looks like a desk with a return") for b in blocks]
    monkeypatch.setattr(assistant, "configured", lambda: True)
    monkeypatch.setattr(assistant, "block_names", names)
    rows = cadread.read(p, "ai.dxf", D)
    assert asked == [["BLK-77A", "ZZ-9"]]                                     # one call, each block once
    t = next(r for r in rows if r["text"] == "Manager table")
    assert t["size"] == "1800 x 900 mm" and "Name this block" not in t["flags"]
    assert any("Named by the AI" in f and "not sure" in f for f in t["flags"])
    z = next(r for r in rows if "ZZ-9" in r["where"])
    assert z["text"] == "ZZ-9" and any("not furniture" in f for f in z["flags"])   # kept, never dropped
    assert got_named(rows)


def got_named(rows):
    return {r["text"] for r in rows} >= {"Workstation", "Chair"}                   # rule-named lines untouched


def test_ai_failure_keeps_name_this_block(monkeypatch):
    from desk import assistant
    monkeypatch.setattr(assistant, "configured", lambda: True)
    def boom(blocks):
        raise RuntimeError("The assistant is busy")
    monkeypatch.setattr(assistant, "block_names", boom)
    rows = cadread.read(furnished(os.path.join(D, "f.dxf")), "f.dxf", D)
    odd = next(r for r in rows if r["text"] == "BLK-77A")
    assert odd["flags"] == ["Name this block", "The AI could not name it (The assistant is busy)"]
