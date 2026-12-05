"""Order page tab names (issue #126), now the v5 quotation header (N11, desk #194): same addresses under the v5 tabs
(Files, Drawings with its sub-tabs, Client approval, Order and payments, Production, Project details and actions). Checked
on an old order, with an AI change still waiting, on an approved order, and with empty counts."""
import os, sys, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from fastapi.testclient import TestClient
from desk.app import app, GUIDE_STEPS
from desk import db

REF = "Q-2026-10-444"
A = "/orders/" + REF
c = TestClient(app)
c.post("/login/dev/1")

NEW = [("", "Project details and actions"), ("/files", "Files"), ("/products", "Drawings"), ("/review", "Client approval"),   # v5 N12: the Client approval tab opens its own page (/work stays)
       ("/payments", "Order and payments"), ("/production", "Production"), ("/changes", "Odoo quotation")]
SUB = [("/products", "Products"), ("/product", "Product"), ("/issue", "Send to client")]       # v5 N18: one Product sub-tab
OLD = [">Overview<", "Products · ", ">Specify<", "Questions and changes", "Issue and approval", ">Quotation changes",
       "Order summary", "Products and drawings", "Client conversation"]


def nav(html):
    """The whole quotation header: tabs, the step bar and, on a Drawings page, its sub-tabs."""
    return html.split('aria-label="This order"', 1)[1].split("<style>", 1)[0]


def check_tabs(ref=REF):
    n = nav(c.get("/orders/" + ref).text)
    for path, name in NEW:
        assert 'href="/orders/%s%s"' % (ref, path) in n and name in n, name   # same address, new name
    for old in OLD:
        assert old not in n, old
    d = nav(c.get("/orders/%s/products" % ref).text)
    for path, name in SUB:
        assert 'href="/orders/%s%s"' % (ref, path) in d and ">%s<" % name in d, name
    return n


def _order(s):
    return s.query(db.Order).filter_by(source_ref=REF).one()


def test_old_order_and_empty_counts():
    """An order made by an earlier desk, nothing drawn, no counts: new names, no count badges, no leftover old words."""
    c.get(A)
    n = check_tabs()
    assert 'class="count"' not in n
    assert GUIDE_STEPS[0] == "Client conversation" and "Questions" not in GUIDE_STEPS
    assert 'aria-current="step"><span class="dot">2</span>Draw' in n                 # the 7-step bar: in design = Draw


def test_page_titles():
    TITLES = [("/products", "Products and drawings"), ("/work", "Client conversation"), ("/issue", "Send to client"),
              ("/changes", "Odoo quotation changes")]                          # page titles unchanged until each screen is rebuilt
    for path, name in TITLES:
        assert "<title>%s · %s" % (name, REF) in c.get(A + path).text, name
    v = c.get(A + "/specify/1").text
    assert "<title>Fill in product details: Product 1 · %s" % REF in v and "Step 2 of 8</div>" in v
    assert '<h1 style="margin:0;font-size:22px">Odoo quotation changes</h1>' in c.get(A + "/changes").text


def test_ai_change_waiting_keeps_names():
    """A change proposed by the AI, Accept / Undo not pressed: the tabs read the same."""
    with db.Session() as s:
        l = s.query(db.OrderLine).filter_by(order_id=_order(s).id).order_by(db.OrderLine.no).first()
        s.add(db.AiTurn(line_id=l.id, typed="two shelves", kind="change", said="Two shelves", values={"model.shelves": 2}, status="trial"))
        s.commit()
    check_tabs()


def test_count_badges_kept():
    """The client-request and quotation-change counts still show next to the new names."""
    import desk.app as appmod
    o = appmod.load(REF)
    o.client_open, o.quote_open = 2, 3
    h = appmod.T.get_template("_ordernav.html").render(o=o, tab="work", has_layout=lambda o: False)
    assert 'Client approval <span class="count" title="The client asked for changes">2</span>' in h
    assert 'Drawings <span class="count" title="The Odoo quotation changed">3</span>' in h and "Open Odoo quotation changes" in h
    h = appmod.T.get_template("_ordernav.html").render(o=o, tab="products", has_layout=lambda o: False)
    assert 'Odoo quotation changes <span class="count">3</span>' in h


def test_approved_order_keeps_names():
    """An approved, released order: same tab names, nothing else changes."""
    with db.Session() as s:
        o = _order(s)
        s.add(db.Step(order_id=o.id, kind="approved", note="test", by="test"))
        s.add(db.Step(order_id=o.id, kind="released", note="test", by="test")); s.commit()
    check_tabs()


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
