"""Joinery sheet and drilling list on the desk (approved engines v20, 30-Nov-2026): an option when making production
drawings. Ticked: the engine adds the joinery sheet (one page) to each board product's production drawing and the desk keeps
the drilling list Excel with the set; not ticked: production drawings as before. Covers old data (sets made before, an older
engine without these), the subcontractor set (never), a released (locked) set made again, salespeople (no download), empty
values (a product without board joints). Needs ENGINES_DIR = approved engines v20 or later."""
import os, sys, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
for k in ("BUCKET", "AWS_S3_BUCKET_NAME"):
    os.environ.pop(k, None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from fastapi.testclient import TestClient
from desk.app import app
from desk import db, engines, storage

c = TestClient(app)
A = "/orders/Q-2026-10-444"
KUSHAL, SUSHIL = 1, 2


def as_(uid):
    c.post("/logout"); c.post("/login/dev/%d" % uid)


def sets(kind="PRODUCTION"):
    with db.Session() as s:
        return {no: ps for ps, no in s.query(db.ProductionSet, db.OrderLine.no).join(db.OrderLine, db.OrderLine.id == db.ProductionSet.line_id)
                .filter(db.ProductionSet.kind == kind)}


def pages(ps, i=0):
    import pymupdf
    with pymupdf.open(ps.files[i]["pdf"]) as d:
        return len(d)


def test_joinery_and_drilling(monkeypatch):
    if not engines.ENGINES_DIR or not engines.has_joinery():
        pytest.skip("needs ENGINES_DIR with the approved engines v20 or later")
    monkeypatch.setattr(storage, "keep", lambda path, key: key)
    as_(SUSHIL); c.get(A)
    with db.Session() as s:
        qs = {q.key: q.id for q in s.query(db.Question)}
    for key, val in (("note", "Black bracket"), ("size", "L1200 D450 H750"), ("shelves", "1"), ("hinge", "Right")):
        c.post("%s/answer/%d" % (A, qs[key]), data={"value": val})
    c.post(A + "/draw")
    c.post(A + "/issue", data={"folder_no": "5", "back": "issue"})
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref="Q-2026-10-444").one()
        o.delivery_date = "10 DEC 2026"
        s.add(db.Step(order_id=o.id, kind="approved", note="Mr Singh, by email", by="Sushil Singhal")); s.commit()
    as_(KUSHAL); c.post(A + "/step/released", data={"note": ""}); as_(SUSHIL)
    # old way (not ticked): no joinery page, no drilling list; the option is on the form, unticked
    c.post(A + "/sets/production", data={"job_order": "JO 1"})
    before = sets()
    assert before and all(not ps.joinery and not ps.drilling and not ps.drilling_note for ps in before.values())
    plain = {no: pages(ps) for no, ps in before.items()}
    page = c.get(A).text
    assert 'name="joinery" value="1"' in page and "Drilling list (Excel)" not in page
    # ticked: board products get the joinery page and the drilling list; a product without board joints says so
    c.post(A + "/sets/production", data={"job_order": "JO 1", "joinery": "1"})
    after = sets()
    boards = [no for no, ps in after.items() if ps.drilling]
    assert boards, {no: ps.drilling_note for no, ps in after.items()}
    for no in boards:
        ps = after[no]
        assert ps.joinery and os.path.exists(ps.drilling) and "holes" in ps.drilling_note
        assert pages(ps) == plain[no] + 1                              # one joinery page added to the complete product
        import openpyxl
        ws = openpyxl.load_workbook(ps.drilling).active
        assert ws.max_row > 2                                         # a row per hole
    page = c.get(A).text
    assert "Drilling list (Excel)" in page and "With the joinery sheet" in page and "checked" in page.split('name="joinery"')[1][:40]
    # the download: production staff yes, sales no; a set without a list: 404
    sid = after[boards[0]].id
    r = c.get("/sets/%d/drilling.xlsx" % sid)
    assert r.status_code == 200 and r.content[:2] == b"PK"
    with db.Session() as s:
        s.add(db.User(email="sales.ravi@encoreprimefurniture.com", name="Ravi", role="sales")); s.commit()
        sales = s.query(db.User).filter_by(name="Ravi").one().id
    as_(sales)
    assert c.get("/sets/%d/drilling.xlsx" % sid).status_code == 403
    as_(SUSHIL)
    nolist = next((ps.id for ps in after.values() if not ps.drilling), None)
    if nolist:
        assert c.get("/sets/%d/drilling.xlsx" % nolist).status_code == 404
    # the subcontractor set never gets them, even when asked
    c.post(A + "/sets/vendor", data={"job_order": "JO 1", "joinery": "1"})
    assert all(not ps.joinery and not ps.drilling for ps in sets("VENDOR").values())
    # an older engine without them: production drawings as before, with a plain note
    monkeypatch.setattr(engines, "has_joinery", lambda edir=None: False)
    c.post(A + "/sets/production", data={"job_order": "JO 1", "joinery": "1"})
    old = sets()
    assert all(not ps.joinery and not ps.drilling and "no joinery sheet yet" in ps.drilling_note for ps in old.values())
    # a released set made again keeps its P number (screen 11) and gets the drilling list again
    monkeypatch.undo(); monkeypatch.setattr(storage, "keep", lambda path, key: key)
    with db.Session() as s:
        ps = s.get(db.ProductionSet, sets()[boards[0]].id); ps.released_by, ps.released_at = "Kushal", db.now(); s.commit()
    c.post(A + "/sets/production", data={"job_order": "JO 1", "joinery": "1"})
    again = sets()[boards[0]]
    assert again.prod_no == 1 and again.released_by == "Kushal" and again.drilling


def test_old_sets_and_empty_values():
    """Sets made before this version (no joinery fields) read as "not asked"; the engine call refuses an engine without it."""
    with db.Session() as s:
        assert db.ProductionSet().joinery in (None, False)
    with pytest.raises(RuntimeError, match="no drilling list yet"):
        engines.drilling({"model": {"type": "storage"}}, "x/y.xlsx", "/nowhere")
