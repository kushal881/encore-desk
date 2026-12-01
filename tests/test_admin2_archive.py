"""Secondary administrator archives and reopens (issue #96, Kushal 30-Nov-2026): Sushil can archive (with a reason) and reopen a
project, like Kushal; staff cannot; the Archive box shows for both administrators; "Delete permanently" stays Kushal's.
Covers an old archived project (archived before this change) reopening, an approved / locked project archived with its drawings
kept, an empty reason refused, and the Projects page "Archived" tag. Drawing parts need ENGINES_DIR."""
import os, sys, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from fastapi.testclient import TestClient
from desk.app import app
from desk import db, engines

A, B = "/orders/Q-2026-10-444", "/orders/SAMPLE-REPEAT-1"
c = TestClient(app)
KUSHAL, SUSHIL, ANCHAL = 1, 2, 3


def as_(uid):
    c.post("/logout"); c.post("/login/dev/%d" % uid)


def archived(ref):
    with db.Session() as s:
        return s.query(db.Order).filter_by(source_ref=ref).one().archived_at is not None


def test_secondary_admin_archives_and_reopens():
    as_(KUSHAL); c.get(A); c.get(B)
    as_(SUSHIL)
    h = c.get(A).text
    assert "Archive this project" in h and "Delete this test project permanently" not in h
    assert c.post(A + "/archive", data={"reason": "  "}).status_code == 400            # empty reason refused
    assert not archived("Q-2026-10-444")
    r = c.post(A + "/archive", data={"reason": "test project"}, follow_redirects=False)
    assert r.status_code == 303 and archived("Q-2026-10-444")
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref="Q-2026-10-444").one()
        assert o.archived_by == "Sushil Singhal" and any("archived by Sushil Singhal: test project" in m.text for m in o.messages)
    p = c.get("/projects?show=All").text
    row = p.split("Q-2026-10-444")[0].rsplit("<tr", 1)[1]
    assert "Archived</span>" in row                                                       # the Projects page shows the tag
    assert "Q-2026-10-444" not in c.get("/projects").text                                  # off the active list
    assert ">Reopen</button>" in c.get(A).text
    assert c.post(A + "/reopen", follow_redirects=False).status_code == 303 and not archived("Q-2026-10-444")


def test_staff_refused():
    as_(ANCHAL)
    assert "Archive this project" not in c.get(B).text
    assert c.post(B + "/archive", data={"reason": "x"}).status_code == 403 and not archived("SAMPLE-REPEAT-1")
    as_(KUSHAL); c.post(B + "/archive", data={"reason": "client dropped"})
    as_(ANCHAL)
    assert c.post(B + "/reopen").status_code == 403 and archived("SAMPLE-REPEAT-1")


def test_old_archived_project_reopens():
    """Archived by Kushal (as before this change): Sushil can reopen it."""
    as_(SUSHIL)
    assert archived("SAMPLE-REPEAT-1")
    c.post(B + "/reopen")
    assert not archived("SAMPLE-REPEAT-1")


def test_approved_locked_project_archived_keeps_drawings():
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    as_(KUSHAL)
    with db.Session() as s:
        qs = {q.key: q.id for q in s.query(db.Question).join(db.OrderLine).join(db.Order).filter(db.Order.source_ref == "Q-2026-10-444")}
    for k, val in (("note", "Black bracket"), ("size", "L1200 D450 H750"), ("shelves", "1"), ("hinge", "Right")):
        c.post("%s/answer/%d" % (A, qs[k]), data={"value": val})
    c.post(A + "/draw"); c.post(A + "/issue", data={"folder_no": "6", "nos": "1", "back": "issue"})
    with db.Session() as s:
        r = s.query(db.Revision).first()
        s.add(db.Approval(order_id=r.line.order_id if hasattr(r, "line") else s.query(db.Order).filter_by(source_ref="Q-2026-10-444").one().id,
                          revision_id=r.id, outcome="approved", name="Mr Singh", how="phone", note="ok")); s.commit()
        n = s.query(db.Revision).count()
    as_(SUSHIL)
    c.post(A + "/archive", data={"reason": "order on hold"})
    assert archived("Q-2026-10-444")
    with db.Session() as s:
        assert s.query(db.Revision).count() == n and s.query(db.Approval).count() == 1
    c.post(A + "/reopen")
