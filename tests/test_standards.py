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
    assert "Linear workstation" in h and "Behind a user" in h and "18 mm shelf span" in h and "draft" in h
    assert standards.value("chair_zone") == 1000 and standards.value("back_to_back") == 1500 and standards.value("storage_front") == 600 and standards.value("main_aisle") == 1200 and standards.value("main_aisle", preferred=True) == 1500
    assert standards.size("ws_linear")["L"] == [1050, 1200, 1350, 1500] and standards.size("ws_linear")["D"] == [600, 750]
    assert row("chair_zone").confirmed and row("chair_zone").changed_by == "Kushal 06-Dec-2026"     # Kushal's answers of 06-Dec
    assert not row("shelf_span_18").confirmed


def test_staff_cannot_see_or_edit():
    as_(ANCHAL)
    assert c.get("/standards").status_code == 403
    assert c.post("/standards/%d" % row("chair_zone").id, data={"value": "800"}).status_code == 403
    assert 'href="/standards"' not in c.get("/").text
    assert row("chair_zone").value == 1000


def test_edit_is_recorded_and_only_kushal_confirms():
    as_(SUSHIL)
    assert c.post("/standards/%d" % row("main_aisle").id, data={"value": "1300"}).status_code == 403   # confirmed by Kushal: locked
    rid = row("column_passage").id
    assert c.post("/standards/%d" % rid, data={"item": "Passage round a column", "value": "650", "note": ""},
                  follow_redirects=False).status_code == 303
    assert row("column_passage").value == 650 and standards.value("column_passage") == 650
    with db.Session() as s:
        lg = s.query(db.StandardLog).filter_by(standard_id=rid).one()
        assert (lg.field, lg.old, lg.new, lg.by) == ("value", "600", "650", "Sushil Singhal")
    assert c.post("/standards/%d" % rid, data={"value": "650", "confirmed": "1"}).status_code == 403     # only Kushal confirms
    as_(KUSHAL)
    c.post("/standards/%d" % rid, data={"value": "650", "confirmed": "1"})
    assert row("column_passage").confirmed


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
    assert row("column_passage").value == 650                                                # an edited row is kept


def test_kushal_answers_reach_an_old_database():
    """A desk seeded before 06-Dec-2026 (chair space 700, storage 900, rules proposed): Kushal's answers are applied once,
    a row someone edited by hand is left alone, and a dropped rule goes."""
    with db.Session() as s:
        cz = s.query(db.Standard).filter_by(key="chair_zone").one(); cz.value, cz.changed_by, cz.confirmed = 700, "draft (#102)", False
        sf = s.query(db.Standard).filter_by(key="storage_front").one(); sf.value, sf.changed_by = 900, "Sushil Singhal"
        s.add(db.Standard(kind="rule", key="rule_seat_run", item="8 per side", note="Seats", changed_by="proposed (v5 N30)"))
        s.query(db.Standard).filter_by(key="rule_dead_end").one().changed_by = "proposed (v5 N30)"
        s.commit()
    assert standards.value("chair_zone") == 1000 and standards.value("storage_front") == 900   # hand edit kept
    with db.Session() as s:
        assert s.query(db.Standard).filter_by(key="rule_seat_run").count() == 0
        assert s.query(db.Standard).filter_by(key="rule_dead_end").one().confirmed
