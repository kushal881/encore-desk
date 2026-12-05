"""The kitchen through the desk's own pages (approved engines v17+): an order with a kitchen line opens, asks only the
handles (the units are on the line), and draws a preview on the engine. Old orders are untouched. The sample order is
written for this test only and removed after."""
import os, sys, tempfile, json
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from fastapi.testclient import TestClient
from desk.app import app, load
from desk import db, engines
from desk.sources import sample

REF = "TEST-KITCHEN-1"
c = TestClient(app)


@pytest.fixture(autouse=True)
def kitchen_order():
    path = os.path.join(sample.HERE, REF + ".json")
    json.dump(dict(source="sample", ref=REF, job_order="", date="2026-11-30", salesperson="Anchal Dawar",
                   client=dict(name="Sudeva Test", contact="Mr Test"), delivery=["Gurugram"],
                   lines=[dict(no=1, qty=1, unit="PCS", name="Modular Kitchen",
                               description="Base units: 600 sink, 800, 800, 800\nWall units: 600, 800, 800, 800\nLaminate: FROSTY WHITE")]),
              open(path, "w", encoding="utf-8"))
    try:
        yield
    finally:
        os.remove(path)


def test_kitchen_flow():
    if not engines.ENGINES_DIR or not os.path.exists(os.path.join(engines.ENGINES_DIR, "templates", "item_kitchen_straight.json")):
        pytest.skip("needs approved engines v17 or later")
    c.post("/login/dev/1")
    c.get("/orders/" + REF)
    page = c.get("/orders/%s/specify" % REF).text
    assert "Handles on which units?" in page and "Base units, left to right" not in page   # only what the line doesn't say
    with db.Session() as s:
        assert [q.key for q in s.query(db.Question)] == ["handles"]
    with db.Session() as s:
        q = s.query(db.Question).filter_by(key="handles").one()
    c.post("/orders/%s/answer/%d" % (REF, q.id), data={"value": "Base only"})
    c.post("/orders/%s/draw" % REF)
    l = load(REF).lines[0]
    assert l.drawing is not None and l.drawing.status == "preview", (l.drawing.status, l.drawing.error) if l.drawing else None
    m = l.drawing.spec["model"]
    assert m["type"] == "kitchen" and m["handles_base"] and not m["handles_wall"]
    assert "3000 x %d x 840" % m["base"]["D"] in l.drawing.spec["item"]["product_code"] and m["base"]["D"] in (560, 580)
    # old orders: unchanged
    assert c.get("/orders/Q-2026-10-444").status_code == 200
