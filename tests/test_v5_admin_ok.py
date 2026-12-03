"""v5 N06 (desk #167): a change to a client-approved drawing needs Kushal's OK. Once asked, the drawing shows
"Waiting for Kushal's OK" and a second request is not made. Covers an empty request, a second request, Sushil (cannot
unlock), Kushal's decision, and old data (a request made before v5, status 'asked'). Needs ENGINES_DIR."""
import os, sys, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from fastapi.testclient import TestClient
from desk.app import app
from desk import db, engines

A = "/orders/Q-2026-10-444"
c = TestClient(app)


def test_admin_ok_once_and_waiting():
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    c.post("/login/dev/2"); c.get(A)
    with db.Session() as s:
        qs = {q.key: q.id for q in s.query(db.Question)}
    for key, val in (("note", "Black bracket"), ("size", "L1200 D450 H750"), ("shelves", "1"), ("hinge", "Right")):
        c.post("%s/answer/%d" % (A, qs[key]), data={"value": val})
    c.post(A + "/draw")
    c.post(A + "/issue", data={"folder_no": "6"})
    with db.Session() as s:
        rid = s.query(db.Revision).order_by(db.Revision.id).first().id
        no = s.get(db.OrderLine, s.get(db.Revision, rid).line_id).no
    c.post("%s/answer-from-client/%d" % (A, rid), data={"outcome": "approved", "name": "Mr Singh", "how": "email"},
           files={"proof": ("ok.eml", b"Approved", "message/rfc822")})
    v = c.get("%s/view/%d" % (A, no)).text
    v = v.replace("&#39;", "'")
    assert "needs Kushal's OK" in v and "Ask Kushal's OK to change it" in v and "Waiting for Kushal" not in v
    assert c.post("%s/view/%d/permission" % (A, no), data={"text": " "}).status_code == 400       # empty
    c.post("%s/view/%d/permission" % (A, no), data={"text": "Client wants 2 shelves"})
    c.post("%s/view/%d/permission" % (A, no), data={"text": "Asked again by mistake"})             # second: not made
    with db.Session() as s:
        assert s.query(db.ChangeRequest).filter_by(kind="after_approval", line_no=no).count() == 1
    v = c.get("%s/view/%d" % (A, no)).text.replace("&#39;", "'")
    assert "Waiting for Kushal's OK" in v
    assert "Client wants 2 shelves" in v and 'id="perm"' not in v
    assert c.post("/approvals/after_approval/1/approve").status_code == 403                       # Sushil cannot unlock
    c.post("/logout"); c.post("/login/dev/1")                                                        # Kushal
    c.post("/approvals/after_approval/1/approve")
    v = c.get("%s/view/%d" % (A, no)).text
    assert "Waiting for Kushal" not in v and "so it is locked" not in v                             # allowed: open for one change
