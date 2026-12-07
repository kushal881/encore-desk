"""v5 N29 (Kushal 5-Dec-2026): the Layout step comes before the product drawings go to the client, as a warning only (Kushal 06-Dec-2026). Covers: an old order
with no layout (tab shown, Send page asks, sending is not blocked), "No layout needed" and its undo, a layout not approved
by the client (warned, still sent), an approved layout (no banner), and an empty value (no_layout empty = not marked).
Needs no engines."""
import os, sys, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from fastapi.testclient import TestClient
from desk.app import app
from desk import db, layout

c = TestClient(app)
A = "/orders/Q-2026-10-444"


def order():
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref="Q-2026-10-444").one()
        s.expunge(o)
        return o


def test_layout_before_drawings():
    c.post("/login/dev/2")
    c.get(A)
    assert '>Layout</a>' in c.get(A + "/products").text                         # the tab is always there
    h = c.get(A + "/layout").text
    assert "1. Floor plan" in h and "No layout needed</button>" in h
    assert layout.gate(order()) == "missing"
    s = c.get(A + "/issue").text
    assert 'id="layoutgate"' in s and "Layout: not made yet." in s
    # No layout needed, then undo
    assert c.post(A + "/layout/none", follow_redirects=False).status_code == 303
    assert layout.gate(order()) == "none" and 'id="layoutgate"' not in c.get(A + "/issue").text
    assert "No layout needed · " in c.get(A + "/layout").text
    c.post(A + "/layout/none", data={"undo": "1"})
    assert layout.gate(order()) == "missing"
    # a layout not approved by the client: new drawings wait
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref="Q-2026-10-444").one()
        s.add(db.Layout(order_id=o.id, status="approval", by="test")); s.commit()
    assert layout.gate(order()) == "open"
    s = c.get(A + "/issue").text
    assert "Layout: not approved by the client yet." in s and "You can still send." in s
    r = c.post(A + "/send", data={"to": "x@example.com", "subject": "s", "body": "b", "nos": "1"}, follow_redirects=False)
    assert "layout" not in r.headers.get("location", "").lower()           # Kushal 06-Dec-2026: a warning only, never a stop
    # approved by the client: no banner
    with db.Session() as s:
        lay = s.query(db.Layout).one(); lay.status, lay.client_ok = "approved", "Mr Singh"; s.commit()
    assert layout.gate(order()) == "approved" and 'id="layoutgate"' not in c.get(A + "/issue").text


def test_layout_rules_on_standards():
    c.post("/logout"); c.post("/login/dev/1")                                   # Kushal, administrator
    h = c.get("/standards").text
    assert "Layout rules" in h and "Back to back: 1500" in h and "Every seat reaches an exit" in h
    with db.Session() as s:
        r = {x.key: x for x in s.query(db.Standard).filter_by(kind="rule")}
        assert r["rule_b2b"].confirmed and r["rule_dead_end"].confirmed and "rule_seat_run" not in r   # answered 06-Dec: kept / dropped
        assert "only when the client asks" in r["rule_wheelchair"].item.lower() and "1200 between table edges" in r["rule_cafe"].item
        n = len(r)
    c.get("/standards")
    with db.Session() as s:
        assert s.query(db.Standard).filter_by(kind="rule").count() == n             # seeded once, never twice
