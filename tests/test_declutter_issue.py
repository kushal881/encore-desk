"""Issue #132, screen 6: Issue drawings with very few words, one-verb buttons, help behind "?" and empty lines
hidden. Covers the four standing cases: old data, an AI change waiting, an approved (locked) drawing and empty values."""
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
OLD = ("Issue, client approval and production", "Issue the drawings picked</button>", "not checked in the viewer",
       "Specify the products and draw the previews first", "Not ready yet:", "is made in serial order", "Send email</button>",
       "Until the client portal is ready", "Portal access for this order", "Only these emails will be able",
       "Send a test sign-in code</button>", "Give access to another email", "Invitations are sent once", "Nobody yet.",
       ">After issue.<", "Release and production drawings on the project page</a>", "Attach approval (mail",
       "Note (the change asked", "These people can approve (otherwise", "for example 06")


def page():
    h = c.get(A + "/issue").text
    for w in OLD:
        assert w not in h, w
    return h


def test_issue_words_and_cases():
    c.post("/login/dev/2")
    c.get(A)
    # old data and empty values: nothing drawn yet, no salesperson, nobody on the access list
    with db.Session() as s:
        o = s.query(db.Order).one(); o.salesperson = ""
        s.commit()
    h = page()
    assert "Steps 5 – 7</div>" in h and ("Nothing ready yet" in h or "Not ready:" in h)
    assert ">Portal access</span>" in h and 'aria-label="About portal access"' in h and 'aria-label="About client approval"' in h
    assert ">Add email</label>" in h and ">Open</a>" in h and "Email to client" not in h       # no email before issue
    # Product 1 issued and approved (locked); an AI change waiting on Product 2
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
    assert "Sent before (1)" in h and "issued and approved" in h and "Approved by Mr Singh" in h
    assert "Email to client</span>" in h and 'aria-label="Send to client">Send</button>' in h and "Issued, not emailed yet" in h and "> Can approve</label>" in h
