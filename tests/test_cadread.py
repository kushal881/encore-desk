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
