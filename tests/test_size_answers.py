"""Size answers (live desk 2 Dec 2026, Q-2026-11-507 Products 11, 13, 14, 16): "2400x1000x750mm" and "600x600x1200" were refused
because only "L.. D.. H.." was read, and an answer that is not a size ("standard size", "120 D400 H900") stopped the drawing.
Now every usual way of writing a size is read, and an answer that is not a size is kept unanswered and the question is asked again
(old data too). Issued products are never touched."""
import os, sys, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from desk.reading import size_answer


@pytest.mark.parametrize("text,want", [
    ("L2400 D1000 H750", (2400, 1000, 750)),
    ("make it 2400x1000x750mm", (2400, 1000, 750)),
    ("600x600x1200", (600, 600, 1200)),
    ("1200 x 450 x 750", (1200, 450, 750)),
    ("1200 × 450 × 750 mm", (1200, 450, 750)),
    ("800*400*1200", (800, 400, 1200)),
    ("1200mm x 450mm x 750mm", (1200, 450, 750)),
    ("1200 by 450 by 750", (1200, 450, 750)),
    ("standard size", None),
    ("120 D400 H900mm", None),           # 120 is a typing slip: asked again, never guessed
    ("L120 D400 H900", None),
    ("", None),
    (None, None),
    ("1200 x 450", None),                # two values are not a size
])
def test_size_answer(text, want):
    assert size_answer(text) == want


A = "/orders/Q-2026-10-444"


def _client():
    from fastapi.testclient import TestClient
    from desk.app import app
    from desk import engines
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    c = TestClient(app)
    c.post("/login/dev/2")
    c.get(A)
    return c


def _size_question(no, answer=""):
    from desk import db
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref="Q-2026-10-444").one()
        line = next(l for l in o.lines if l.no == no)
        q = db.Question(line_id=line.id, key="size", text="No size found on this line. What is the size (L, D, H in mm)?", options=[],
                        answer=answer, answered_by="old desk" if answer else "")
        s.add(q); s.commit()
        return q.id


def _q(qid):
    from desk import db
    with db.Session() as s:
        q = s.get(db.Question, qid)
        return q.answer, q.rejected


def test_not_a_size_is_asked_again_and_a_size_is_saved():
    c = _client()
    qid = _size_question(1)
    r = c.post(A + "/answer/%d" % qid, data={"typed": "standard size", "via": "typed", "back": "specify"}, follow_redirects=False)
    assert r.status_code == 303
    assert _q(qid) == ("", "standard size")
    from desk.app import T                                    # the question box (the sample line has a size, so the real
    from types import SimpleNamespace as N                    # page would not ask it: render the box itself)
    m = T.env.get_template("_qbeside.html").module
    html = str(m.forms(N(source_ref="Q-1"), None, [N(id=qid, text="What is the size?", since="", options=[], rejected="standard size")], "specify"))
    assert ("&#34;standard size&#34; is not a size" in html or "\"standard size\" is not a size" in html) and "1200 x 450 x 750" in html
    ok = str(m.forms(N(source_ref="Q-1"), None, [N(id=qid, text="What is the size?", since="", options=[], rejected="")], "specify"))
    assert "is not a size" not in ok
    r = c.post(A + "/answer/%d" % qid, data={"typed": "2400x1000x750mm", "via": "typed", "back": "specify"}, follow_redirects=False)
    assert r.status_code == 303
    assert _q(qid) == ("2400x1000x750mm", "")


def test_empty_answer_still_refused():
    c = _client()
    qid = _size_question(1)
    r = c.post(A + "/answer/%d" % qid, data={"value": "", "typed": " "})
    assert r.status_code == 400
    assert _q(qid) == ("", "")


def test_old_data_bad_size_answer_reopened():
    c = _client()
    qid = _size_question(2, answer="120 D400 H900mm")          # saved by an earlier desk, which accepted anything
    c.get(A)
    assert _q(qid) == ("", "120 D400 H900mm")
    good = _size_question(2, answer="L1200 D450 H750")       # a good old answer is left alone
    c.get(A)
    assert _q(good) == ("L1200 D450 H750", "")


def test_issued_product_never_touched():
    from desk import db
    c = _client()
    qid = _size_question(3, answer="standard size")
    with db.Session() as s:
        line = s.get(db.OrderLine, s.get(db.Question, qid).line_id)
        s.add(db.Revision(line_id=line.id, number="Encore-Dec-2026-99-03", rev="A")); s.commit()
    c.get(A)
    assert _q(qid) == ("standard size", "")


def test_spec_reads_the_new_forms():
    from desk import spec
    from desk.reading import size_answer as sa
    assert sa("make it 2400x1000x750mm") == (2400, 1000, 750)
    with pytest.raises(spec.CannotDraw) as e:
        class L: name, description, no = "Storage", "", 1
        spec.build("/nonexistent", None, L, dict(family="storage", fields={}, size=None, questions=[]), {"size": "standard size"}, 1)
    assert "is not a size" in str(e.value)
