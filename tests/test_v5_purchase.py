"""v5 N14 (desk #189): Purchase lists the bought-out items of every active quotation.
Covers: the list (quotation, job order, client, lines and quantity), search, 25 a page; per quotation Product, Description,
Qty; services and installation left out; empty values (no description, no quantity, no job order); old data (a line set aside
by an earlier desk version, with no product number, and one removed by a person, with its former number); a quotation with an
AI change waiting and an approved quotation still listed; an archived quotation not listed; the count in the side panel;
production staff kept out; read only."""
import os, sys, re, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from fastapi.testclient import TestClient
from desk.app import app
from desk import db, purchase

REF = "Q-2026-10-444"
A = "/orders/" + REF
c = TestClient(app)


def as_(uid):
    c.post("/logout"); c.post("/login/dev/%d" % uid)


def test_empty():
    as_(1)
    assert "No bought-out items on any active quotation." in c.get("/purchase").text
    assert purchase.count() == 0 and c.get("/purchase/NOPE").status_code == 404


def test_purchase():
    as_(1); c.get(A)
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref=REF).one()
        o.job_order = "JO-26-27-512"
        oid = o.id
        s.query(db.NoDrawingLine).filter_by(order_id=oid).delete()
        s.add_all([
            db.NoDrawingLine(order_id=oid, name="Chair Revolving Mesh\n(Size: standard)", qty=24, reason="Bought-out item",
                             description="Mesh back, nylon base\nArm: fixed", no=0, by=""),            # set aside by the rule (old data: no number)
            db.NoDrawingLine(order_id=oid, name="Visitor chair", qty=2.5, reason="Bought-out item", description="", no=7, by="Kushal"),   # removed by a person
            db.NoDrawingLine(order_id=oid, name="Installation", qty=1, reason="Installation, delivery or transport", description="Site work"),
            db.NoDrawingLine(order_id=oid, name="Design service", qty=1, reason="Service"),
            db.NoDrawingLine(order_id=oid, name="Pedestal lock set", qty=None, reason="Bought-out item")])  # empty quantity: kept as 1
        # an AI change waiting and an approved drawing on the same quotation: still listed
        l1 = s.query(db.OrderLine).filter_by(order_id=oid, no=1).one()
        s.add(db.AiTurn(line_id=l1.id, typed="2 shelves", kind="change", said="Shelves 2", status="trial", values={}, by="Anchal"))
        s.add(db.Step(order_id=oid, kind="approved", by="Kushal"))
        s.commit()
    v = c.get("/purchase").text
    assert REF in v and "JO-26-27-512" in v and "3 lines · qty 27.5" in v
    assert purchase.count() == 1 and re.search(r'Purchase<span class="count"[^>]*>1</span>', c.get("/").text)
    one = c.get("/purchase/" + REF).text
    assert "Chair Revolving Mesh" in one and "Mesh back, nylon base Arm: fixed" in one and ">24<" in one
    assert "Product 7 · Visitor chair" in one and ">2.5<" in one
    assert "Pedestal lock set" in one and ">—<" in one                           # no description
    assert purchase._qty(None) == "—" and purchase._qty("") == "—" and purchase._qty(3.0) == "3"
    assert "Installation" not in one and "Design service" not in one             # not bought here
    assert "Mark ordered" in one and "Export" in one                              # Kushal 4-Dec-2026: Mark ordered, Export
    # search
    assert REF in c.get("/purchase?q=jo-26-27").text and 'No quotations match "zzz".' in c.get("/purchase?q=zzz").text
    assert c.get("/purchase?page=-2").status_code == 200 and c.get("/purchase?page=40").status_code == 200
    # archived: off the list, its own page still opens
    with db.Session() as s:
        s.query(db.Order).filter_by(id=oid).one().archived_at = db.now(); s.commit()
    assert REF not in c.get("/purchase").text and purchase.count() == 0
    assert "taken off the active lists" in c.get("/purchase/" + REF).text
    with db.Session() as s:
        s.query(db.Order).filter_by(id=oid).one().archived_at = None; s.commit()


def test_production_kept_out():
    with db.Session() as s:
        if not s.query(db.User).filter_by(email="prod.purchase@encoreprimefurniture.com").count():
            s.add(db.User(email="prod.purchase@encoreprimefurniture.com", name="Prod P", role="production")); s.commit()
        pid = s.query(db.User).filter_by(email="prod.purchase@encoreprimefurniture.com").one().id
    as_(pid)
    assert c.get("/purchase", follow_redirects=False).status_code in (303, 403)
    assert "/purchase" not in re.search(r'<nav class="sidenav".*?</nav>', c.get("/production").text, re.S).group(0)
    as_(1)
