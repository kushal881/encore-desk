"""AI bridge drawings (issue #95, hard rule 2 as changed by Kushal on 30-Nov-2026): the engine draws whenever it can; where it
can't, or drew something other than what was asked, the AI asks first, then writes a "blocks" product file that the approved
engine draws (with its own checks). The bridge drawing files an engine request, runs the automatic checks and waits for the
hand check before issue. The AI is faked here (assistant._call); the drawings are made by the approved engines (ENGINES_DIR).

Covers: old data (#73 uploads, test_bridge), an AI change still waiting, an approved / locked drawing, empty answers, a request
the engine can do (no bridge), a mismatch reported and sent to the bridge, automatic checks that block, the designer / admin
hand-check rule, issue and the compare before Redraw on the engine."""
import os, sys, tempfile, json, re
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


def bom_text(path):
    """Every cell of a bill of material workbook, as one text."""
    import openpyxl
    wb = openpyxl.load_workbook(path)
    return " | ".join(str(v) for ws in wb.worksheets for r in ws.iter_rows(values_only=True) for v in r if v is not None)


def test_engine_can_do_it_no_bridge():
    """A change the engine draws as asked stays on the engine: no bridge line."""
    skip()
    STATE["change"] = dict(kind="change", said="Length 1200 -> 1300", answer="", changes=[dict(path="model.L", value="1300")])
    STATE["compare"] = dict(lines=[dict(marker=0, matches=True, asked="1300 long", drew="1300 long")])
    as_(ANCHAL)
    c.post(A + "/view/2/ai", data={"text": "make it 1300 long"})
    v = c.get(A + "/view/2").text
    assert "&rarr; Ask the AI to draw it" not in v and 'id="bridgebox"' not in v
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
    assert "You asked an open niche 450 wide; the desk drew no niche, the shutters cover the whole front." in v
    assert "&rarr; Ask the AI to draw it" in v and 'id="bridgebox"' in v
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
    assert not any(b["name"] == shelf for b in l.drawing.spec["model"]["blocks"])
    # issue #135: each shutter's hinges are on its own hardware list with the crank the drawing shows, so the BOM is made
    hw = {b["name"]: b.get("hardware") for b in l.drawing.spec["model"]["blocks"] if b["name"].startswith("shutter")}
    assert hw == {"shutter1": [dict(item="Soft-close hinge, 0 crank (full overlay)", qty=2)],          # on side_L
                  "shutter2": [dict(item="Soft-close hinge, 8 crank (half overlay)", qty=2)],          # on the partition it shares
                  "shutter3": [dict(item="Soft-close hinge, 0 crank (full overlay)", qty=2)]}, hw      # on side_R
    assert not l.drawing.spec["bridge"]["bom_error"]
    bt = bom_text(l.drawing.files["bom"])
    assert "Soft-close hinge, 0 crank (full overlay) (pair)" in bt and "Soft-close hinge, 8 crank (half overlay) (pair)" in bt
    v = c.get(A + "/view/2").text
    assert "Hardware list:" in v and "Soft-close hinge x4, 0 crank (full overlay)" in v                # the hinge line in the Bridge box
    assert "Add the hinges" not in v and "Hinge crank for" not in v
    assert all(ch["ok"] for ch in j.auto), j.auto
    with db.Session() as s:
        rq = s.get(db.EngineRequest, j.request_id)
        assert rq and "AI drawing for Product 2" in rq.text and "Niche width? 450" in rq.text
    # not issued before the hand check; a coordinator may tick a change on an engine product
    assert not _ready(l) and "hand check" in _why_not_ready(l)
    v = c.get(A + "/view/2").text
    assert ("AI drew the whole product" in v or "AI change on the drawing" in v) and "Automatic checks" in v and bridge.CHECK in v
    assert c.post(A + "/bridge/2/check", follow_redirects=False).status_code == 303
    assert _ready(line(2))
    # the chat panel says how to change it; the AI bridge revision is issued with the engine's sheet and number
    assert "Ask the AI to change it in the AI drawing box" in c.get(A + "/view/2").text
    as_(KUSHAL)
    c.post(A + "/issue", data={"folder_no": "6", "nos": "2", "back": "issue"})
    with db.Session() as s:
        r = s.query(db.Revision).join(db.OrderLine).filter(db.OrderLine.no == 2).one()
        assert r.engine_version == bridge.BRIDGE and r.spec["model"]["type"] == "blocks" and r.spec["drawing"]["issued"]
        # the ITEM on the sheet stays the product number (Product 2), whatever the issue order (Kushal 30-Nov-2026)
        assert r.spec["item"]["serial"] == "02" and r.number.endswith("-01")
        issued = json.dumps(r.spec, sort_keys=True)
    # an issued bridge drawing never changes: no hinge fix on it
    assert line(2).issued_current
    r_ = c.post(A + "/bridge/2/hinges", data={"name": "shutter2", "crank": "16"})
    assert r_.status_code == 400 and "issued" in r_.text
    with db.Session() as s:
        r = s.query(db.Revision).join(db.OrderLine).filter(db.OrderLine.no == 2).one()
        assert json.dumps(r.spec, sort_keys=True) == issued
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
    assert r.status_code == 200 and "Replace with the desk drawing" in r.text and "Keep the AI drawing" in r.text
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
    # the Bridge box: assumptions folded after 3 (issue #142: the glass shelf's supports, not drawn, are one more assumption)
    assert "3 more" in c.get(A + "/view/3").text
    assert any(h.startswith("Glass shelf support stud (glass grip) x4 (4 per glass shelf, ASSUMED)") for h in hw), hw
    # a bridge that keeps one shutter: hinges counted from it, crank as the AI said
    from desk import aibridge, bridgecheck
    one = [dict(name="shutter_left", box=[0, 0, 100, 400, 18, 800], mat="board"), dict(name="shutter_right", box=[400, 0, 100, 800, 18, 1500], mat="board")]
    out = aibridge.bridge_hardware([dict(id="HW-01", desc="Soft-close hinge x6, 3 shutters"), dict(id="HW-02", desc="Shelf pins 4 nos")], one,
                                   dict(hardware=[dict(item="Soft-close hinge, crank 8", qty=6)], add=[]))
    d = [h["desc"] for h in out]
    # 700 high: 2, 1400 high: 3 (issue #135: 3 up to 1600); no sides drawn, so the crank can't be told: asked, never guessed
    assert d[0] == "Shelf pins 4 nos" and d[1].startswith("Soft-close hinge x5, crank TO BE CONFIRMED (pick it in the AI drawing box) (2 shutters"), d
    plan = aibridge.hinge_plan(one, aibridge.crank_hint(dict(hardware=[dict(item="Soft-close hinge, crank 8", qty=6)]), []))
    assert [(p["crank"], p["recommend"]) for p in plan] == [("", "8"), ("", "8")]                    # the AI's crank only as the recommendation
    # the check catches a list that doesn't follow the drawing
    bad = bridgecheck.hardware_listed(one, dict(hardware=[dict(desc="Soft-close hinge x4")]))
    assert not bad["ok"] and "need 5 hinges, the list says 4" in bad["note"]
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
    r_ = c.post(A + "/bridge/1/hinges", data={"name": "shutter", "crank": "0"})                # issue #135: no hinge fix either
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
    made"). The real stop case (issue #135): a shutter whose crank the drawing doesn't show (it covers neither side, no
    handle) gets a hinge with no crank, the engine stops ("names no crank") and the Bridge box asks for the crank, with a
    recommended choice. Picking it lists the hinges and makes the BOM."""
    skip()
    import logging
    caplog.set_level(logging.WARNING, logger="desk.aibridge")
    j = _pedestal_request("narrower shutter between the sides, no handle")
    STATE["draw"] = dict(said="Narrow shutter", remove=["handle_shutter"], hardware=[], sizes=[], add=[],
                         set=[dict(name="shutter", box=[30, 0, 60, 370, 18, 476], mat="board")])
    c.post("%s/bridge/3/ai/%d/draw" % (A, j.id))
    j = job()
    assert j.status == "drawn", j.error
    sh = next(b for b in line(3).drawing.spec["model"]["blocks"] if b["name"] == "shutter")
    assert sh["hardware"] == [dict(item="Soft-close hinge, crank to be confirmed", qty=2)]
    ck = next(ch for ch in j.auto if ch["title"] == "Bill of material matches the drawing")
    assert not ck["ok"] and ck["note"].startswith("The bill of material could not be made: Product 03") and "names no crank" in ck["note"], ck
    assert "Pick the hinge crank in the AI drawing box" in ck["note"]
    assert any("bill of material could not be made" in r.getMessage() and "names no crank" in r.getMessage() for r in caplog.records)
    v = c.get(A + "/view/3").text
    assert "names no crank" in v and "Hinge crank for shutter" in v and "0 crank (full overlay) (recommended)" in v
    assert "crank TO BE CONFIRMED" in v                                               # the hinge line in the Bridge box
    assert line(3).drawing.spec["bridge"]["bom_error"]
    with db.Session() as s:
        assert "Bill of material not made" in s.get(db.EngineRequest, j.request_id).text
    assert c.post(A + "/bridge/3/check").status_code == 400
    # empty or wrong answers change nothing
    before = json.dumps(line(3).drawing.spec, sort_keys=True)
    for data in ({"name": "shutter", "crank": ""}, {"name": "shutter", "crank": "5"}, {"name": "drawer_front1", "crank": "0"}, {"name": "", "crank": ""}):
        assert c.post(A + "/bridge/3/hinges", data=data).status_code == 400, data
    assert json.dumps(line(3).drawing.spec, sort_keys=True) == before
    # the crank picked: hinges listed, the BOM made with the hinge line, the checks pass, the hand check waits
    assert c.post(A + "/bridge/3/hinges", data={"name": "shutter", "crank": "0"}, follow_redirects=False).status_code == 303
    l = line(3)
    sh = next(b for b in l.drawing.spec["model"]["blocks"] if b["name"] == "shutter")
    assert sh["hardware"] == [dict(item="Soft-close hinge, 0 crank (full overlay)", qty=2)]
    assert l.drawing.spec["bridge"]["cranks"] == {"shutter": "0"} and not l.drawing.spec["bridge"]["bom_error"]
    assert "Soft-close hinge, 0 crank (full overlay) (pair)" in bom_text(l.drawing.files["bom"])
    assert all(ch["ok"] for ch in job().auto), job().auto
    assert bridge.auto_ok(l.drawing) and not bridge.checked(l.drawing) and "hand check" in _why_not_ready(l)
    v = c.get(A + "/view/3").text
    assert "Soft-close hinge x2, 0 crank (full overlay)" in v and "Hinge crank for" not in v
    # no laminate: a plain reason, before the engine is asked
    from desk import aibridge
    o = load("Q-2026-10-444")
    with pytest.raises(RuntimeError, match="no laminate"):
        aibridge._bom_panels(dict(line(3).drawing.spec, swatches=[]), o, 3, j.id, engines.ENGINES_DIR)
    assert "engine change" in aibridge.bom_reason("Product 03 X: 1 shutter(s), but the hinge crank could not be found from the 3D model.")
    assert "Add the hinges" in aibridge.bom_reason("Product 03 X: blocks product with shutter(s), but no hinge is listed in its hardware list.")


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


# ---- issue #135: the hinges of a bridge drawing's shutters ------------------------------------------------------------------

def test_hinge_count_and_crank_from_the_drawing():
    """Count by height (2 up to 900, 3 up to 1600, 4 up to 2000, 5 above); crank by how the shutter sits: covers the side = 0
    (full overlay), shares a partition with the next front = 8 (half overlay), inside the sides = 16 (inset); can't tell =
    asked with a recommendation. Empty values: no height counts as 2, no shutters gives no hinge line."""
    from desk import aibridge as ab, bridgecheck as bc
    assert [bc.hinges_for(h) for h in (0, None, 900, 901, 1600, 1601, 2000, 2001, 2400)] == [2, 2, 2, 3, 3, 4, 4, 5, 5]
    assert [ab.crank_of(t) for t in ("Soft-close hinge, 0 crank (full overlay)", "hinge crank 8", "16 mm crank", "inset hinge", "Hinge", "", None, "0 crank inset")] == \
        ["0", "8", "16", "16", "", "", "", ""]
    B = lambda n, b, m="board": dict(name=n, box=b, mat=m)
    cab = [B("side_L", [0, 18, 10, 18, 450, 732]), B("side_R", [1182, 18, 10, 1200, 450, 732]), B("partition1", [793, 18, 128, 811, 432, 732]),
           B("shutter1", [0, 0, 110, 398, 18, 729]), B("handle_shutter1", [302, -10, 655, 378, 0, 689], "acc"),
           B("shutter2", [401, 0, 110, 799, 18, 729]), B("handle_shutter2", [421, -10, 655, 497, 0, 689], "acc"),
           B("shutter3", [802, 0, 110, 1200, 18, 729]), B("handle_shutter3", [822, -10, 655, 898, 0, 689], "acc")]
    plan = ab.hinge_plan(cab)
    assert [(p["name"], p["crank"], p["n"]) for p in plan] == [("shutter1", "0", 2), ("shutter2", "8", 2), ("shutter3", "0", 2)]
    inset = [B("side_L", [0, 0, 10, 18, 450, 632]), B("side_R", [382, 0, 10, 400, 450, 632]), B("shutter", [20, 0, 60, 380, 18, 476])]
    assert [p["crank"] for p in ab.hinge_plan(inset)] == ["16"]
    loose = [B("side_L", [0, 18, 10, 18, 450, 632]), B("side_R", [382, 18, 10, 400, 450, 632]), B("shutter", [30, 0, 60, 370, 18, 476])]
    p = ab.hinge_plan(loose)[0]
    assert p["crank"] == "" and p["recommend"] == "0"
    assert ab.hinge_plan(loose, chosen={"shutter": "16"})[0]["crank"] == "16"
    assert ab.hinge_plan(loose, chosen={"shutter": "banana"})[0]["crank"] == ""                     # an unknown choice is not used
    # the shutter's hardware list: old hinge items replaced, other items kept; nothing else touched
    cab[3]["hardware"] = [dict(item="Hinge", qty=9), dict(item="Shutter lock", qty=1)]
    out = ab.put_hinges(cab, plan)
    assert out[3]["hardware"] == [dict(item="Shutter lock", qty=1), dict(item="Soft-close hinge, 0 crank (full overlay)", qty=2)]
    assert "hardware" not in out[0] and cab[3]["hardware"][0]["item"] == "Hinge"                    # the input is not changed
    assert ab.hinges_missing(cab) and not ab.hinges_missing(out) and not ab.hinges_missing(out[:3])
    assert ab.hinges_missing(ab.put_hinges(loose, ab.hinge_plan(loose)))                            # crank to be confirmed
    assert ab.hinge_plan([]) == [] and ab.hinge_lines([]) == []


def test_old_bridge_drawing_without_hinges_gets_them_in_one_click():
    """Old data: a bridge drawing made before issue #135 (no hinges on its shutters, no stored sizes or crank choices) shows
    the engine's stop reason and one "Add the hinges" button. An AI change still waiting blocks it; one click lists the
    hinges with the crank the drawing shows, draws it again, makes the BOM, and needs the hand check again."""
    skip()
    j = _pedestal_request("keep it as it is")
    STATE["draw"] = dict(said="As it is", remove=[], set=[], add=[], hardware=[], sizes=[])
    c.post("%s/bridge/3/ai/%d/draw" % (A, j.id))
    j = job()
    assert j.status == "drawn", j.error
    assert all(ch["ok"] for ch in j.auto), j.auto
    reason = ("The bill of material could not be made: Product 03 Pedestal: blocks product with shutter(s), but no hinge is listed in its "
              "hardware list. (Press Add the hinges in the AI drawing box.)")
    with db.Session() as s:                                          # made by the desk before this change
        d = s.query(db.OrderLine).filter_by(no=3).one().drawing
        sp = json.loads(json.dumps(d.spec))
        sp["model"]["blocks"] = [{k: v for k, v in b.items() if k != "hardware"} for b in sp["model"]["blocks"]]
        sp["hardware"] = [dict(id="HW-01", desc="Soft-close hinge x2, crank TO BE CONFIRMED in the hand check (1 shutter; 2 up to 900 high, 3 up to 1200, 4 up to 2400) (bridge drawing, counted by the desk)", image=None)] + \
                         [h for h in sp["hardware"] if "hinge" not in h["desc"].lower()]
        for k in ("sizes", "crank_hint", "cranks"):
            sp["bridge"].pop(k, None)
        sp["bridge"].update(auto_ok=False, bom_error=reason, checked_by="Kushal Singhal")
        d.spec = sp
        jj = s.get(db.BridgeJob, j.id)
        jj.auto = [dict(ch, ok=False, note=reason) if ch["title"].startswith("Bill of material") else ch for ch in jj.auto]
        s.commit()
    v = c.get(A + "/view/3").text
    assert "no hinge is listed in its hardware list" in v and "Add the hinges" in v
    assert not _ready(line(3))
    # an AI change still waiting: no hinge fix until it is accepted or undone
    with db.Session() as s:
        t = db.AiTurn(line_id=line(3).id, typed="x", kind="change", status="trial"); s.add(t); s.commit(); tid = t.id
    assert "Accept or Undo the change first." in c.get(A + "/view/3").text
    r = c.post(A + "/bridge/3/hinges")
    assert r.status_code == 400 and "Accept or Undo" in r.text
    with db.Session() as s:
        s.get(db.AiTurn, tid).status = "undone"; s.commit()
    # one click: the crank from the drawing (it covers side_R, handle on the left), the BOM made, the tick needed again
    assert c.post(A + "/bridge/3/hinges", follow_redirects=False).status_code == 303
    l = line(3)
    sh = next(b for b in l.drawing.spec["model"]["blocks"] if b["name"] == "shutter")
    assert sh["hardware"] == [dict(item="Soft-close hinge, 0 crank (full overlay)", qty=2)]
    hw = [h["desc"] for h in l.drawing.spec["hardware"]]
    assert hw[0].startswith("Soft-close hinge x2, 0 crank (full overlay) (1 shutter; 2 up to 900 high, 3 up to 1600") and not any("TO BE CONFIRMED" in h for h in hw)
    assert [h["id"] for h in l.drawing.spec["hardware"]] == ["HW-%02d" % k for k in range(1, len(hw) + 1)]
    assert "Soft-close hinge, 0 crank (full overlay) (pair)" in bom_text(l.drawing.files["bom"])
    assert bridge.auto_ok(l.drawing) and all(ch["ok"] for ch in job().auto), job().auto
    assert not bridge.checked(l.drawing) and "hand check" in _why_not_ready(l)
    assert "Add the hinges" not in c.get(A + "/view/3").text
    assert c.post(A + "/bridge/3/hinges").status_code == 400                                  # already listed: nothing to do
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref="Q-2026-10-444").one()
        assert any("hinges listed on the AI drawing" in m.text for m in o.messages)


# ---- v5 N25 (desk #193): the AI's parts list built as boards, when the approved engines can -------------------------------

def test_parts_list_built_as_boards_and_falls_back(monkeypatch):
    """When the approved engines build a parts list as panels, the AI drawing asks for it (joints, drilling, cutting list) and
    the box says "Built as boards". If the engine refuses that parts list, it is drawn exactly as before; nothing stops."""
    skip()
    from desk import aibridge
    monkeypatch.setattr(aibridge, "has_panel_build", lambda edir: True)
    j = _pedestal_request("glass shelf in place of the shutter")
    real, seen = engines.draw, []
    def draw_(sp, key, edir=None):
        seen.append(bool(sp["model"].get("panel_build")))
        if sp["model"].get("panel_build") and len(seen) == 1:
            raise RuntimeError("parts list: shelf1 is 0 mm thick")
        return real(sp, key, edir)
    monkeypatch.setattr(engines, "draw", draw_)
    STATE["draw"] = dict(said="Glass", remove=["shutter", "handle_shutter"], set=[], hardware=[], sizes=[],
                         add=[dict(name="glass_shelf", box=[18, 40, 250, 382, 400, 258], mat="acc")])
    c.post("%s/bridge/3/ai/%d/draw" % (A, j.id))
    j = job()
    assert j.status == "drawn", j.error
    assert seen == [True, False] and not line(3).drawing.spec["model"].get("panel_build")
    assert '<span class="tag ok">Built as boards</span>' not in c.get(A + "/view/3").text     # the box (a notification may name it)
    # second time the engine takes it: kept on the drawing and said in the box
    j = _pedestal_request("glass shelf again")
    seen.clear(); seen.append("x")                                    # no refusal this time
    c.post("%s/bridge/3/ai/%d/draw" % (A, j.id))
    assert job().status == "drawn", job().error
    d = line(3).drawing
    assert d.spec["model"].get("panel_build") is True and d.spec["bridge"]["panel_build"] is True
    v = c.get(A + "/view/3").text
    assert "Built as boards" in v and 'id="partslist"' in v and "glass shelf" in v
    if line(3).drawing.files.get("parts"):                            # engines with the part map: the AI's glass shelf boxed in blue
        assert 'class="aibox"' in v and "Built by the AI: glass shelf" in v


def test_rebuild_as_boards_compare_then_replace(monkeypatch):
    """v5 N25 part 3: an AI drawing made before the board rules (old data) offers 'Rebuild as boards' when the engines have
    them; it is shown beside the current drawing first; Replace keeps the AI drawing's parts, builds them as boards, asks for
    the hand check again and puts the first ones in Approvals for Kushal's review. A sent drawing is never rebuilt; engines
    without the board rules show no button."""
    skip()
    from desk import aibridge
    monkeypatch.setattr(aibridge, "has_panel_build", lambda edir: False)       # drawn before the board rules
    j = _pedestal_request("glass shelf for the boards test")
    STATE["draw"] = dict(said="Glass", remove=["shutter", "handle_shutter"], set=[], hardware=[], sizes=[],
                         add=[dict(name="glass_shelf", box=[18, 40, 250, 382, 400, 258], mat="acc")])
    c.post("%s/bridge/3/ai/%d/draw" % (A, j.id))
    assert job().status == "drawn", job().error
    assert not line(3).drawing.spec["model"].get("panel_build")
    assert 'id="boardsbtn"' not in c.get(A + "/view/3").text                     # engines without the board rules: no button
    monkeypatch.setattr(aibridge, "has_panel_build", lambda edir: True)
    monkeypatch.setattr(aibridge, "panel_build_ok", lambda blocks: True)
    assert 'id="boardsbtn"' in c.get(A + "/view/3").text
    before = line(3).drawing.files.get("pdf")
    r = c.post("%s/aibridge/3/boards" % A)                                       # compare first: nothing replaced yet
    assert r.status_code == 200 and "the same parts built as boards" in r.text and "Replace with the boards drawing" in r.text
    assert line(3).drawing.files.get("pdf") == before and not line(3).drawing.spec["model"].get("panel_build")
    n0 = aibridge.review_count()
    c.post("%s/aibridge/3/boards" % A, data={"confirm": "1"})
    d = line(3).drawing
    assert d.spec["model"]["panel_build"] is True and d.spec["bridge"]["panel_build"] is True and d.spec["bridge"]["checked_by"] == ""
    assert "candidate" not in d.spec["bridge"] and d.engine_version == "BRIDGE"
    assert aibridge.review_count() == min(n0 + 1, aibridge.REVIEW_FIRST)
    v = c.get(A + "/view/3").text
    assert "Built as boards" in v and 'id="boardsbtn"' not in v                  # done once
    # a sent drawing is never rebuilt
    with db.Session() as s:
        l = s.query(db.OrderLine).filter_by(no=3).join(db.Order).filter(db.Order.source_ref == "Q-2026-10-444").one()
        l.drawing.spec = dict(l.drawing.spec, model=dict(l.drawing.spec["model"], panel_build=False), bridge=dict(l.drawing.spec["bridge"], panel_build=False))
        s.add(db.Revision(line_id=l.id, number="Encore-Nov-2026-09-03", rev="A", engine_version="BRIDGE", spec=l.drawing.spec, files=l.drawing.files))
        s.commit()
    assert c.post("%s/aibridge/3/boards" % A).status_code == 400


def test_parts_list_rules_for_boards():
    """Only a plain board parts list goes through the panel rules; old engines (no panel build) never get it."""
    from desk import aibridge
    b = lambda n, box, **k: dict(name=n, box=box, **k)
    ok = [b("side_L", [0, 0, 0, 18, 450, 700]), b("side_R", [382, 0, 0, 400, 450, 700]), b("handle", [10, 0, 10, 20, 5, 30], mat="acc")]
    assert aibridge.panel_build_ok(ok)
    assert not aibridge.panel_build_ok(ok[:1] + ok[2:])                                 # one board only
    assert not aibridge.panel_build_ok(ok + [b("top", [0, 0, 700, 400, 450, 760])])     # a 60 mm solid top
    assert not aibridge.panel_build_ok(ok + [b("side_L", [0, 0, 0, 18, 450, 700])])     # a name used twice
    assert not aibridge.panel_build_ok(ok + [dict(name="swing", poly=[[0, 0], [1, 1]], z=[0, 0])])
    assert not aibridge.panel_build_ok([]) and not aibridge.panel_build_ok(None)
    d = tempfile.mkdtemp(); os.makedirs(os.path.join(d, "tool"))
    open(os.path.join(d, "tool", "encore_drawing.py"), "w").write("def build_blocks(m):\n    pass\n")
    assert not aibridge.has_panel_build(d) and not aibridge.has_panel_build(os.path.join(d, "missing"))
    open(os.path.join(d, "tool", "encore_drawing.py"), "a").write("def panel_blocks(m):\n    pass\n")
    assert aibridge.has_panel_build(d)


def test_parts_table_beside_the_drawing():
    """v5 N25: the AI's parts list as a table: size, made of, edge band, which boards it joins, hardware. Old and empty data
    (no blocks, an outline, no band given) show without failing."""
    from desk import aibridge
    blocks = [dict(name="side_L", box=[0, 0, 0, 18, 450, 700]), dict(name="top", box=[18, 0, 682, 382, 450, 700], band4=["2", "0.8", "", "2"]),
              dict(name="shutter1", box=[0, -18, 0, 400, 0, 700], hardware=[dict(item="Soft-close hinge, 0 crank (full overlay)", qty=2)]),
              dict(name="leg", box=[0, 0, -100, 40, 40, 0], mat="ms"), dict(name="swing", poly=[[0, 0], [1, 1]], z=[0, 0])]
    t = {r["name"]: r for r in aibridge.parts_table(blocks)}
    assert t["side L"]["size"] == "700 x 450 x 18" and t["side L"]["band"] == "standard" and set(t["side L"]["joins"].split(", ")) == {"top", "shutter1"}
    assert t["top"]["band"] == "2 mm / 0.8 mm / none / 2 mm" and "side L" in t["top"]["joins"]
    assert t["shutter1"]["hardware"] == "Soft-close hinge, 0 crank (full overlay) x 2"
    assert t["leg"]["made"] == "MS" and t["leg"]["band"] == "" and t["leg"]["joins"] == ""     # MS part: no band, no board joints
    assert t["swing"]["size"] == ""
    assert aibridge.parts_table(None) == [] and aibridge.parts_table([]) == []


def test_ai_built_parts_boxed_in_blue():
    """v5 N25 / hard rule 2: the parts the AI added or moved are boxed in blue on the drawing page; a whole AI product boxes
    every part; old AI drawings (no marks) and drawings without a part map show none."""
    from desk import aibridge
    base = [dict(name="side_L", box=[0, 0, 0, 18, 450, 700]), dict(name="shelf1", box=[18, 0, 300, 382, 450, 318])]
    out = aibridge.apply_edits(base, dict(remove=[], set=[dict(name="shelf1", box=[18, 0, 350, 382, 450, 368])],
                                          add=[dict(name="glass_shelf", box=[18, 40, 250, 382, 400, 258], mat="acc")]))
    assert [b["name"] for b in out if b.get("ai")] == ["shelf1", "glass_shelf"] and not out[0].get("ai")
    pm = [dict(part="shelf1", view="front", box=[0.1, 0.2, 0.3, 0.22]), dict(part="side_L", view="front", box=[0.05, 0.1, 0.06, 0.5]),
          dict(part="glass_shelf", view="title", box=[0, 0, 1, 1]), dict(part="glass_shelf", view="iso", box=[0.7, 0.3, 0.8, 0.31])]
    got = aibridge.ai_boxes(out, pm)
    assert [(g["name"], g["x"], g["y"]) for g in got] == [("shelf1", 10.0, 20.0), ("glass shelf", 70.0, 30.0)]
    assert len(aibridge.ai_boxes(base, pm, "new")) == 2                        # a whole product drawn by the AI: every part
    assert aibridge.ai_boxes(base, pm) == []                                   # old AI drawing: no marks, no boxes
    assert aibridge.ai_boxes(out, None) == [] and aibridge.ai_boxes(None, pm) == []


# ---- #154 / v5 N18: an answer given in the chat is kept on the product and never asked again ---------------------------------

def test_chat_answer_kept_on_the_product_and_not_asked_again():
    skip()
    as_(KUSHAL)
    if bridge.is_bridge(line(3)):
        c.post(A + "/bridge/3/redraw", data={"confirm": "1"})
    Q_ = "Are the 2 drawers side by side or stacked?"
    STATE["plan"] = dict(questions=[dict(text=Q_, options=["Side by side", "Stacked"])], assumptions=[], summary="2 drawers over 2 shutters")
    c.post(A + "/bridge/3/ai", data={"text": "2 drawers over 2 shutters"})
    j = job()
    assert j.status == "asking"
    c.post("%s/bridge/3/ai/%d/answer" % (A, j.id), data={"k": "0", "value": "Side by side", "typed": ""})
    l = line(3)
    kept = [q for q in l.questions if q.key.startswith("chat:")]
    assert len(kept) == 1 and kept[0].text == Q_ and kept[0].answer == "Side by side" and kept[0].answered_by
    assert l.open_count == 0 or all(q.answer for q in kept)                     # a kept answer is never an open question
    assert Q_ in c.get(A + "/specify/3").text and "Side by side" in c.get(A + "/specify/3").text   # shows on the product's details
    from desk import assistant
    kn = assistant.known(l.questions)
    assert any(k["how"] == "answered in the chat" and k["answer"] == "Side by side" for k in kn)
    # a new request asking the same thing: answered from the product, not asked again
    c.post("%s/bridge/3/ai/%d/cancel" % (A, j.id))
    c.post(A + "/bridge/3/ai", data={"text": "drawer fronts 200 high"})
    j2 = job()
    from desk import aibridge as _ab
    assert j2.id != j.id and Q_ not in [q["text"] for q in _ab.open_questions(j2)], j2.questions   # v5 N30: not asked again
    assert j2.questions[0]["answer"] == "Side by side" and j2.questions[0].get("known") == "answered in the chat"
    # answered again in a later chat: the newer answer replaces the older one (one row)
    from desk import aibridge
    aibridge.keep_answer(l.id, Q_, [], "Stacked", "Anchal")
    assert [q.answer for q in line(3).questions if q.key.startswith("chat:")] == ["Stacked"]
    assert aibridge.keep_answer(l.id, "", [], "x", "A") is None and aibridge.keep_answer(l.id, Q_, [], "  ", "A") is None   # empty: nothing kept
