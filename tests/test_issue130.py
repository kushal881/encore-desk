"""Issue #130: each question is shown beside the product it is about.
Specify and the Products tab: the product's line text and picture (drawing, sketch or Odoo photo) and its questions in one block;
the Client conversation keeps the full list with the product line and a small picture above each question. Answering returns
to the same product. Option buttons send "value", the text box sends "typed": both record. Also: old data, an AI change
waiting, an approved (locked) drawing, an empty value. The sample order is written for this test only and removed after."""
import os, sys, tempfile, json, re
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from fastapi.testclient import TestClient
from desk.app import app, load
from desk import db, qbeside
from desk.sources import sample

REF = "TEST-130"
A = "/orders/" + REF
LINES = [
    ("Storage ESP 01", "Hardware: Lock, Soft Close Hinges"),                         # size (typed) + shelves (buttons)
    ("Storage ESP 02", "Size: L900 D450 H750mm\nDrawers only"),                       # drawers (buttons)
    ("Storage ESP 05", "Size: L1200 D450 H750mm\nHardware: Lock, Soft Close Hinges"), # shelves
    ("Storage ESP 06", "Size: L1200 D450 H750mm\nHardware: Lock, Soft Close Hinges"), # shelves
    ("Storage ESP 07", "Size: L1200 D450 H750mm\nHardware: Lock, Soft Close Hinges"), # shelves
]
c = TestClient(app)


@pytest.fixture(autouse=True, scope="module")
def order():
    path = os.path.join(sample.HERE, REF + ".json")
    json.dump(dict(source="sample", ref=REF, job_order="", date="2026-12-01", salesperson="Anchal Dawar",
                   client=dict(name="Test 130", contact="Mr Test"), delivery=["Gurugram"],
                   lines=[dict(no=i + 1, qty=1, unit="PCS", name=n, description=d) for i, (n, d) in enumerate(LINES)]),
              open(path, "w", encoding="utf-8"))
    c.post("/login/dev/1")
    c.get(A)
    try:
        yield
    finally:
        os.remove(path)


def _q(no, key):
    with db.Session() as s:
        lid = s.query(db.OrderLine).filter_by(no=no).one().id
        return s.query(db.Question).filter_by(line_id=lid, key=key).first()


def _line_id(no):
    with db.Session() as s:
        return s.query(db.OrderLine).filter_by(no=no).one().id


def _block(h, start, *ends):
    """The HTML from the element with id=start up to the first of the end markers that follows it."""
    i = h.index('id="%s"' % start)
    return h[i:min(h.index(e, i) for e in ends if e in h[i:])]


ROW_END = ('<div class="prow"', "</details>")


# ---- where the questions are shown --------------------------------------------------------------------------------------------

def test_specify_questions_beside_the_product():
    h = c.get(A + "/specify/1").text
    b = _block(h, "product-1", "</section>")
    q1, q2 = _q(1, "size"), _q(1, "shelves")
    assert "Product 1 · Storage ESP 01" in b and "From the quotation line" in b             # the line
    assert "No drawing yet" in b                                                          # a product with no drawing yet
    assert 'action="/orders/%s/answer/%d"' % (REF, q1.id) in b and 'action="/orders/%s/answer/%d"' % (REF, q2.id) in b
    assert q2.text in b and 'name="value" value="1"' in b and 'name="typed"' in b and 'name="back" value="specify"' in b
    assert b.index("No drawing yet") < b.index(q1.text)                                    # picture first, questions after it
    assert h.count('name="typed"') == 2                                                    # what is asked did not change


def test_products_tab_questions_beside_the_product():
    h = c.get(A + "/products").text
    assert 'id="product-2"' in h                                                          # the row: where an answer comes back to
    b = _block(h, "pq2", *ROW_END)
    q = _q(2, "drawers")
    assert "Product 2 · Storage ESP 02" in b and "No drawing yet" in b and q.text in b
    assert h.index('id="product-2"') < h.index('id="pq2"') < h.index('id="product-3"')    # directly under its own row
    # the list sits inside the issue form, and a browser drops a form inside a form: the answer forms come after it
    assert 'name="value" value="3" form="af%d"' % q.id in b and 'name="typed" form="af%d"' % q.id in b and "<form" not in b
    pform_end = h.index("</form>", h.index('id="pform"'))
    i = h.index('id="af%d"' % q.id)
    f = h[h.rindex("<form", 0, i):h.index("</form>", i)]
    assert i > pform_end and 'action="/orders/%s/answer/%d"' % (REF, q.id) in f and 'name="back" value="products"' in f


def test_conversation_shows_product_and_picture_above_each_question():
    h = c.get(A + "/work").text
    q = _q(2, "drawers")
    b = _block(h, "q%d" % q.id, "</form>")
    assert "Product 2.</b> Storage ESP 02" in b and "No drawing yet" in b and q.text in b
    assert b.index("Storage ESP 02") < b.index(q.text)
    assert 'name="back" value="work"' in b and 'name="value" value="3"' in b and 'name="typed"' in b
    assert ' required' not in b                                                           # the text box no longer blocks the buttons
    assert 'id="todo"' in h


# ---- answering --------------------------------------------------------------------------------------------------------------

def test_option_button_records_and_returns_to_the_product():
    q = _q(2, "drawers")
    r = c.post("%s/answer/%d" % (A, q.id), data={"value": "3", "typed": "", "back": "specify"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == A + "/specify/2#product-2"
    assert _q(2, "drawers").answer == "3"


def test_typed_answer_records_and_returns_to_the_product():
    q = _q(1, "size")
    r = c.post("%s/answer/%d" % (A, q.id), data={"value": "", "typed": " L1200 D450 H750 ", "back": "products"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == A + "/products#product-1"
    assert _q(1, "size").answer == "L1200 D450 H750"
    q = _q(1, "shelves")
    r = c.post("%s/answer/%d" % (A, q.id), data={"typed": "2", "back": "work"}, follow_redirects=False)
    assert r.headers["location"] == A + "/work#q%d" % q.id and _q(1, "shelves").answer == "2"
    assert 'id="product-1"' in c.get(A + "/products").text and 'id="pq1"' not in c.get(A + "/products").text   # nothing open: no block


def test_send_and_enter_use_the_typed_answer():
    """Send, or Enter in the box, sends via=typed with the box; the browser also sends the first option's value then."""
    q = _q(4, "shelves")
    r = c.post("%s/answer/%d" % (A, q.id), data={"value": "0", "typed": "1", "via": "typed", "back": "specify"}, follow_redirects=False)
    assert r.headers["location"] == A + "/specify/4#product-4" and _q(4, "shelves").answer == "1"
    h = c.get(A + "/work").text
    assert h.count('name="via" value="typed" tabindex="-1"') == h.count('name="typed"') > 0    # first button of every answer form


def test_back_is_never_another_address():
    assert qbeside.back_to(REF, "https://elsewhere.example", 3, 9) == A + "/work#q9"


def test_empty_value_records_nothing():
    q = _q(3, "shelves")
    r = c.post("%s/answer/%d" % (A, q.id), data={"value": "  ", "typed": "", "back": "specify"}, follow_redirects=False)
    assert r.status_code == 400 and _q(3, "shelves").answer == ""


# ---- pictures, and the four standing cases ----------------------------------------------------------------------------------

def test_picture_order_drawing_sketch_photo():
    class L: pass
    l = L(); l.drawing = None; l.last_rev = None; l.issued_current = False; l.photo = 5; l.photo_v = 2
    assert qbeside.picture(l)["src"] == "/photos/5?v=2"
    class R: id, name = 7, "site sketch.jpg"
    assert qbeside.picture(l, [R()])["kind"] == "sketch"
    l.photo = None
    assert qbeside.picture(l) is None


def test_sketch_shown_when_no_drawing():
    thumb = os.path.join(os.environ["FILES_DIR"], "s.png")
    open(thumb, "wb").write(b"\x89PNG")
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref=REF).one()
        s.add(db.Reference(order_id=o.id, line_no=4, name="site sketch.jpg", kind="image", path=thumb, thumb=thumb, by="Kushal Singhal"))
        s.commit()
        rid = s.query(db.Reference).filter_by(line_no=4).one().id
    b = _block(c.get(A + "/specify/4").text, "product-4", "</section>")
    assert "/references/%d/thumb" % rid in b and "Sketch: site sketch.jpg" in b


def test_old_data_bare_drawing_and_question_without_options():
    with db.Session() as s:
        line = s.query(db.OrderLine).filter_by(no=3).one()
        line.drawing = db.Drawing(status="preview", spec={}, files={})
        s.flush()                                                                         # an earlier desk's preview: no spec, no files
        q = s.query(db.Question).filter_by(line_id=line.id, key="shelves").one()
        q.options = None                                                                  # an earlier desk's row: no options kept
        s.commit()
        did = line.drawing.id
    for page in ("/specify/3", "/products", "/work"):
        r = c.get(A + page)
        assert r.status_code == 200, page
        assert "/drawings/%d/png?v=" % did in r.text, page
        assert _q(3, "shelves").text in r.text, page
    b = _block(c.get(A + "/specify/3").text, "product-3", "</section>")
    assert "Preview drawing" in b and _q(3, "shelves").text in b


def test_ai_change_waiting_is_left_alone():
    lid = _line_id(3)
    with db.Session() as s:
        s.add(db.AiTurn(line_id=lid, typed="three shelves", kind="change", said="Shelves 2 -> 3", values={"model.shelves": 3}, status="trial", spec={}))
        s.commit()
    assert load(REF).lines[2].ai_waiting
    h = c.get(A + "/products").text
    assert 'id="pq3"' in h and "AI change waiting" in h
    q = _q(3, "shelves")
    r = c.post("%s/answer/%d" % (A, q.id), data={"value": "1", "back": "products"}, follow_redirects=False)
    assert r.headers["location"] == A + "/products#product-3" and _q(3, "shelves").answer == "1"
    with db.Session() as s:
        assert s.query(db.AiTurn).filter_by(line_id=lid).one().status == "trial"            # Accept / Undo still waiting


def test_approved_locked_drawing_shows_its_issued_drawing():
    with db.Session() as s:
        line = s.query(db.OrderLine).filter_by(no=5).one()
        o = s.get(db.Order, line.order_id)
        r = db.Revision(line_id=line.id, number="Encore-Dec-2026-00-05", rev="A", engine_version="v1", spec={"model": {"type": "cabinet"}},
                        files={}, issued_by="Kushal Singhal")
        s.add(r); s.flush()
        s.add(db.Approval(order_id=o.id, revision_id=r.id, outcome="approved", name="Mr Test", how="email"))
        s.commit()
        rid, before = r.id, json.dumps(r.spec, sort_keys=True)
    h = c.get(A + "/products").text
    assert re.search(r'id="product-5".*?Approved', h, re.S)
    b = _block(h, "pq5", *ROW_END)
    assert "/revisions/%d/png" % rid in b and "Issued drawing, Rev A" in b
    assert "/revisions/%d/png" % rid in _block(c.get(A + "/specify/5").text, "product-5", "</section>")
    q = _q(5, "shelves")
    c.post("%s/answer/%d" % (A, q.id), data={"value": "1", "back": "specify"})
    with db.Session() as s:
        assert json.dumps(s.get(db.Revision, rid).spec, sort_keys=True) == before          # the issued drawing never changes
