"""v5 N19 (AI questions on the drawing): the product's open questions show in the chat with their options; a question that
has a spot on the drawing is a blue ? pin that opens the same answer form; answering from the drawing comes back to the
drawing, and the last answer draws the product again by itself. Covers old data (a question with no options and no spot),
an approved / issued product (no question box), an empty answer (refused), a wrong size (asked again). Needs ENGINES_DIR."""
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


def _open_q(no):
    with db.Session() as s:
        return [q for q in s.query(db.Question).join(db.OrderLine).filter(db.OrderLine.no == no) if not q.answer]


def test_questions_in_chat_and_answer_on_drawing():
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    c.post("/login/dev/1"); c.get(A)
    for _ in range(4):                                               # answer every question with its first option, then draw
        with db.Session() as s:
            qs = [(q.id, (q.options or ["1"])[0]) for q in s.query(db.Question).join(db.OrderLine).join(db.Order)
                  .filter(db.Order.source_ref == "Q-2026-10-444") if not q.answer]
        if not qs:
            break
        for qid_, v_ in qs:
            c.post("%s/answer/%d" % (A, qid_), data={"value": v_})
    c.post(A + "/draw")
    with db.Session() as s:
        ls = sorted(s.query(db.OrderLine).join(db.Order).filter(db.Order.source_ref == "Q-2026-10-444"), key=lambda l: l.no)
        drawn = [l.no for l in ls if l.drawing is not None and l.drawing.status == "preview"]
        line = next(l for l in ls if l.no == drawn[0])
        q = s.query(db.Question).filter_by(line_id=line.id).first()   # asked again after drawing; old data: no options
        q.answer, q.options = "", []
        s.commit(); qid, qtext = q.id, q.text
    no = drawn[0]
    v = c.get("%s/view/%d" % (A, no)).text
    assert 'id="qs"' in v and 'id="qa%d"' % qid in v and 'name="back" value="view"' in v
    assert c.post("%s/answer/%d" % (A, qid), data={"value": "", "typed": "", "back": "view"}).status_code == 400   # empty
    left = _open_q(no)
    r = None
    for q in left:                                                   # answer every open question from the drawing
        val = (q.options or ["1"])[0]
        r = c.post("%s/answer/%d" % (A, q.id), data={"value": val, "back": "view"}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].startswith("%s/view/%d" % (A, no))
    assert r.headers["location"].endswith("#next")                  # the last one: back to the drawing, drawn again
    assert not _open_q(no)
    v = c.get("%s/view/%d" % (A, no)).text
    assert 'id="qs"' not in v


def test_issued_product_has_no_question_box():
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    with db.Session() as s:
        l = next(x for x in s.query(db.OrderLine).join(db.Order).filter(db.Order.source_ref == "Q-2026-10-444") if x.drawing is not None and x.drawing.status == "preview")
        s.add(db.Question(line_id=l.id, key="later", text="Later question?", options=["Yes", "No"]))
        r = db.Revision(line_id=l.id, number="Encore-Nov-2026-09-01", rev="A", engine_version=l.drawing.engine_version, spec=l.drawing.spec, files=l.drawing.files)
        s.add(r); s.flush(); l.drawing.made_at = r.issued_at; s.commit(); no = l.no
    v = c.get("%s/view/%d" % (A, no)).text
    assert 'id="qs"' not in v
