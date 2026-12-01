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
STATE = dict(plan=None, draw=None, compare=None, change=None, asked=[])


def as_(uid):
    c.post("/logout"); c.post("/login/dev/%d" % uid)


def fake_call(system, user, schema=None):
    if schema is assistant.PLAN_SCHEMA:
        return STATE["plan"]
    if schema is assistant.DRAW_SCHEMA:
        STATE["asked"].append(user)
        d = STATE["draw"]
        return (d.pop(0) if len(d) > 1 else d[0]) if isinstance(d, list) else d    # a list: one reply per request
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


def bom_stops_on_bridge_shutters(_seen={}):
    """The approved engines from v30 stop the BOM of a blocks file with a shutter: they count hinges (with their crank) only on
    their own product types (encore-approved v30, "Hinge crank test"). Until the engine counts them on a bridge drawing, an AI
    bridge drawing with a shutter can't pass its BOM check; the desk shows the engine's reason (listed for Kushal).
    Found out by asking the engine for the BOM of a small blocks file with one shutter."""
    if "stops" not in _seen:
        sp = dict(drawing=dict(number="Encore-Nov-2026-00-09", rev="A"), item=dict(product_name="T", product_code="400 x 450 x 650", qty=1),
                  swatches=[dict(code="T 1", use="carcass")], hardware=[], client=dict(company="T"),
                  model=dict(type="blocks", blocks=[dict(name="side_L", box=[0, 18, 0, 18, 450, 650], mat="board"),
                                                    dict(name="side_R", box=[382, 18, 0, 400, 450, 650], mat="board"),
                                                    dict(name="shutter", box=[0, 0, 0, 400, 18, 650], mat="board")]))
        try:
            engines.bom({"Encore-Nov-2026-00-09": sp}, "test/probe-bom.xlsx", client="T")
            _seen["stops"] = False
        except RuntimeError as e:
            _seen["stops"] = "hinge crank" in str(e)
            _seen["listed"] = "no hinge is listed" in str(e)
    return _seen["stops"]


def bom_counts_listed_hinges():
    """Engines #56 (encore-approved, 1-Dec-2026): a blocks file with a shutter makes its BOM when its hinges are listed in the
    model's hardware list with their crank; the desk lists them from its own hinge line. Found out with the same probe."""
    bom_stops_on_bridge_shutters()
    return bom_stops_on_bridge_shutters.__defaults__[0].get("listed", False)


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
    STATE["draw"] = dict(said="Shelf taken out for the open niche", remove=[shelf], set=[], add=[], hardware=[dict(item="Shelf pin", qty=0), dict(item="Soft-close hinge, crank 8", qty=6)], sizes=[450])
    c.post("%s/bridge/2/ai/%d/draw" % (A, j.id))
    j = job()
    assert j.status == "drawn", j.error
    l = line(2)
    assert l.drawing.engine_version == bridge.BRIDGE and l.drawing.spec["model"]["type"] == "blocks"
    assert not any(b["name"] == shelf for b in l.drawing.spec["model"]["blocks"])
    if bom_stops_on_bridge_shutters():                              # engine v30+: the engine's reason is shown, issue stays blocked
        bomck = next(ch for ch in j.auto if ch["title"] == "Bill of material matches the drawing")
        assert not bomck["ok"] and "hinge crank could not be found" in bomck["note"] and "engine change" in bomck["note"], bomck
        assert all(ch["ok"] for ch in j.auto if ch is not bomck), j.auto
        assert "hinge crank could not be found" in c.get(A + "/view/2").text
        assert c.post(A + "/bridge/2/check").status_code == 400
        return
    assert all(ch["ok"] for ch in j.auto), j.auto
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
    STATE["asked"] = []
    c.post("%s/bridge/3/ai/%d/draw" % (A, j.id))
    j = job()
    assert j.status == "drawn" and not all(ch["ok"] for ch in j.auto)
    assert next(ch for ch in j.auto if ch["title"] == "Overall sizes add up")["ok"] is False
    assert len(STATE["asked"]) == 2 and "CORRECTION" in STATE["asked"][1]          # asked once to draw it again, then shown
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
    dim = checks["Every size you gave is drawn and dimensioned"]                   # engine #50 (v30): the desk switches its dimension lines on
    assert dim["ok"], dim
    from desk import bridgecheck as bc
    assert any(d["from"].startswith("led_profile.") for d in line(3).drawing.spec["model"]["dims"])
    assert 237 in bc.dimensions(line(3).drawing.files["dxf"])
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
    """An approved (locked) drawing: no new bridge request and no drawing of an open one; the issued bridge revision, its
    checks and its product file never change. Product 1 (the whole new table, ticked above) is issued and approved here."""
    skip()
    as_(KUSHAL)
    STATE["plan"] = dict(questions=[dict(text="Leg?", options=["A"], assume="A")], assumptions=[], summary="x")
    c.post(A + "/bridge/1/ai", data={"text": "a shelf under the top"})
    waiting = job()                                                  # a request still open when the drawing gets approved
    assert _ready(line(1)), _why_not_ready(line(1))
    c.post(A + "/issue", data={"folder_no": "6", "nos": "1", "back": "issue"})
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref="Q-2026-10-444").one()
        r = s.query(db.Revision).join(db.OrderLine).filter(db.OrderLine.no == 1).one()
        s.add(db.Approval(order_id=o.id, revision_id=r.id, outcome="approved", name="Mr Singh", how="phone", note="ok")); s.commit()
        before = (json.dumps(r.spec, sort_keys=True), dict(r.files or {}))
    assert r.spec["model"]["type"] == "blocks"
    r_ = c.post(A + "/bridge/1/ai", data={"text": "add a niche"})
    assert r_.status_code == 400 and "locked" in r_.text
    c.post("%s/bridge/1/ai/%d/assume" % (A, waiting.id))
    assert c.post("%s/bridge/1/ai/%d/draw" % (A, waiting.id)).status_code == 400
    with db.Session() as s:
        r = s.query(db.Revision).join(db.OrderLine).filter(db.OrderLine.no == 1).one()
        assert (json.dumps(r.spec, sort_keys=True), dict(r.files or {})) == before


def test_empty_request_and_no_key():
    skip()
    assert c.post(A + "/bridge/3/ai", data={"text": "  "}).status_code == 400


def test_without_the_ai_key(monkeypatch):
    skip()
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    r = c.post(A + "/bridge/3/ai", data={"text": "a niche"})
    assert r.status_code == 400 and "Upload your own drawing instead" in r.text


# ---- staging retest of Q-2026-10-444 Product 3 (pedestal with glass shelf and LED, engine v30): the three automatic checks ----

def _pedestal_request(text, fresh=True):
    """A bridge request on Product 3, from the engine's own pedestal (400 x 450 x 650, 1 drawer, 1 shutter) unless fresh=False."""
    as_(KUSHAL)
    if fresh and bridge.is_bridge(line(3)):
        c.post(A + "/bridge/3/redraw", data={"confirm": "1"})
        assert not bridge.is_bridge(line(3))
    STATE["plan"] = dict(questions=[], assumptions=[], summary=text)
    c.post(A + "/bridge/3/ai", data={"text": text})
    j = job()
    assert j.status == "ready", j.status
    return j


def _base3():
    from desk import aibridge
    with db.Session() as s:
        o = load("Q-2026-10-444")
        return aibridge._base(s, o, line(3))[1]


def test_overall_depth_kept_bom_and_dimension_lines(caplog):
    """1. The AI put the fronts 10 mm in front of the 450 depth (460): it is asked once to draw it again, told the size and that
    the fronts and back sit inside the depth; a handle it adds stands out and is not counted (overall, as the engine counts it).
    2. The glass shelf and LED panel go through the engine's BOM. 3. Every size given has a dimension line (engine #50)."""
    skip()
    import logging
    caplog.set_level(logging.INFO, logger="desk.aibridge")
    j = _pedestal_request("open niche in place of the shutter, glass shelf and LED panel")
    base = _base3()
    by = {b["name"]: b["box"] for b in base}
    sh, dr = by["shutter"], by["drawer_front1"]
    adds = [dict(name="glass_shelf", box=[18, 40, 250, 382, 400, 258], mat="acc"), dict(name="led_panel", box=[30, 40, 440, 370, 300, 450], mat="acc")]
    gone = ["shutter", "handle_shutter"]
    wrong = dict(said="Niche", remove=gone, add=adds, hardware=[], sizes=[450, 18, 364],
                 set=[dict(name="drawer_front1", box=[dr[0], -10, dr[2], dr[3], 8, dr[5]], mat="board")])        # 10 mm out: 460 deep
    right = dict(wrong, set=[], add=adds + [dict(name="knob_extra", box=[190, -20, 200, 210, 0, 220], mat="acc")])
    STATE["draw"], STATE["asked"] = [wrong, right], []
    c.post("%s/bridge/3/ai/%d/draw" % (A, j.id))
    j = job()
    assert j.status == "drawn", j.error
    assert len(STATE["asked"]) == 2
    assert "OVERALL SIZE (L x D x H, as on the sheet): 400 x 450 x 650" in STATE["asked"][0]
    assert "CORRECTION: your parts measure 400 x 460 x 650" in STATE["asked"][1] and "depth" in STATE["asked"][1]
    assert "INSIDE the depth" in assistant.DRAW_TASK
    l = line(3)
    blocks = {b["name"]: b for b in l.drawing.spec["model"]["blocks"]}
    assert blocks["knob_extra"]["overall"] is False and blocks["glass_shelf"]["overall"] is True
    checks = {ch["title"]: ch for ch in j.auto}
    assert checks["Overall sizes add up"]["ok"], checks["Overall sizes add up"]
    assert checks["Bill of material matches the drawing"]["ok"], checks["Bill of material matches the drawing"]   # no shutter left
    assert os.path.exists(l.drawing.files["bom"])
    dim = checks["Every size you gave is drawn and dimensioned"]
    assert dim["ok"], dim
    from desk import bridgecheck
    dims = l.drawing.spec["model"]["dims"]
    assert all(d["from"] != d["to"] for d in dims) and not any("450" in json.dumps(d) for d in dims)     # 450 is the overall depth
    assert {18, 364} <= bridgecheck.dimensions(l.drawing.files["dxf"])
    assert any("CORRECTION" in r.getMessage() for r in caplog.records)
    # not ticked yet: waiting for the hand check, not issued
    assert bridge.auto_ok(l.drawing) and not _ready(l) and "hand check" in _why_not_ready(l)


def test_bom_failure_reason_logged_and_shown(caplog):
    """2. When the engine can't make the BOM, its own reason is logged and shown in the Bridge box (not just "could not be
    made"). Engine v30: a bridge drawing that keeps a shutter stops on the hinge crank (an engine change, listed for Kushal)."""
    skip()
    import logging
    caplog.set_level(logging.WARNING, logger="desk.aibridge")
    j = _pedestal_request("glass shelf and LED panel behind the shutter")
    STATE["draw"] = dict(said="Glass and LED", remove=[], set=[], hardware=[], sizes=[364],
                         add=[dict(name="glass_shelf", box=[18, 40, 250, 382, 400, 258], mat="acc"), dict(name="led_panel", box=[30, 40, 440, 370, 300, 450], mat="acc")])
    c.post("%s/bridge/3/ai/%d/draw" % (A, j.id))
    j = job()
    assert j.status == "drawn", j.error
    ck = next(ch for ch in j.auto if ch["title"] == "Bill of material matches the drawing")
    if bom_stops_on_bridge_shutters():
        assert not ck["ok"] and ck["note"].startswith("The bill of material could not be made: Product 03") and "hinge crank" in ck["note"]
        assert any("bill of material could not be made" in r.getMessage() for r in caplog.records)
        assert "hinge crank could not be found" in c.get(A + "/view/3").text        # in the Bridge box
        assert line(3).drawing.spec["bridge"]["bom_error"]
        with db.Session() as s:
            assert "Bill of material not made" in s.get(db.EngineRequest, j.request_id).text
    elif bom_counts_listed_hinges():                                  # engines #56: the crank is not confirmed, so no hinge is listed
        assert "crank TO BE CONFIRMED" in " ".join(h["desc"] for h in line(3).drawing.spec["hardware"])
        assert not ck["ok"] and ck["note"].startswith("The bill of material could not be made: Product 03") and "no hinge is listed" in ck["note"]
        assert "crank of this bridge drawing is not confirmed yet" in ck["note"]
        assert any("bill of material could not be made" in r.getMessage() for r in caplog.records)
        assert "is not confirmed yet" in c.get(A + "/view/3").text                  # in the Bridge box
        assert line(3).drawing.spec["bridge"]["bom_error"]
        with db.Session() as s:
            assert "Bill of material not made" in s.get(db.EngineRequest, j.request_id).text
        assert c.post(A + "/bridge/3/check").status_code == 400                     # issue stays blocked
    else:
        assert ck["ok"], ck
    # no laminate: a plain reason, before the engine is asked
    from desk import aibridge
    o = load("Q-2026-10-444")
    with pytest.raises(RuntimeError, match="no laminate"):
        aibridge._bom_panels(dict(line(3).drawing.spec, swatches=[]), o, 3, j.id, engines.ENGINES_DIR)
    assert "engine change" in aibridge.bom_reason("Product 03 X: 1 shutter(s), but the hinge crank could not be found from the 3D model.")
    for msg in ("Product 03 X: blocks product with shutter(s), but no hinge is listed in its hardware list. List every hinge ...",
                'Product 03 X: the hinge "Soft-close hinge" listed on the drawing names no crank. Write 0 crank ...'):
        assert "not confirmed yet" in aibridge.bom_reason(msg) and "engine change" not in aibridge.bom_reason(msg)
    assert aibridge.bom_reason("") == "the engine gave no reason"


def test_crank_given_bom_made_with_an_ai_change_waiting():
    """Engines #56: a bridge drawing that keeps its shutter, with the crank named, gets its bill of material and passes the
    check. An AI change still waiting on the drawing (Accept / Undo not pressed) is set aside by the bridge drawing."""
    skip()
    if not bom_counts_listed_hinges():
        pytest.skip("the approved engines are older than #56")
    j = _pedestal_request("glass shelf behind the shutter, half overlay hinges")
    STATE["change"] = dict(kind="change", said="Height 650 -> 700", answer="", changes=[dict(path="model.H", value="700")])
    STATE["compare"] = dict(lines=[dict(marker=0, matches=True, asked="700 high", drew="700 high")])
    c.post(A + "/view/3/ai", data={"text": "make it 700 high"})
    with db.Session() as s:
        t = s.query(db.AiTurn).order_by(db.AiTurn.id.desc()).first()
        tid, waiting = t.id, t.status == "trial"
    STATE["draw"] = dict(said="Glass shelf", remove=[], set=[], hardware=[dict(item="Soft-close hinge, half overlay", qty=2)], sizes=[364],
                         add=[dict(name="glass_shelf", box=[18, 40, 250, 382, 400, 258], mat="acc")])
    c.post("%s/bridge/3/ai/%d/draw" % (A, j.id))
    j = job()
    assert j.status == "drawn", j.error
    ck = next(ch for ch in j.auto if ch["title"] == "Bill of material matches the drawing")
    assert ck["ok"], ck
    d = line(3).drawing
    assert not d.spec["bridge"]["bom_error"] and d.files.get("bom") and os.path.exists(d.files["bom"])
    assert any(h["desc"].startswith("Soft-close hinge x") and "half overlay" in h["desc"] for h in d.spec["hardware"])
    assert "hardware" not in d.spec["model"]                          # the hinge goes to the BOM engine only, not the product file
    if waiting:
        with db.Session() as s:
            assert s.get(db.AiTurn, tid).status == "undone"


def test_hinge_crank_words_for_the_bom_engine():
    """Engines #56: every crank wording the AI or the engine uses is given to the BOM engine in its own words; an unconfirmed,
    missing or double crank gives nothing (the engine then says why)."""
    from desk import aibridge
    for text, want in (("Soft-close hinge, crank 8", "8 crank (half overlay)"), ("hinge 8 mm crank", "8 crank (half overlay)"),
                       ("Soft-close hinge, crank 0 (full overlay)", "0 crank (full overlay)"), ("hinge full overlay", "0 crank (full overlay)"),
                       ("hinge 16 crank", "16 crank (inset)"), ("Inset hinge", "16 crank (inset)"), ("Half-overlay hinge", "8 crank (half overlay)"),
                       ("hinge crank TO BE CONFIRMED in the hand check", ""), ("hinge 0 crank or 8 crank", ""), ("", ""), (None, "")):
        assert aibridge.crank_of(text) == want, text
    hw = lambda *d: dict(hardware=[dict(id="HW-%02d" % k, desc=x) for k, x in enumerate(d, 1)])
    assert aibridge.bom_hinges(hw("Shelf pins 4 nos", "Soft-close hinge x6, crank 8 (2 shutters; 2 up to 900 high) (bridge drawing, counted by the desk)")) == \
        [dict(item="Soft-close hinge, 8 crank (half overlay)", qty=6, unit="pcs")]
    assert aibridge.bom_hinges(hw("Soft-close hinge x6, crank TO BE CONFIRMED in the hand check (3 shutters)")) == []
    assert aibridge.bom_hinges(hw("Soft-close hinge x0, crank 8")) == []
    assert aibridge.bom_hinges(hw("Soft-close hinge, 8 crank (pair)")) == []       # an engine line, not the desk's count: not taken
    assert aibridge.bom_hinges({}) == [] and aibridge.bom_hinges(dict(hardware=None)) == [] and aibridge.bom_hinges(dict(hardware=[{}])) == []


def test_bom_product_sheet_old_and_new_names(monkeypatch, tmp_path):
    """Old data: a BOM made by an engine before #58 names the product sheet "09 ..."; from #58 (bom-purchase-list-v2) it is
    "Product 9 ...". Both are counted; a workbook with neither counts 0."""
    import openpyxl
    from desk import aibridge
    for title in ("09 T", "Product 9 T", "Start Here"):
        wb = openpyxl.Workbook()
        wb.active.title = "Summary"
        ws = wb.create_sheet(title)
        ws.append(["Part", "Made from", "Length (mm)", "Width (mm)", "Nos per piece"])
        ws.append(["Side panel (left)", "PLPB 18 mm - T 1", 650, 432, 2])
        ws.append(["Top", "PLPB 18 mm - T 1", 432, 364, 1])
        ws.append(["PLPB 18 mm - T 1", "2440 x 1830 sheet", "=C9", "m2", 1])     # the "what to buy" line is not a panel
        sheet = aibridge._product_sheet(wb)
        if title == "Start Here":
            assert sheet is None
        else:
            assert sheet.title == title
        path = str(tmp_path / ("%s.xlsx" % title.replace(" ", "_")))
        wb.save(path)
        seen = {}
        def fake_bom(specs, key, edir=None, client="Client"):
            seen["specs"] = specs; return path
        monkeypatch.setattr(engines, "bom", fake_bom)
        sp = dict(swatches=[dict(code="T 1")], drawing={}, model=dict(type="blocks", blocks=[]),
                  hardware=[dict(id="HW-01", desc="Soft-close hinge x4, crank 16 (2 shutters) (bridge drawing, counted by the desk)")])
        o = load("Q-2026-10-444")
        assert aibridge._bom_panels(sp, o, 3, 1, None) == (0 if title == "Start Here" else 3), title
    # every BOM of the desk (engines.bom) gives a blocks file its hinges; the product file itself is not changed
    sent = engines._with_hinges(sp)
    assert sent["model"]["hardware"] == [dict(item="Soft-close hinge, 16 crank (inset)", qty=4, unit="pcs")]
    assert "hardware" not in sp["model"]
    old = dict(sp, model=dict(type="blocks", blocks=[], hardware=[dict(item="Soft-close hinge, crank 8", qty=99), dict(item="LED driver", qty=1)]))
    assert engines._with_hinges(old)["model"]["hardware"] == [dict(item="LED driver", qty=1), dict(item="Soft-close hinge, 16 crank (inset)", qty=4, unit="pcs")]
    engine_file = dict(sp, model=dict(type="pedestal"))                             # an engine product: sent as it is
    assert engines._with_hinges(engine_file) is engine_file
    unconfirmed = dict(sp, hardware=[dict(desc="Soft-close hinge x4, crank TO BE CONFIRMED in the hand check")])
    assert engines._with_hinges(unconfirmed) is unconfirmed
    assert engines._with_hinges({}) == {} and engines._with_hinges(dict(model=None)) == dict(model=None)


def test_dimension_lines_for_sizes_and_empty_sizes():
    """3. dims_for: a part's own size first (new parts first), else a distance between edges; the overall size is left to the
    engine; at most 4 rows a view; an empty or zero size gives nothing. The check passes only with a dimension line."""
    from desk import bridgecheck as bc
    blocks = [dict(name="side_L", box=[0, 18, 10, 18, 450, 632], mat="board"), dict(name="side_R", box=[382, 18, 10, 400, 450, 632], mat="board"),
              dict(name="top", box=[0, 0, 632, 400, 450, 650], mat="board"), dict(name="glass_shelf", box=[18, 40, 250, 382, 400, 258], mat="acc"),
              dict(name="handle", box=[190, -20, 300, 210, 0, 320], mat="acc", overall=False)]
    d = bc.dims_for(blocks, [400, 450, 650, 18, 364, 240], base=blocks[:3])
    assert d[0] == {"view": "front", "dir": "h", "from": "side_L.x0", "to": "side_L.x1"}                   # 18
    assert d[1] == {"view": "front", "dir": "h", "from": "glass_shelf.x0", "to": "glass_shelf.x1"}         # 364, the new part
    assert d[2]["view"] == "front" and d[2]["dir"] == "v"                                                   # 240: shelf top to a top edge
    assert len(d) == 3                                                                                     # 400 / 450 / 650: overall
    assert bc.dims_for(blocks, []) == [] and bc.dims_for(blocks, [0, 5]) == [] and bc.dims_for(blocks, [999]) == []
    many = bc.dims_for([dict(name="b%d" % k, box=[0, 0, 0, 20 + k * 10, 10, 10]) for k in range(7)] + [dict(name="big", box=[0, 0, 0, 900, 500, 700])],
                       [20 + k * 10 for k in range(6)])
    assert [x["view"] for x in many] == ["front"] * 4 + ["top"] * 2
    # the check: an empty list of sizes passes; a size needs a dimension line on the DXF
    assert bc.user_sizes(blocks, [])["ok"] and bc.user_sizes(blocks, [0])["ok"]
    no_dxf = bc.user_sizes(blocks, [364])
    assert not no_dxf["ok"] and "no DXF" in no_dxf["note"]
    # an empty overall size on the sheet: the check fails, the desk doesn't ask the AI again
    assert bc.size_off(blocks, "") is None and not bc.sizes_add_up(blocks, "")["ok"]
    assert "no size" in bc.sizes_add_up(blocks, None)["note"]
    assert bc.bom_matches(blocks, None)["note"] == "The bill of material could not be made"


def test_old_bridge_drawing_made_before_this_change():
    """A bridge drawing made before this change (no dimension lines in its file, the old 'wait for engine #50' note, blocks
    without the overall flag) still shows, stays blocked, is issued from its own file unchanged, and can be made again."""
    skip()
    as_(KUSHAL)
    j = job()
    with db.Session() as s:
        jj = s.get(db.BridgeJob, j.id)
        old_note = "237 drawn but not dimensioned: add it by hand or wait for engine #50"
        jj.auto = [dict(title="Every size you gave is drawn and dimensioned", ok=False, note=old_note)]
        d = s.query(db.OrderLine).filter_by(no=3).one().drawing
        sp = json.loads(json.dumps(d.spec))
        sp["model"].pop("dims", None)
        sp["model"]["blocks"] = [{k: v for k, v in b.items() if k != "overall"} for b in sp["model"]["blocks"]]
        sp["bridge"] = dict(sp["bridge"], auto_ok=False)
        sp["bridge"].pop("bom_error", None)
        d.spec = sp
        s.commit()
    l = line(3)
    v = c.get(A + "/view/3").text
    assert old_note in v and "Make it again" in v
    assert not _ready(l) and "failed its automatic checks" in _why_not_ready(l)
    from desk import aibridge
    o = load("Q-2026-10-444")
    sp2, files = aibridge.issue_files(o, l, l.drawing, "test/old-bridge-issue", None)
    assert "dims" not in sp2["model"] and os.path.exists(files["pdf"])
    # made again: the new checks, without the old wording
    j = _pedestal_request("make it again", fresh=False)
    base = _base3()
    STATE["draw"] = dict(said="Again", remove=["shutter", "handle_shutter"], set=[], add=[], hardware=[], sizes=[18])
    c.post("%s/bridge/3/ai/%d/draw" % (A, j.id))
    j = job()
    assert j.status == "drawn", j.error
    assert not any("engine #50" in (ch["note"] or "") for ch in j.auto)
    assert next(ch for ch in j.auto if ch["title"].startswith("Every size"))["ok"]


def test_engine_refuses_the_dimension_lines(monkeypatch):
    """If the engine refuses a dimension line, the bridge is drawn without them and the check names the sizes left undimensioned."""
    skip()
    j = _pedestal_request("glass shelf in place of the shutter")
    real, seen = engines.draw, []
    def draw_(sp, key, edir=None):
        seen.append("dims" in sp["model"])
        if "dims" in sp["model"]:
            raise RuntimeError("blocks dimension: 'x.x0' names no block edge")
        return real(sp, key, edir)
    monkeypatch.setattr(engines, "draw", draw_)
    STATE["draw"] = dict(said="Glass", remove=["shutter", "handle_shutter"], set=[], hardware=[], sizes=[364],
                         add=[dict(name="glass_shelf", box=[18, 40, 250, 382, 400, 258], mat="acc")])
    c.post("%s/bridge/3/ai/%d/draw" % (A, j.id))
    j = job()
    assert j.status == "drawn", j.error
    assert seen == [True, False]
    dim = next(ch for ch in j.auto if ch["title"].startswith("Every size"))
    assert not dim["ok"] and "364 drawn but not dimensioned" in dim["note"] and "engine #50" not in dim["note"]
