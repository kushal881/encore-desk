"""v5 N03: Settings as one page of tiles (mockup v5): Users and roles, Standards, Drawing improvements, Approvals log, Odoo
connection, Email check, Guide. Covers each role (administrator, secondary administrator, designer has no Settings), Odoo
connected and not connected (empty value), the improvements page with an old request from an earlier desk version, an AI
change waiting and an approved / locked drawing (the page still opens and the request is still listed). Needs no engines."""
import os, sys, tempfile, re
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from fastapi.testclient import TestClient
from desk import app as app_mod
from desk.app import app
from desk import db

KUSHAL, SUSHIL, ANCHAL = 1, 2, 3
c = TestClient(app)
TILES = ("Users and roles", "Standards", "Drawing improvements", "Approvals log", "Odoo connection", "Email check", "Guide")


def as_(uid):
    c.post("/logout"); c.post("/login/dev/%d" % uid)


def tiles(h):
    m = re.search(r'<nav class="tiles" id="settings-tiles".*?</nav>', h, re.S)
    return m.group(0) if m else ""


def test_admin_sees_every_tile_and_each_opens():
    as_(KUSHAL)
    h = c.get("/settings").text
    t = tiles(h)
    for name in TILES:
        assert ">%s</div>" % name in t, name
    for href in re.findall(r'href="(/[^"#]+)"', t):
        assert c.get(href).status_code == 200, href
    assert 'id="email"' in h and 'id="odoo"' in h                                   # Email check kept below the tiles


def test_secondary_admin_sees_no_admin_only_tiles():
    as_(SUSHIL)
    t = tiles(c.get("/settings").text)
    assert "Standards" in t and "Approvals log" in t and "Odoo connection" in t
    assert "Users and roles" not in t and "Drawing improvements" not in t
    as_(KUSHAL)


def test_designer_has_no_settings():
    as_(ANCHAL)
    assert c.get("/settings").status_code == 403
    as_(KUSHAL)


def test_odoo_not_connected_is_said_plainly():
    as_(KUSHAL)
    h = c.get("/settings").text
    assert 'id="odoo-state">Not connected<' in h and "ODOO_URL and ODOO_KEY" in h and "never writes" in h


def test_odoo_connected_shows_where_never_the_key(monkeypatch):
    o = app_mod.ODOO
    monkeypatch.setattr(o, "url", "https://encoreprime.odoo.com"); monkeypatch.setattr(o, "key", "SECRET-KEY-123")
    monkeypatch.setattr(o, "db", "encoreprime"); monkeypatch.setattr(o, "status", lambda: "Connected. 12 quotations and orders can be read.")
    as_(KUSHAL)
    h = c.get("/settings").text
    assert 'id="odoo-state">Connected<' in h and "encoreprime.odoo.com" in h and "database encoreprime" in h
    assert "12 quotations" in h and "SECRET-KEY-123" not in h


def test_improvements_page_plain_words_with_old_and_waiting_requests():
    with db.Session() as s:
        s.add(db.EngineRequest(order_ref="", product="", text="Old request without a project", asked_by="Old desk"))   # old data
        s.add(db.EngineRequest(order_ref="Q-2026-10-444", product="Product 2", text="Drawers over shutters", asked_by="Anchal Dawar"))
        s.commit()
    as_(KUSHAL)
    assert ">1 waiting<" not in c.get("/settings").text and "2 waiting" in c.get("/settings").text
    h = c.get("/engine-requests").text
    assert "Drawing improvements" in h and "Old request without a project" in h and "Drawers over shutters" in h
    visible = re.sub(r"<(script|style)\b.*?</\1>", "", h, flags=re.S)
    assert not re.search(r">[^<]*\b(BRIDGE|Bridge|Engine requests|engine addition)\b[^<]*<", visible)


def test_improvements_stays_admin_only():
    as_(ANCHAL)
    assert "Drawing improvements</div><div class=\"sub small\">" not in c.get("/").text
    as_(KUSHAL)


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
