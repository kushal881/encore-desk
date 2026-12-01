"""Issue #121: "Remove from the desk" sits at the very bottom of the project page (the last thing on it), not in the header card.
Same rules as before: administrator only, never once a drawing is issued, same route and confirmation. Covers an old project, a
project with an AI change waiting, an issued project and a project with no products."""
import os, sys, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from fastapi.testclient import TestClient
from desk.app import app
from desk import db

c = TestClient(app)
B = "/orders/SAMPLE-REPEAT-1"
CONFIRM = 'data-confirm="Remove SAMPLE-REPEAT-1 from the desk?\\nIts answers and previews here are deleted. Nothing changes in Odoo, and the order can be opened again." data-yes="Yes, remove"'


def _body(h):
    """The page body as written by the project page (the footer scripts after it are left out)."""
    return h[:h.index("</main>")] if "</main>" in h else h


def at_bottom(h):
    """True when the Remove form is the last form of the page and comes after the products list and the right-hand panel."""
    b = _body(h)
    i = b.find('action="/orders/SAMPLE-REPEAT-1/remove"')
    if i < 0:
        return False
    header_end = b.find("drawings issued · engines in use")
    return (i > header_end > 0 and i > b.find("Check Odoo again") and i > b.find('id="sets"')
            and b.find("<form", i + 1) < 0)


def test_admin_sees_it_last():
    c.post("/login/dev/1")
    h = c.get(B).text
    assert at_bottom(h) and h.count("Remove from the desk") == 1
    assert CONFIRM in h                                                        # same confirmation as before
    head = _body(h)[:_body(h).find("drawings issued · engines in use")]
    assert "Remove from the desk" not in head and "Delete this test project permanently" in head   # the others stay put
    assert "Archive this project" in h


def test_not_for_other_users():
    c.post("/logout"); c.post("/login/dev/2")                                  # Sushil is not the administrator
    assert "Remove from the desk" not in c.get(B).text
    assert c.post(B + "/remove").status_code == 403
    c.post("/logout"); c.post("/login/dev/1")


def test_old_project_and_ai_change_waiting():
    """Old data (a project read by an earlier version, nothing issued) and a waiting AI change: still at the bottom, still works."""
    c.get(B)
    with db.Session() as s:
        l = s.query(db.Order).filter_by(source_ref="SAMPLE-REPEAT-1").one().lines[0]
        s.add(db.AiTurn(line_id=l.id, typed="make it 1500", kind="change", status="trial")); s.commit()
    assert at_bottom(c.get(B).text)


def test_empty_project_still_at_the_bottom():
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref="SAMPLE-REPEAT-1").one()
        for l in list(o.lines):
            s.delete(l)
        s.commit()
    h = c.get(B).text
    assert at_bottom(h)
    r = c.post(B + "/remove", follow_redirects=False)                           # same route, same result
    assert r.status_code == 303 and r.headers["location"] == "/"


def test_hidden_once_issued():
    A = "/orders/Q-2026-10-444"
    c.get(A)
    with db.Session() as s:
        l = s.query(db.Order).filter_by(source_ref="Q-2026-10-444").one().lines[0]
        s.add(db.Revision(line_id=l.id, number="Encore-Dec-2026-06-01", rev="A", spec={}, engine_version="v1")); s.commit()
    h = c.get(A).text
    assert "Remove from the desk" not in h
    assert c.post(A + "/remove").status_code == 400
