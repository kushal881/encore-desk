"""v5 N14 follow-up (desk #189, Kushal 4-Dec-2026): Purchase "Mark ordered" and "Export".
Covers: mark ordered (shown with who and when, written in the history, kept on the desk only), undo by an administrator only,
"N of M ordered" on the list, the Excel export; old data (items set aside before this change: Not ordered); a quotation with
an AI change waiting still marked normally; an archived quotation (no marking); empty values (an item with no quantity, an
unknown item or quotation); production staff kept out of marking."""
import os, sys, io, re, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from fastapi.testclient import TestClient
from desk.app import app
from desk import db

REF = "Q-2026-10-444"
c = TestClient(app)


def as_(uid):
    c.post("/logout"); c.post("/login/dev/%d" % uid)


def user(email, name, role):
    with db.Session() as s:
        if not s.query(db.User).filter_by(email=email).count():
            s.add(db.User(email=email, name=name, role=role)); s.commit()
        return s.query(db.User).filter_by(email=email).one().id


def setup_items():
    as_(1); c.get("/orders/" + REF)
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref=REF).one()
        s.query(db.NoDrawingLine).filter_by(order_id=o.id).delete()
        a = db.NoDrawingLine(order_id=o.id, name="Chair Revolving Mesh\n(Size: standard)", qty=24, reason="Bought-out item", description="Mesh back")
        b = db.NoDrawingLine(order_id=o.id, name="Whiteboard", qty=None, reason="Bought-out item", no=7, by="Kushal")   # old data, no qty given (kept as 1)
        l1 = s.query(db.OrderLine).filter_by(order_id=o.id, no=1).one()
        s.add_all([a, b, db.AiTurn(line_id=l1.id, typed="2 shelves", kind="change", said="Shelves 2", status="trial", values={}, by="Anchal")])
        s.commit()
        return o.id, a.id, b.id


def history(oid):
    with db.Session() as s:
        return " ".join(m.text for m in s.query(db.Message).filter_by(order_id=oid))


def test_mark_undo_export():
    oid, a, b = setup_items()
    p = c.get("/purchase/" + REF).text
    assert p.count("Mark ordered") == 2 and "Ordered</span>" not in p             # old data: nothing ordered yet
    assert "0 of 2 ordered" in c.get("/purchase").text
    r = c.post("/purchase/%s/%d/ordered" % (REF, a), follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/purchase/" + REF
    p = c.get("/purchase/" + REF).text
    assert "Ordered</span>" in p and "Kushal" in p and p.count("Mark ordered") == 1 and "Undo" in p
    assert "1 of 2 ordered" in c.get("/purchase").text
    assert "marked ordered by" in history(oid) and "Chair Revolving Mesh (qty 24)" in history(oid)
    c.post("/purchase/%s/%d/ordered" % (REF, a))                                    # twice: nothing more
    assert history(oid).count("marked ordered") == 1
    import openpyxl
    x = c.get("/purchase/%s/export.xlsx" % REF)
    assert x.status_code == 200 and "Purchase list %s.xlsx" % REF in x.headers["content-disposition"]
    rows = list(openpyxl.load_workbook(io.BytesIO(x.content)).active.iter_rows(values_only=True))
    assert rows[2] == ("Product", "Description", "Qty", "Status", "Ordered by", "Ordered on")
    assert rows[3][0] == "Chair Revolving Mesh" and rows[3][2] == 24 and rows[3][3] == "Ordered"
    assert rows[4][0] == "Product 7 · Whiteboard" and rows[4][2] == 1 and rows[4][3] == "Not ordered"
    # undo: administrators only
    des = user("design.p@encoreprimefurniture.com", "Des P", "drawing")
    as_(des)
    assert "Undo" not in c.get("/purchase/" + REF).text
    assert c.post("/purchase/%s/%d/undo" % (REF, a)).status_code == 403
    assert c.post("/purchase/%s/%d/ordered" % (REF, b)).status_code in (200, 303)  # a designer may mark
    as_(1)
    c.post("/purchase/%s/%d/undo" % (REF, a))
    assert "taken back by" in history(oid) and "2 of 2" not in c.get("/purchase").text


def test_empty_archived_and_production():
    oid, a, b = setup_items()
    assert c.post("/purchase/%s/99999/ordered" % REF).status_code == 404
    assert c.post("/purchase/NOPE/%d/ordered" % a).status_code == 404
    assert c.get("/purchase/NOPE/export.xlsx").status_code == 404
    prod = user("prod.p@encoreprimefurniture.com", "Prod P", "production")
    as_(prod)
    assert c.post("/purchase/%s/%d/ordered" % (REF, a)).status_code == 403
    as_(1)
    with db.Session() as s:
        s.get(db.Order, oid).archived_at = db.now(); s.commit()
    assert c.post("/purchase/%s/%d/ordered" % (REF, a)).status_code == 400
    assert "Mark ordered" not in c.get("/purchase/" + REF).text


def test_mark_all_ordered():
    """Kushal 8-Dec-2026 (fewer steps): every item not ordered yet in one press; production may not; nothing left: no button."""
    oid, a, b = setup_items()
    with db.Session() as s:
        s.get(db.Order, oid).archived_at = None; s.commit()                  # the test before took it off the lists
    assert "Mark all 2 ordered" in c.get("/purchase/" + REF).text
    prod = user("prod.q@encoreprimefurniture.com", "Prod Q", "production")
    as_(prod)
    assert c.post("/purchase/%s/ordered-all" % REF).status_code == 403
    as_(1)
    r = c.post("/purchase/%s/ordered-all" % REF, follow_redirects=False)
    assert r.status_code == 303 and "2 of 2 ordered" in c.get("/purchase").text and "2 bought-out items marked ordered" in history(oid)
    assert "Mark all" not in c.get("/purchase/" + REF).text
    assert c.post("/purchase/NOPE/ordered-all").status_code == 404
