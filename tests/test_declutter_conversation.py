"""Issue #132, screen 5: Client conversation with very few words, one-verb buttons, help behind "?" and empty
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
OLD = ("Products in this order", "Save photo</button>", "<div class=\"sub small\">Photographs come from Odoo", "Remake exactly", "needs your answer", 
       ">Answer</button>", "Press Draw previews", "Draw previews</button>", "Type a change for the chosen product",
       "Not checked yet", "open it in the viewer and mark it ready", "View full size", "Download PDF", "Ask for a change to this drawing",
       "Use a bridge drawing (made outside the engine)", "It is checked by hand instead", "left to answer", "Nothing here reaches the client",
       "This is the client's folder number", "Issue gives each drawing", "Not included, because", "and kept on it",
       "<div class=\"sub small\">The client's answer on each", "Answer to the client (needed")


def page():
    h = c.get(A + "/work").text
    for w in OLD:
        assert w not in h, w
    return h


def test_conversation_words_and_cases():
    c.post("/login/dev/2")
    c.get(A)
    # old data and empty values: nothing drawn, no salesperson, no job order, questions open
    with db.Session() as s:
        o = s.query(db.Order).one(); o.salesperson = ""; o.job_order = ""
        s.commit()
    h = page()
    assert '<div class="label">Products</div>' in h and "To answer</span>" in h and 'value="typed">Send</button>' in h
    assert "No drawings yet" in h and " to answer</div>" in h and "Salesperson not given" in h
    assert 'aria-label="About photos"' in h
    # every question answered and a preview on each product; Product 1 issued and approved (locked); an AI change waiting on Product 2
    with db.Session() as s:
        o = s.query(db.Order).one()
        ls = {l.no: l for l in s.query(db.OrderLine).filter_by(order_id=o.id)}
        for l in ls.values():
            for q in l.questions:
                if not q.answer:
                    q.answer, q.answered_by, q.answered_at = "x", "test", db.now()
            if l.drawing is None:
                l.drawing = db.Drawing(status="preview", engine_version="v11", spec={}, files={})
        r = db.Revision(line_id=ls[1].id, number="Encore-Nov-2026-09-01", rev="A", engine_version="v11", spec={"model": None}, files={})
        s.add(r); s.flush()
        ls[1].drawing.spec, ls[1].drawing.made_at = {"model": None}, r.issued_at
        s.add(db.Approval(order_id=o.id, revision_id=r.id, outcome="approved", name="Mr Singh", how="email"))
        s.add(db.AiTurn(line_id=ls[2].id, typed="1500", kind="change", status="trial"))
        s.commit()
    h = page()
    assert "No drawings yet" not in h and "Issued Rev A" in h and "Preview, not issued" in h
    assert ">Redraw</button>" in h and 'class="tag ask">Your review</span>' in h and "<b>Open</b></a> · " in h
    assert "<summary>Change</summary>" in h and "Encore-Nov-2026-09-01 Rev A" in h
