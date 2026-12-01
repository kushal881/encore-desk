"""Issue #132, screen 7: Odoo quotation changes with very few words, one-verb buttons, help behind "?" and empty
cards hidden. Covers the four standing cases: old data, an AI change waiting, an approved (locked) drawing and empty values."""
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
OLD = ("Check Odoo now</button>", "Drawings and quotation must match", "Add &amp; specify the new product</button>",
       "Remove from the drawings</button>", "Archive the preview</button>", "Mark cancelled &amp; reissue</button>",
       "Use the new values</button>", "Regenerate, same revision</button>", "Redraw for a new revision</button>",
       "Drawing &rarr; Sales", "Nothing: every product on the desk", "How a cancelled drawing looks", "Stamp carries the date",
       "Nothing yet.", "The quotation changed in Odoo", "until drawings and quotation match", "Open Odoo quotation changes</a>")


def page(path="/changes"):
    h = c.get(A + path).text
    for w in OLD:
        assert w not in h, w
    return h


def test_changes_words_and_cases():
    c.post("/login/dev/2")
    c.get(A)
    # old data and empty values: no saved Odoo version, no changes, no history, no salesperson
    with db.Session() as s:
        o = s.query(db.Order).one(); o.salesperson = ""
        s.commit()
    h = page()
    assert 'aria-label="Check Odoo now">Check</button>' in h and "No changes" in h and "Changes inbox · 0 to handle" in h
    assert 'aria-label="About cancelled drawings"' in h and "Quotation needs update" not in h and "first read" in h     # the history always has the first Odoo read
    # Product 1 issued and approved (locked); an AI change waiting on Product 2; open quotation changes on both
    with db.Session() as s:
        o = s.query(db.Order).one()
        ls = {l.no: l for l in s.query(db.OrderLine).filter_by(order_id=o.id)}
        for l in ls.values():
            if l.drawing is None:
                l.drawing = db.Drawing(status="preview", engine_version="v11", spec={}, files={})
        r = db.Revision(line_id=ls[1].id, number="Encore-Nov-2026-09-01", rev="A", engine_version="v11", spec={"model": None}, files={})
        s.add(r); s.flush()
        ls[1].drawing.spec, ls[1].drawing.made_at = {"model": None}, r.issued_at
        s.add(db.Approval(order_id=o.id, revision_id=r.id, outcome="approved", name="Mr Singh", how="email"))
        s.add(db.AiTurn(line_id=ls[2].id, typed="1500", kind="change", status="trial"))
        s.add(db.QuoteChange(order_id=o.id, version=2, kind="qty", line_no=2, name=ls[2].name, before={"qty": 1}, after={"qty": 2}, stage="drawn"))
        s.add(db.QuoteChange(order_id=o.id, version=2, kind="dropped", line_no=1, name=ls[1].name, before={"qty": 1}, after={}, stage="approved"))
        s.commit()
    h = page()
    assert "Changes inbox · 2 to handle" in h and "Issue and production are locked</b> until these changes are handled" in h
    assert 'aria-label="Regenerate, same revision">Redraw</button>' in h
    assert 'aria-label="Mark cancelled and reissue">Cancel</button>' in h or "Ask admin permission" in h
    h = page("")                                                                    # the banner on the other tabs
    assert "Odoo quotation: 2 changes to handle." in h and 'aria-label="Open Odoo quotation changes">Open</a>' in h
