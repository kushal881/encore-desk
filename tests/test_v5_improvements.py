"""v5 N24: improvement requests written by themselves, grouped, with the parts list and a picture. Covers the same
improvement asked twice (one request, two cases), a different one (a new request), a decided request (a new one is opened, the
decided one is never changed), old requests (no cases, parts or picture: the page still opens), an empty request text."""
import os, sys, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from fastapi.testclient import TestClient
from desk.app import app
from desk import db, improvements

c = TestClient(app)


def test_keys():
    assert improvements.family("Storage with 2 shutters (Laurel)") == "storage" and improvements.family("") == "product"
    a = improvements.group_key("change", "Storage 1200", "glass shelf in place of the shutter")
    b = improvements.group_key("change", "Storage 900", "shutter replaced by a glass shelf")
    assert a == b and improvements.group_key("change", "Storage", "two drawers") != a
    assert improvements.feature("") == ""


def test_grouped_with_parts_and_picture():
    c.post("/login/dev/1"); c.get("/")
    png = os.path.join(os.environ["FILES_DIR"], "p.png")
    open(png, "wb").write(b"\\x89PNG\\r\\n\\x1a\\n")
    parts = [dict(name="glass_shelf", size="364 x 360 x 8", made="Bought", band="", joins="", hardware="glass grip x4")]
    with db.Session() as s:
        r1 = improvements.file(s, "Q-1", "Storage 1200", "change", "glass shelf in place of the shutter", "Anchal", "AI drawing for Product 1", parts, png)
        s.flush()
        r2 = improvements.file(s, "Q-2", "Storage 900", "change", "shutter replaced by a glass shelf", "Suraj", "AI drawing for Product 4", parts, png)
        r3 = improvements.file(s, "Q-2", "Storage 900", "change", "two drawers at the bottom", "Suraj", "AI drawing for Product 5")
        r4 = improvements.file(s, "Q-3", "Table", "new", "", "Suraj", "AI drawing for Product 1")   # empty request text: its own request
        s.add(db.EngineRequest(order_ref="Q-0", product="Old", text="An old request from before N24", asked_by="Kushal"))   # old data
        s.commit()
        assert r1.id == r2.id and len(r1.cases) == 2 and r3.id != r1.id and r4.id not in (r1.id, r3.id)
        rid = r1.id
    v = c.get("/approvals?tab=engine&show=%d" % rid).text
    assert "Needed 2 times" in v and "Parts the AI built (1)" in v and "glass grip x4" in v and "/approvals/engine/%d/picture" % rid in v
    assert c.get("/approvals/engine/%d/picture" % rid).status_code == 200
    with db.Session() as s:
        old = s.query(db.EngineRequest).filter_by(product="Old").one().id
    assert c.get("/approvals?tab=engine&show=%d" % old).status_code == 200
    assert c.get("/approvals/engine/%d/picture" % old).status_code == 404
    c.post("/approvals/engine/%d/reject" % rid, data={"note": "not now"})     # decided: a new ask opens a new request
    with db.Session() as s:
        r5 = improvements.file(s, "Q-9", "Storage", "change", "glass shelf in place of the shutter", "Anchal", "AI drawing for Product 2")
        s.commit()
        assert r5.id != rid and s.get(db.EngineRequest, rid).status != "asked"
