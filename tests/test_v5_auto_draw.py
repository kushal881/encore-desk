"""Kushal 8-Dec-2026 (fewer steps): products with nothing left to ask are drawn by themselves in the background when the quotation
arrives, and a product is drawn by itself when its last open question is answered. Never redraws a drawn, issued or AI-built
product. Off on the test database unless DESK_AUTO_DRAW=1 (on by default on the server). Needs ENGINES_DIR."""
import os, sys, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from fastapi.testclient import TestClient
import desk.app as appmod
from desk.app import app
from desk import db, engines

c = TestClient(app)
REF = "Q-2026-10-444"
A = "/orders/" + REF


def test_auto_draw(monkeypatch):
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    calls = []
    monkeypatch.setenv("DESK_AUTO_DRAW", "1")
    real = appmod.auto_draw
    monkeypatch.setattr(appmod, "auto_draw", lambda ref, only=None, wait=False: calls.append((ref, only)))
    c.post("/login/dev/1"); c.get(A)                                   # the quotation arrives
    assert calls == [(REF, None)]
    o = appmod.load(REF)
    assert all(l.drawing is None for l in o.lines) and any(l.open_count for l in o.lines)
    real(REF, wait=True)                                               # nothing left to ask on some products: drawn; others wait
    o = appmod.load(REF)
    drawn = {l.no for l in o.lines if l.drawing is not None}
    assert drawn == {l.no for l in o.lines if not l.open_count}, drawn
    # answering the last open question of an undrawn product draws it
    l = next(x for x in o.lines if x.open_count and x.drawing is None)
    calls.clear()
    qs = [q for q in l.questions if not q.answer]
    vals = dict(note="Black bracket", size="L1200 D450 H750", shelves="1", hinge="Right")
    for q in qs:
        c.post("%s/answer/%d" % (A, q.id), data={"value": vals.get(q.key, "1")})
    assert calls and calls[-1] == (REF, {l.no})
    real(REF, only={l.no}, wait=True)
    assert next(x for x in appmod.load(REF).lines if x.no == l.no).drawing is not None
    # already drawn: never drawn again
    before = {x.no: x.drawing.made_at for x in appmod.load(REF).lines if x.drawing}
    real(REF, wait=True)
    assert {x.no: x.drawing.made_at for x in appmod.load(REF).lines if x.drawing}.items() >= before.items()
    # off: nothing happens
    monkeypatch.setenv("DESK_AUTO_DRAW", "0")
    assert not appmod.auto_draw_on()
