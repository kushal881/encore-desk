"""Answer buttons on the Specify page: clicking an option (e.g. Left / Right) records it; typing still works; an empty answer
is refused. Before the fix the option button and the empty text box were both named "value", so the empty box won and every
option button failed with "Pick one of the options"."""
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


def _open_questions():
    with db.Session() as s:
        return [(q.id, q.key, list(q.options or [])) for q in s.query(db.Question).filter_by(answer="").all()]


def test_option_button_and_typed_answer():
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    c.post("/login/dev/2")
    c.get(A)
    qs = [q for q in _open_questions() if q[2]]
    assert qs, "the sample order has questions with options"
    qid, key, opts = qs[0]
    # the page itself: the text box is "typed", the buttons are "value"
    with db.Session() as s:
        no = s.get(db.OrderLine, s.get(db.Question, qid).line_id).no
    page = c.get(A + "/specify/%d" % no).text
    assert 'name="typed" placeholder="Or type the answer"' in page and 'name="value" placeholder' not in page
    # a browser sends the clicked button's value plus the (empty) text box
    r = c.post(A + "/answer/%d" % qid, data={"value": opts[0], "typed": "", "back": "specify"}, follow_redirects=False)
    assert r.status_code == 303
    with db.Session() as s:
        assert s.get(db.Question, qid).answer == opts[0]
    # typing an answer and pressing Send (no button value) still works
    qid2 = [q for q in _open_questions()][0][0]
    r = c.post(A + "/answer/%d" % qid2, data={"typed": " my own answer ", "back": "specify"}, follow_redirects=False)
    assert r.status_code == 303
    with db.Session() as s:
        assert s.get(db.Question, qid2).answer == "my own answer"


def test_empty_answer_refused_and_old_form_still_works():
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    c.post("/login/dev/2")
    c.get(A)
    left = _open_questions()
    if not left:
        pytest.skip("no open question left")
    qid = left[0][0]
    r = c.post(A + "/answer/%d" % qid, data={"value": "", "typed": "  "})
    assert r.status_code == 400 and "Pick one of the options" in r.text
    # the Client conversation tab (order.html) still posts a single "value": unchanged
    r = c.post(A + "/answer/%d" % qid, data={"value": "Yes"}, follow_redirects=False)
    assert r.status_code == 303
    with db.Session() as s:
        assert s.get(db.Question, qid).answer == "Yes"
