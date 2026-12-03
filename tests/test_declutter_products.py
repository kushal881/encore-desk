"""Issue #132, screen 3: Products and drawings with very few words, one-verb buttons, help behind "?" and empty filter
chips hidden. Covers the four standing cases: old data, an AI change waiting, an approved (locked) drawing and empty values."""
import os, sys, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from fastapi.testclient import TestClient
from desk.app import app
from desk import db

c = TestClient(app)
A = "/orders/Q-2026-10-444"
OLD = ("Open in Fill in product details", "Open first for review", "to client</button>", "name, number, area")


def chip(h, k):
    return 'data-f="%s"' % k in h


def test_products_tab_words_and_cases():
    c.post("/login/dev/2")
    # old data and empty values: nothing drawn, no areas, no salesperson -> only the chips that have products
    c.get(A)
    with db.Session() as s:
        o = s.query(db.Order).one(); o.salesperson = ""; s.commit()
    h = c.get(A + "/products").text
    for w in OLD:
        assert w not in h, w
    assert "Search 3 products" in h and ">Issue 0</button>" in h and ">Review</a>" in h and 'aria-label="About issuing"' in h
    assert chip(h, "all") and not chip(h, "ai") and not chip(h, "bridge") and not chip(h, "ready") and not chip(h, "nodrawing")
    assert ">Fill in</a>" in h                                                   # open questions beside the product
    # an AI change waiting and an approved (locked) product
    with db.Session() as s:
        o = s.query(db.Order).one()
        ls = {l.no: l for l in s.query(db.OrderLine).filter_by(order_id=o.id)}
        for l in ls.values():
            for q in l.questions:
                q.answer = q.answer or "x"
            if l.drawing is None:
                l.drawing = db.Drawing(status="preview", engine_version="v11", spec={}, files={})
        r = db.Revision(line_id=ls[1].id, number="Encore-Nov-2026-09-01", rev="A", engine_version="v11", spec={"model": None}, files={})
        s.add(r); s.flush()
        ls[1].drawing.spec, ls[1].drawing.made_at = {"model": None}, r.issued_at
        s.add(db.Approval(order_id=o.id, revision_id=r.id, outcome="approved", name="Mr Singh", how="email"))
        s.add(db.AiTurn(line_id=ls[2].id, typed="1500", kind="change", status="trial"))
        s.commit()
    h = c.get(A + "/products").text
    for w in OLD:
        assert w not in h, w
    assert chip(h, "review") and not chip(h, "ai") and ">Approved<" in h and "AI change waiting" in h   # v5 N01: counted under To check
    assert 'class="pick" value="1"' not in h                                    # approved: shown, never ticked
