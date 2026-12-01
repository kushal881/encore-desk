"""AI bridge drawings (issue #95, hard rule 2 as changed by Kushal on 30-Nov-2026): the engine draws whenever it can; where it
can't, or drew something other than what was asked, the AI asks first, then writes a "blocks" product file that the approved
engine draws (with its own checks). The bridge drawing files an engine request, runs the automatic checks and waits for the
hand check before issue. The AI is faked here (assistant._call); the drawings are made by the approved engines (ENGINES_DIR).

Covers: old data (#73 uploads, test_bridge), an AI change still waiting, an approved / locked drawing, empty answers, a request
the engine can do (no bridge), a mismatch reported and sent to the bridge, automatic checks that block, the designer / admin
hand-check rule, issue and the compare before Redraw on the engine."""
import os, sys, tempfile, json
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from fastapi.testclient import TestClient
from desk.app import app, load, _ready, _why_not_ready
from desk import db, engines, assistant, bridge

A = "/orders/Q-2026-10-444"
c = TestClient(app)
KUSHAL, ANCHAL = 1, 3                          # administrator; coordinator (may ask for a bridge, may tick only a change)
STATE = dict(plan=None, draw=None, compare=None, change=None)


def as_(uid):
    c.post("/logout"); c.post("/login/dev/%d" % uid)


def fake_call(system, user, schema=None):
    if schema is assistant.PLAN_SCHEMA:
        return STATE["plan"]
    if schema is assistant.DRAW_SCHEMA:
        return STATE["draw"]
    if schema is assistant.COMPARE_SCHEMA:
        return STATE["compare"]
    return STATE["change"]


@pytest.fixture(autouse=True)
def ai(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setattr(assistant, "_call", fake_call)


def line(no):
    return next(l for l in load("Q-2026-10-444").lines if l.no == no)


def job():
    with db.Session() as s:
        return s.query(db.BridgeJob).order_by(db.BridgeJob.id.desc()).first()


def setup_module():
    if not engines.ENGINES_DIR:
        return
    as_(KUSHAL); c.get(A)
    with db.Session() as s:
        qs = {q.key: q.id for q in s.query(db.Question)}
    for key, val in (("note", "Black bracket"), ("size", "L1200 D450 H750"), ("shelves", "1"), ("hinge", "Right")):
        c.post("%s/answer/%d" % (A, qs[key]), data={"value": val})
    c.post(A + "/draw")


def skip():
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")


def test_engine_can_do_it_no_bridge():
    """A change the engine draws as asked stays on the engine: no bridge line."""
    skip()
    STATE["change"] = dict(kind="change", said="Length 1200 -> 1300", answer="", changes=[dict(path="model.L", value="1300")])
    STATE["compare"] = dict(lines=[dict(marker=0, matches=True, asked="1300 long", drew="1300 long")])
    as_(ANCHAL)
    c.post(A + "/view/2/ai", data={"text": "make it 1300 long"})
    v = c.get(A + "/view/2").text
    assert "Bridge: ask AI to draw it" not in v and 'id="bridgebox"' not in v
    # an AI change still waiting: issue stays blocked
    assert not _ready(line(2)) and _why_not_ready(line(2)) == "Accept or Undo the change first"
    with db.Session() as s:
        tid = s.query(db.AiTurn).order_by(db.AiTurn.id.desc()).first().id
    c.post("%s/view/2/ai/%d/undo" % (A, tid))


def test_mismatch_reported_and_sent_to_bridge():
    skip()
    STATE["change"] = dict(kind="change", said="Shelves 1 -> 0", answer="", changes=[dict(path="model.shelves", value="0")])
    STATE["compare"] = dict(lines=[dict(marker=0, matches=False, asked="an open niche 450 wide", drew="no niche, the shutters cover the whole front")])
    c.post(A + "/view/2/ai", data={"text": "an open niche 450 wide on the left"})
    v = c.get(A + "/view/2").text
    assert "You asked an open niche 450 wide; the engine drew no niche, the shutters cover the whole front." in v
    assert "Bridge: ask AI to draw it" in v and 'id="bridgebox"' in v
    with db.Session() as s:
        tid = s.query(db.AiTurn).order_by(db.AiTurn.id.desc()).first().id
    c.post("%s/view/2/ai/%d/undo" % (A, tid))


def test_asks_first_then_draws_the_bridge():
    skip()
    STATE["plan"] = dict(questions=[dict(text="Niche width?", options=["400", "450"])], assumptions=["I'll keep the plinth at 100"], summary="An open niche in the cabinet")
    r = c.post(A + "/bridge/2/ai", data={"text": "an open niche 450 wide on the left"}, follow_redirects=False)
    assert r.status_code == 303
    j = job()
    assert j.status == "asking" and j.kind == "change"
    v = c.get(A + "/view/2").text
    assert "Niche width?" in v and "Go with your assumptions" in v and "I&#39;ll keep the plinth at 100" in v
    # unanswered questions block drawing; an empty answer keeps the question open
    assert c.post("%s/bridge/2/ai/%d/draw" % (A, j.id)).status_code == 400
    c.post("%s/bridge/2/ai/%d/answer" % (A, j.id), data={"k": "0", "value": "  "})
    assert job().status == "asking"
    c.post("%s/bridge/2/ai/%d/answer" % (A, j.id), data={"k": "0", "value": "450", "typed": ""})   # an option button (the typed box empty)
    assert job().status == "ready" and job().questions[0]["answer"] == "450"
    # draw: the AI edits the engine's own parts (base); the approved engine draws the blocks file
    base = engines.model_parts(line(2).drawing.spec["model"])
    shelf = next(b["name"] for b in base if b["name"].startswith("shelf"))
    STATE["draw"] = dict(said="Shelf taken out for the open niche", remove=[shelf], set=[], add=[], hardware=[dict(item="Shelf pin", qty=0)], sizes=[450])
    c.post("%s/bridge/2/ai/%d/draw" % (A, j.id))
    j = job()
    assert j.status == "drawn", j.error
    l = line(2)
    assert l.drawing.engine_version == bridge.BRIDGE and l.drawing.spec["model"]["type"] == "blocks"
    assert all(ch["ok"] for ch in j.auto), j.auto
    assert not any(b["name"] == shelf for b in l.drawing.spec["model"]["blocks"])
    with db.Session() as s:
        rq = s.get(db.EngineRequest, j.request_id)
        assert rq and "AI bridge drawing for Product 2" in rq.text and "Niche width? 450" in rq.text
    # not issued before the hand check; a coordinator may tick a change on an engine product
    assert not _ready(l) and "hand check" in _why_not_ready(l)
    v = c.get(A + "/view/2").text
    assert "AI bridge drawing" in v and "Automatic checks" in v and bridge.CHECK in v
    assert c.post(A + "/bridge/2/check", follow_redirects=False).status_code == 303
    assert _ready(line(2))
    # the chat panel says how to change it; the AI bridge revision is issued with the engine's sheet and number
    assert "Ask the AI to change it in the Bridge box" in c.get(A + "/view/2").text
    as_(KUSHAL)
    c.post(A + "/issue", data={"folder_no": "6", "nos": "2", "back": "issue"})
    with db.Session() as s:
        r = s.query(db.Revision).join(db.OrderLine).filter(db.OrderLine.no == 2).one()
        assert r.engine_version == bridge.BRIDGE and r.spec["model"]["type"] == "blocks" and r.spec["drawing"]["issued"]
        # the ITEM on the sheet stays the product number (Product 2), whatever the issue order (Kushal 30-Nov-2026)
        assert r.spec["item"]["serial"] == "02" and r.number.endswith("-01")
    # production copies: the engine's production set of the blocks file, every sheet with the BRIDGE band
    from desk import aibridge
    out = aibridge.production_files(r, "test/prod-bridge", "Production drawing")
    assert out and all(f["title"].endswith("(BRIDGE)") and os.path.exists(f["pdf"]) for f in out)
    # the order's bill of material reads the AI bridge drawing like any engine product (no "uploaded BOM" note)
    with db.Session() as s:                                         # the order released to production (the BOM is made then)
        o = s.query(db.Order).filter_by(source_ref="Q-2026-10-444").one()
        s.add(db.Step(order_id=o.id, kind="approved", note="test", by="Kushal Singhal"))
        s.add(db.Step(order_id=o.id, kind="released", note="test", by="Kushal Singhal")); s.commit()
    c.post(A + "/bom", data={"panel_saw": ""})
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref="Q-2026-10-444").one()
        assert not any("Bridge products are not in it" in m.text for m in o.messages)
        pf = s.query(db.ProductionFile).filter_by(order_id=o.id, kind="bom").one()
        assert not pf.error, pf.error


def test_automatic_checks_block_wrong_sizes():
    """A bridge drawing whose parts don't add up to the size on the sheet fails the automatic check: no tick, no issue."""
    skip()
    as_(KUSHAL)
    STATE["plan"] = dict(questions=[], assumptions=[], summary="A top extension")
    c.post(A + "/bridge/3/ai", data={"text": "extend the top 200 to the right"})
    j = job()
    assert j.status == "ready"
    base = engines.model_parts(line(3).drawing.spec["model"])
    x1 = max(b["box"][3] for b in base); z1 = max(b["box"][5] for b in base)
    STATE["draw"] = dict(said="Top extended", remove=[], set=[], add=[dict(name="top_extension", box=[x1, 0, z1 - 25, x1 + 200, 300, z1], mat="board")],
                         hardware=[], sizes=[200])
    c.post("%s/bridge/3/ai/%d/draw" % (A, j.id))
    j = job()
    assert j.status == "drawn" and not all(ch["ok"] for ch in j.auto)
    assert next(ch for ch in j.auto if ch["title"] == "Overall sizes add up")["ok"] is False
    l = line(3)
    assert not _ready(l) and "failed its automatic checks" in _why_not_ready(l)
    assert c.post(A + "/bridge/3/check").status_code == 400


def test_whole_new_product_needs_an_administrator_to_tick():
    skip()
    with db.Session() as s:                                         # the engine could not draw product 1
        d = s.query(db.OrderLine).filter_by(no=1).one().drawing
        d.status, d.error = "failed", "The engine cannot draw this product"
        s.commit()
    as_(ANCHAL)
    STATE["plan"] = dict(questions=[], assumptions=["Board 18 mm"], summary="A simple table")
    c.post(A + "/bridge/1/ai", data={"text": "a plain table 1200 x 600 x 750"})
    j = job()
    assert j.kind == "new" and j.status == "ready"
    STATE["draw"] = dict(said="Table", remove=[], set=[], hardware=[], sizes=[1200, 600, 750], add=[
        dict(name="top", box=[0, 0, 725, 1200, 600, 750], mat="board"),
        dict(name="side_L", box=[0, 0, 0, 18, 600, 725], mat="board"), dict(name="side_R", box=[1182, 0, 0, 1200, 600, 725], mat="board")])
    c.post("%s/bridge/1/ai/%d/draw" % (A, j.id))
    j = job()
    assert j.status == "drawn", j.error
    assert all(ch["ok"] for ch in j.auto), j.auto
    assert c.post(A + "/bridge/1/check").status_code == 403                  # a coordinator: no
    v = c.get(A + "/view/1").text
    assert "an administrator ticks a whole new product" in v
    as_(KUSHAL)
    assert c.post(A + "/bridge/1/check", follow_redirects=False).status_code == 303


def test_redraw_on_engine_shows_a_compare_first():
    skip()
    as_(KUSHAL)
    r = c.post(A + "/bridge/3/redraw")
    assert r.status_code == 200 and "Replace with the engine drawing" in r.text and "Keep the bridge drawing" in r.text
    assert bridge.is_bridge(line(3))                                          # nothing replaced yet
    c.post(A + "/bridge/3/redraw", data={"confirm": "1"})
    assert not bridge.is_bridge(line(3))


def test_hardware_follows_the_drawing_and_sizes_need_dimension_lines(monkeypatch):
    """Kushal's staging test (30-Nov-2026): fewer shutters -> hinges counted again (the engine's old line goes); an LED profile
    and a glass shelf the AI drew are on the hardware list even when it didn't list them; a size drawn but without a dimension
    line fails the check; the production preview of the bridge is the engine's production run, not the client sheet."""
    skip()
    as_(KUSHAL)
    base = engines.model_parts(line(3).drawing.spec["model"])
    old_hw = " ".join(h["desc"] for h in line(3).drawing.spec.get("hardware") or [])
    shutters = [b for b in base if "shutter" in b["name"] and b.get("mat", "board") == "board"]
    STATE["plan"] = dict(questions=[], assumptions=["a", "b", "c", "d", "e"], summary="A niche with an LED strip and a glass shelf")
    c.post(A + "/bridge/3/ai", data={"text": "open niche with a glass shelf and an LED strip"})
    j = job()
    x0, y0, z0 = min(b["box"][0] for b in base), min(b["box"][1] for b in base), min(b["box"][2] for b in base)
    x1, z1 = max(b["box"][3] for b in base), max(b["box"][5] for b in base)
    STATE["draw"] = dict(said="Niche", remove=[b["name"] for b in shutters], set=[],
                         add=[dict(name="led_profile", box=[x0 + 40, y0 + 30, z1 - 60, x0 + 277, y0 + 40, z1 - 50], mat="acc"),
                              dict(name="glass_shelf", box=[x0 + 40, y0 + 30, z0 + 200, x0 + 277, y0 + 300, z0 + 208], mat="acc")],
                         hardware=[dict(item="Soft-close hinge, crank 0 (full overlay)", qty=99)], sizes=[237])
    c.post("%s/bridge/3/ai/%d/draw" % (A, j.id))
    j = job()
    assert j.status == "drawn", j.error
    hw = [h["desc"] for h in line(3).drawing.spec["hardware"]]
    text = " ".join(hw)
    assert "x99" not in text and not any("hinge" in h.lower() for h in hw), hw    # no shutter left: no hinge line; the AI's 99 is not kept
    assert any(h.startswith("LED profile 10 x 10, length 237 mm x1") for h in hw), hw
    assert any(h.startswith("Glass shelf 270 x 237, 8 mm thick x1") for h in hw), hw
    assert any(h.startswith("LED driver") for h in hw), hw
    checks = {ch["title"]: ch for ch in j.auto}
    assert checks["Hardware list follows the drawing"]["ok"], checks["Hardware list follows the drawing"]
    dim = checks["Every size you gave is drawn and dimensioned"]
    assert not dim["ok"] and "237 drawn but not dimensioned: add it by hand or wait for engine #50" in dim["note"]
    if "hinge" in old_hw.lower():
        assert not any(x in text for x in old_hw.split(";") if "hinge" in x.lower())
    # the Bridge box: assumptions folded after 3
    assert "2 more" in c.get(A + "/view/3").text
    # a bridge that keeps one shutter: hinges counted from it, crank as the AI said
    from desk import aibridge, bridgecheck
    one = [dict(name="shutter_left", box=[0, 0, 100, 400, 18, 800], mat="board"), dict(name="shutter_right", box=[400, 0, 100, 800, 18, 1500], mat="board")]
    out = aibridge.bridge_hardware([dict(id="HW-01", desc="Soft-close hinge x6, 3 shutters"), dict(id="HW-02", desc="Shelf pins 4 nos")], one,
                                   dict(hardware=[dict(item="Soft-close hinge, crank 8", qty=6)], add=[]))
    d = [h["desc"] for h in out]
    assert d[0] == "Shelf pins 4 nos" and d[1].startswith("Soft-close hinge x6, crank 8 (2 shutters")         # 700 high: 2, 1400 high: 4
    # the check catches a list that doesn't follow the drawing
    bad = bridgecheck.hardware_listed(one, dict(hardware=[dict(desc="Soft-close hinge x4")]))
    assert not bad["ok"] and "need 6 hinges, the list says 4" in bad["note"]
    assert bridgecheck.hardware_listed(one, dict(hardware=out))["ok"]
    # the production preview of an AI bridge drawing is the engine's production run of the blocks file
    seen = {}
    real = engines.draw_set
    def spy(sp, key, edir=None):
        seen["set"] = sp.get("drawing_set"); return real(sp, key, edir)
    monkeypatch.setattr(engines, "draw_set", spy)
    c.post(A + "/view/3/production")
    assert seen.get("set") == "PRODUCTION"


def test_retest_glass_supports_led_drawer_and_assumptions():
    """Kushal's retest on staging (30-Nov-2026, 21:55): a glass shelf that replaces a base shelf, its 4 supports and an LED
    profile are all listed even when the AI lists none of them, and the check compares the drawn parts with the list; one
    drawer is 1 pair of channels (not x2 from the drawer's handle); "Go with your assumptions" lists the AI's answers."""
    skip()
    from desk import aibridge, bridgecheck
    base = [dict(name="side_L", box=[0, 0, 0, 18, 450, 650], mat="board"), dict(name="shelf", box=[18, 20, 300, 382, 430, 318], mat="board"),
            dict(name="drawer_front1", box=[0, -18, 480, 400, 0, 650], mat="board"), dict(name="drawer1_side_L", box=[20, 20, 490, 32, 420, 600], mat="board"),
            dict(name="handle_drawer1", box=[150, -28, 600, 250, -18, 610], mat="acc"), dict(name="shutter1", box=[0, -18, 0, 400, 0, 476], mat="board")]
    blocks = [b for b in base if b["name"] != "shutter1"]
    blocks = [dict(b, box=[18, 20, 300, 382, 320, 308], mat="acc") if b["name"] == "shelf" else b for b in blocks]   # glass in place of the shelf
    blocks = [dict(b, name="glass_shelf") if b["name"] == "shelf" else b for b in blocks]
    blocks += [dict(name="glass_support_%d" % k, box=[18 + 340 * (k % 2), 30 + 250 * (k // 2), 292, 30 + 340 * (k % 2), 42 + 250 * (k // 2), 300], mat="acc") for k in range(4)]
    blocks += [dict(name="led_profile", box=[40, 20, 470, 360, 30, 480], mat="acc")]
    reply = dict(hardware=[dict(item="Normal telescopic drawer channel 400, pair", qty=2), dict(item="Drawer lock", qty=1)], add=[])
    hw = [h["desc"] for h in aibridge.bridge_hardware([dict(id="HW-01", desc="Soft-close hinge x2, 1 shutter")], blocks, reply, base)]
    text = " | ".join(hw)
    assert "hinge" not in text.lower()                                     # the shutter went: no hinges
    assert any(h.startswith("Normal telescopic drawer channel 400, 1 pair (1 pair per drawer)") for h in hw), hw
    assert any(h.startswith("Glass shelf 364 x 300, 8 mm thick x1") for h in hw), hw
    assert any(h.startswith("Glass support 12 x 12 x 8 x4") for h in hw), hw
    assert any(h.startswith("LED profile 10 x 10, length 320 mm x1") for h in hw) and any(h.startswith("LED driver") for h in hw), hw
    assert any(h.startswith("Drawer lock x1") for h in hw)
    sp = dict(hardware=[dict(desc=h) for h in hw])
    assert bridgecheck.hardware_listed(blocks, sp, base)["ok"]
    # the list the staging sheet had (channel, handle, lock, buffers): the check now fails and says what is missing
    bad = bridgecheck.hardware_listed(blocks, dict(hardware=[dict(desc=x) for x in ("Drawer channel x2", "Handle x1", "Drawer lock x1", "Buffers x4")]), base)
    assert not bad["ok"] and "Glass shelf" in bad["note"] and "Glass support" in bad["note"] and "LED profile" in bad["note"] and "LED driver" in bad["note"]
    # the engine's own parts, unchanged, are never asked for on the list
    assert bridgecheck.drawn_items(base, base) == []
    # Go with your assumptions: the AI's answer to each open question is listed, not the question
    as_(KUSHAL)
    STATE["plan"] = dict(questions=[dict(text="Where does the LED profile sit under the drawer?", options=[], assume="LED profile under the drawer, 20 from the front"),
                                    dict(text="Glass type?", options=["Clear", "Frosted"], assume="Toughened clear glass 8 mm, 300 deep, on 4 studs")],
                         assumptions=[], summary="Open shelf with glass and LED")
    c.post(A + "/bridge/1/ai", data={"text": "open shelf with a glass shelf and an LED"})
    j = job()
    c.post("%s/bridge/1/ai/%d/answer" % (A, j.id), data={"k": "1", "value": "Clear", "typed": ""})
    c.post("%s/bridge/1/ai/%d/assume" % (A, j.id))
    assert aibridge.assumed(job()) == ["LED profile under the drawer, 20 from the front"]          # only the open one, as the AI's answer
    v = c.get(A + "/view/1").text
    assert "LED profile under the drawer, 20 from the front" in v
    # an older request (no answer stored): says which question it was
    with db.Session() as s:
        jj = s.get(db.BridgeJob, j.id); jj.questions = [dict(q, assume="") for q in jj.questions]; s.commit()
    assert aibridge.assumed(job()) == ["Assumed by the AI: Where does the LED profile sit under the drawer?"]
    with db.Session() as s:
        s.get(db.BridgeJob, j.id).status = "cancelled"; s.commit()


def test_approved_drawing_needs_a_new_revision():
    skip()
    as_(KUSHAL)
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref="Q-2026-10-444").one()
        r = s.query(db.Revision).join(db.OrderLine).filter(db.OrderLine.no == 2).one()
        s.add(db.Approval(order_id=o.id, revision_id=r.id, outcome="approved", name="Mr Singh", how="phone", note="ok")); s.commit()
    r = c.post(A + "/bridge/2/ai", data={"text": "add a niche"})
    assert r.status_code == 400 and "locked" in r.text


def test_empty_request_and_no_key():
    skip()
    assert c.post(A + "/bridge/3/ai", data={"text": "  "}).status_code == 400


def test_without_the_ai_key(monkeypatch):
    skip()
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    r = c.post(A + "/bridge/3/ai", data={"text": "a niche"})
    assert r.status_code == 400 and "Upload your own drawing instead" in r.text
