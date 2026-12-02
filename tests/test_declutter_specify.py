"""Issue #132, screen 4: Fill in product details with very few words, one-verb buttons, help behind "?" and empty
sections hidden. Covers the four standing cases: old data, an AI change waiting, an approved (locked) drawing and empty values."""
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
OLD = ("Fill what's missing", "Desk rules", "The draft is built from Odoo", "Nothing is missing.", "Area on drawing",
       "Save areas", "+ Add area", "<div class=\"sub small\">Left blank", "what the desk understood", "No description on the quotation line",
       "Needs the hand check", "Summary to build", "Skip for now", "Open drawing in viewer", "Draw the preview &rarr;",
       "Engine template:", "From the quotation line", "Frame read as", "specified</div>", "· Fill in product details</div>")


def page(no):
    h = c.get("%s/specify/%d" % (A, no)).text
    for w in OLD:
        assert w not in h, w
    return h


def test_specify_words_and_cases():
    c.post("/login/dev/2")
    c.get(A)
    # old data and empty values: no description, no areas, no salesperson, questions still open
    with db.Session() as s:
        o = s.query(db.Order).one(); o.salesperson = ""
        ls = {l.no: l for l in s.query(db.OrderLine).filter_by(order_id=o.id)}
        ls[1].description = ""
        s.commit()
    h = page(1)
    assert "Step 2 of 8</div>" in h and " done</div>" in h and "Quotation line" in h
    assert ">Questions</div>" in h and " to answer</span>" in h
    assert ">Area</span>" in h and 'aria-label="About areas"' in h and ">Save</button>" in h and "+ Add</button>" in h
    assert 'id="described"' not in h                                            # empty description: box hidden
    # every question answered and a preview drawn, an AI change waiting on Product 2, Product 1 approved (locked)
    with db.Session() as s:
        o = s.query(db.Order).one()
        ls = {l.no: l for l in s.query(db.OrderLine).filter_by(order_id=o.id)}
        for l in ls.values():
            for q in l.questions:
                q.answer = q.answer or ("L1200 D450 H750" if q.key in ("size", "unit") else "x")   # a size answer must be a size
            if l.drawing is None:
                l.drawing = db.Drawing(status="preview", engine_version="v11", spec={}, files={})
        r = db.Revision(line_id=ls[1].id, number="Encore-Nov-2026-09-01", rev="A", engine_version="v11", spec={"model": None}, files={})
        s.add(r); s.flush()
        ls[1].drawing.spec, ls[1].drawing.made_at = {"model": None}, r.issued_at
        s.add(db.Approval(order_id=o.id, revision_id=r.id, outcome="approved", name="Mr Singh", how="email"))
        s.add(db.AiTurn(line_id=ls[2].id, typed="1500", kind="change", status="trial"))
        s.commit()
    h = page(2)
    assert "All answered" in h and 'aria-label="Open the drawing">Open</a>' in h
    h = page(1)
    assert "All answered" in h and ">Save</button>" not in h                     # issued and approved: areas are not saved again
