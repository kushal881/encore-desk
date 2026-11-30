"""Standards page (issues #102 / #103 section 8): standard sizes, clearances and strength limits as an editable table that the
layout tool and the AI read. Seeded once with the #102 drafts (chair zone 700, Kushal 30-Nov-2026); rows stay "draft" until Kushal
confirms them; every change is recorded; staff cannot see or change them. Covers old databases (the seed is added once and
never overwrites a changed row) and empty / wrong values."""
import os, sys, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from fastapi.testclient import TestClient
from desk.app import app
from desk import db, standards

c = TestClient(app)
KUSHAL, SUSHIL, ANCHAL = 1, 2, 3


def as_(uid):
    c.post("/logout"); c.post("/login/dev/%d" % uid)


def row(key):
    with db.Session() as s:
        return s.query(db.Standard).filter_by(key=key).one()


def test_seeded_drafts_and_readers():
    as_(KUSHAL)
    h = c.get("/standards").text
    assert "Linear workstation" in h and "Office chair space" in h and "18 mm shelf span" in h and "draft" in h
    assert standards.value("chair_zone") == 700 and standards.value("main_aisle") == 1200 and standards.value("main_aisle", preferred=True) == 1500
    assert standards.size("ws_linear")["L"] == [1050, 1200, 1350, 1500] and standards.size("ws_linear")["D"] == [600, 750]
    assert not row("chair_zone").confirmed


def test_staff_cannot_see_or_edit():
    as_(ANCHAL)
    assert c.get("/standards").status_code == 403
    assert c.post("/standards/%d" % row("chair_zone").id, data={"value": "800"}).status_code == 403
    assert 'href="/standards"' not in c.get("/").text
    assert row("chair_zone").value == 700


def test_edit_is_recorded_and_only_kushal_confirms():
    as_(SUSHIL)
    rid = row("main_aisle").id
    assert c.post("/standards/%d" % rid, data={"item": "Main aisle (measured after the chair zones)", "value": "1300", "preferred": "1500", "note": ""},
                  follow_redirects=False).status_code == 303
    assert row("main_aisle").value == 1300 and standards.value("main_aisle") == 1300
    with db.Session() as s:
        lg = s.query(db.StandardLog).filter_by(standard_id=rid).one()
        assert (lg.field, lg.old, lg.new, lg.by) == ("value", "1200", "1300", "Sushil Singhal")
    assert c.post("/standards/%d" % rid, data={"value": "1300", "confirmed": "1"}).status_code == 403     # only Kushal confirms
    as_(KUSHAL)
    c.post("/standards/%d" % rid, data={"value": "1300", "confirmed": "1"})
    assert row("main_aisle").confirmed


def test_empty_and_wrong_values():
    as_(KUSHAL)
    rid = row("chair_zone").id
    assert c.post("/standards/%d" % rid, data={"value": ""}).status_code == 400            # a clearance needs a value
    assert c.post("/standards/%d" % rid, data={"value": "seven hundred"}).status_code == 400
    sid = row("ws_linear").id
    assert c.post("/standards/%d" % sid, data={"l": "1200, 1350"}).status_code == 400       # sizes separated by /
    assert c.post("/standards/%d" % sid, data={"item": " "}).status_code == 400
    assert c.post("/standards/%d" % sid, data={"l": "1200 / 1350 / 1500"}, follow_redirects=False).status_code == 303
    assert standards.size("ws_linear")["L"] == [1200, 1350, 1500]


def test_old_database_seed_once_never_overwrites():
    with db.Session() as s:
        n0 = s.query(db.Standard).count()
        assert standards.seed(s) == 0                                                     # nothing added twice
        s.query(db.Standard).filter_by(key="bookshelf").delete(); s.commit()
        assert standards.seed(s) == 1; s.commit()                                         # a missing row comes back
        assert s.query(db.Standard).count() == n0
    assert row("main_aisle").value == 1300                                                # an edited row is kept
