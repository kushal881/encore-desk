"""v5 N13: "I'm not sure" -> plain explanation -> Ask someone. A coordinator asks about a question or a build-check item; it is
listed for Kushal and Sushil in Approvals; their answer comes back to the product; Kushal can keep a red item as it is from there.
Covers an empty ask (refused), a second ask on the same item (not made twice), a coordinator trying to answer (refused), old
data (a product with no asks), and the explanation for an unknown check. Needs ENGINES_DIR."""
import os, sys, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from fastapi.testclient import TestClient
from desk.app import app, load
from desk import db, engines, buildcheck, askhelp

A = "/orders/Q-2026-10-444"
c = TestClient(app)


def test_explain():
    assert "2420 x 1810" in askhelp.explain("b", "Board size") and "cannot guess" in askhelp.explain("q")
    assert askhelp.explain("b", "Something new")                            # unknown check: a plain sentence all the same


def test_ask_and_answer():
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    c.post("/login/dev/1"); c.get(A)
    for _ in range(4):
        with db.Session() as s:
            qs = [(q.id, (q.options or ["1"])[0]) for q in s.query(db.Question).join(db.OrderLine).join(db.Order)
                  .filter(db.Order.source_ref == "Q-2026-10-444") if not q.answer]
        if not qs:
            break
        for qid, v in qs:
            c.post("%s/answer/%d" % (A, qid), data={"value": v})
    c.post(A + "/draw")
    l = next(x for x in load("Q-2026-10-444").lines if x.drawing is not None and x.drawing.status == "preview")
    with db.Session() as s:
        d = s.get(db.Drawing, l.drawing.id)
        d.files = dict(d.files, build_rules=[dict(key="board:back", level="red", title="Board size", text="back is 2500 x 1900", parts=["back"])])
        s.commit()
    assert 'id="help"' not in c.get("%s/view/%d" % (A, l.no)).text           # old data: no asks yet
    c.post("/logout"); c.post("/login/dev/3")                               # a coordinator
    v = c.get("%s/view/%d" % (A, l.no)).text
    assert "I'm not sure" in v and "2420 x 1810" in v and "Ask someone" in v
    assert c.post("%s/view/%d/ask" % (A, l.no), data={"about": "b:board:back", "topic": ""}).status_code == 400   # empty
    for _ in range(2):                                                      # asked twice: one ask
        c.post("%s/view/%d/ask" % (A, l.no), data={"about": "b:board:back", "topic": "Board size: back is 2500 x 1900", "note": "Client wants one piece"})
    assert len(askhelp.open_asks()) == 1
    v = c.get("%s/view/%d" % (A, l.no)).text
    assert "Waiting for Kushal or Sushil" in v
    hid = askhelp.open_asks()[0].id
    assert c.post("/approvals/help/%d" % hid, data={"text": "ok"}).status_code == 403   # a coordinator cannot answer
    c.post("/logout"); c.post("/login/dev/1")
    c.get("/")                                                              # Kushal 8-Dec-2026: on the bell, opening the question itself
    with db.Session() as s:
        n = s.query(db.Notification).filter_by(source="help:%d" % hid).first()
    assert n is not None and n.url == "/approvals#help%d" % hid and "is not sure" in n.title
    a = c.get("/approvals").text
    assert 'id="help%d"' % hid in a
    assert "Questions from the team" in a and "Client wants one piece" in a and "Keep it as it is" in a
    assert c.post("/approvals/help/%d" % hid, data={"text": ""}).status_code == 400
    c.post("/approvals/help/%d" % hid, data={"text": "Use a 2440 x 1220 board joined in the middle", "keep": "1"})
    assert not askhelp.open_asks()
    c.get("/")
    with db.Session() as s:
        assert s.query(db.Notification).filter_by(source="help:%d" % hid).first().resolved_at is not None   # answered: off the bell
    l = next(x for x in load("Q-2026-10-444").lines if x.no == l.no)
    assert buildcheck.items(l)["red"] == 0                                  # kept as it is by Kushal
    v = c.get("%s/view/%d" % (A, l.no)).text
    assert "joined in the middle" in v and "Kept as is" in v
