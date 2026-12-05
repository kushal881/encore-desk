"""v5 N28: Product library. Without Odoo (empty value): the standard items still show, "Not in Odoo yet". With Odoo (a fake
read-only Odoo): saleable products, matched to Standards, photos read once and kept; a product gone from Odoo is hidden, not
deleted; a product with no photo. Old data: an earlier desk with no library table rows. Needs no engines."""
import os, sys, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from fastapi.testclient import TestClient
from desk.app import app
from desk import db, library

c = TestClient(app)


class FakeOdoo:
    configured = True
    rows = [dict(id=7, name="ZEE linear workstation", code="EWS ZEE", category="Furniture / Workstations", description="25 mm top, MS frame"),
            dict(id=8, name="Storage ESP 01", code="ESP 01", category="Furniture / Storage", description=""),
            dict(id=9, name="Evolve chair", code="EEC 589", category="Chairs", description="")]
    reads = 0

    def library(self):
        return [dict(r) for r in self.rows]

    def library_image(self, tid):
        FakeOdoo.reads += 1
        return b"\xff\xd8 jpg" if tid == 7 else None


def test_without_odoo_standard_items_show():
    c.post("/login/dev/1")
    h = c.get("/library").text
    assert "Product library" in h and "Linear workstation" in h and "Not in Odoo yet" in h and "Check Odoo again" not in h
    assert 'href="/library" class="item on"' in h
    assert "Workstations (" in h and "Storage (" in h
    h = c.get("/library?c=Seating").text
    assert "Linear workstation" not in h
    one = c.get("/library/sws_linear").text
    assert "1050 / 1200 / 1350 / 1500" in one and "1000 behind the user to a wall, 1500 back to back" in one and "Not in Odoo" in one
    assert c.get("/library/snothing").status_code == 404
    assert "No product found." in c.get("/library?q=zzzz").text


def test_with_odoo(monkeypatch):
    fake = FakeOdoo()
    monkeypatch.setattr(library, "ODOO", fake)
    c.post("/login/dev/1")
    h = c.get("/library").text                                                   # empty table: read from Odoo once
    assert "ZEE linear workstation" in h and "EWS ZEE" in h and "Check Odoo again" in h
    assert h.count(">Linear workstation<") == 0                                     # covered by the Odoo product
    with db.Session() as s:
        p = s.query(db.LibraryProduct).filter_by(odoo_id=7).one()
        assert p.std_key == "ws_linear"
        pid = p.id
        ch = s.query(db.LibraryProduct).filter_by(odoo_id=9).one().id
    assert c.get("/library/p%d/photo" % pid).content == b"\xff\xd8 jpg"
    c.get("/library/p%d/photo" % pid)
    assert FakeOdoo.reads == 1                                                     # kept after the first look
    assert c.get("/library/p%d/photo" % ch).status_code == 404                     # no photo in Odoo
    fake.rows = fake.rows[:1]
    assert c.post("/library/sync", follow_redirects=False).status_code == 303
    h = c.get("/library").text
    assert "ESP 01" not in h
    with db.Session() as s:
        assert s.query(db.LibraryProduct).count() == 3                             # hidden, never deleted
