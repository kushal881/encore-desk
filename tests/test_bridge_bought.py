"""Issue #142 (found on the live desk, 1 Dec 2026, Q-2026-10-444 Product 3, AI bridge "glass shelf behind the shutter"):

1. Every bought-in item the AI bridge draws (glass shelf, LED, supports it assumed, handles, drawer channels) is written to the
   part's own hardware list with size and quantity, like the hinges of #135, so the check "Hardware list follows the drawing"
   passes and the engine's bill of material lists them.
2. The assistant and the bridge read the product's answered questions (and confirmed changes) first and never ask an answered
   one again ("Which side is the shutter hinged?" answered Left).

The four standing cases: old data (a bridge drawing / an open request from before this change), an AI change still waiting,
an approved (locked) drawing, an empty or missing value. The AI is faked (assistant._call); the approved engines draw."""
import os, sys, tempfile, json
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from fastapi.testclient import TestClient
from desk.app import app, load, _ready
from desk import db, engines, assistant, bridge, aibridge, bridgecheck

A = "/orders/Q-2026-10-444"
c = TestClient(app)
KUSHAL = 1
STATE = dict(plan=None, draw=None, change=None, prompts=[])
GLASS = dict(name="shelf", box=[18, 40, 250, 382, 402, 256], mat="acc")        # 364 x 362 x 6: the glass shelf behind the shutter


def as_(uid):
    c.post("/logout"); c.post("/login/dev/%d" % uid)


def fake_call(system, user, schema=None):
    STATE["prompts"].append(user if isinstance(user, str) else json.dumps(user))
    if schema is assistant.PLAN_SCHEMA:
        return STATE["plan"]
    if schema is assistant.DRAW_SCHEMA:
        return STATE["draw"]
    if schema is assistant.COMPARE_SCHEMA:
        return dict(lines=[])
    return STATE["change"]


@pytest.fixture(autouse=True)
def ai(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setattr(assistant, "_call", fake_call)


def skip():
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")


def line(no):
    return next(l for l in load("Q-2026-10-444").lines if l.no == no)


def job():
    with db.Session() as s:
        return s.query(db.BridgeJob).order_by(db.BridgeJob.id.desc()).first()


def bom_text(path):
    import openpyxl
    wb = openpyxl.load_workbook(path)
    return " | ".join(str(v) for ws in wb.worksheets for r in ws.iter_rows(values_only=True) for v in r if v is not None)


def setup_module():
    if not engines.ENGINES_DIR:
        return
    as_(KUSHAL); c.get(A)
    vals = {"note": "Black bracket", "size": "L1200 D450 H750", "shelves": "1", "hinge": "Left"}
    with db.Session() as s:
        qs = [(q.id, q.key) for q in s.query(db.Question)]
    for qid, key in qs:
        c.post("%s/answer/%d" % (A, qid), data={"value": vals.get(key, "1")})
    c.post(A + "/draw")


def _request(text, questions=()):
    as_(KUSHAL)
    if bridge.is_bridge(line(3)):
        c.post(A + "/bridge/3/redraw", data={"confirm": "1"})
    STATE["plan"] = dict(questions=list(questions), assumptions=[], summary=text)
    c.post(A + "/bridge/3/ai", data={"text": text})
    return job()


# ---- 1. bought-in items on each part's own hardware list ---------------------------------------------------------------------

def test_bought_in_items_are_on_their_parts_with_size_and_quantity():
    """The live case: a 6 mm shelf the AI drew as an accessory (named only "shelf") is the glass shelf; it goes on its own list
    with its size, the supports it needs (not drawn) are listed as assumed, and the sheet list passes the check."""
    blocks = [dict(name="side_L", box=[0, 0, 0, 18, 450, 650], mat="board"), GLASS,
              dict(name="led_profile", box=[40, 20, 470, 360, 30, 480], mat="acc"),
              dict(name="drawer_front1", box=[0, 0, 480, 400, 18, 650], mat="board"), dict(name="handle_drawer1", box=[150, -10, 600, 250, 0, 610], mat="acc")]
    reply = dict(said="Glass shelf behind the shutter", hardware=[dict(item="Toughened glass shelf 6 mm", qty=1)])
    per, lines, assumed, _ = aibridge.bought_in(blocks, (), reply, "glass shelf behind the shutter")
    assert per["shelf"] == [dict(item="Glass shelf 364 x 362, 6 mm thick", qty=1),
                            dict(item=aibridge.GLASS_SUPPORT, qty=4)], per
    assert per["led_profile"] == [dict(item="LED profile 10 x 10, length 320 mm", qty=1), dict(item="LED driver (to suit the LED profile)", qty=1)]
    assert per["drawer_front1"] == [dict(item="Drawer channel", qty=1, unit="pairs")] and per["handle_drawer1"] == [dict(item="Handle", qty=1)]
    assert assumed == ["%s: 4 per glass shelf (not drawn)" % aibridge.GLASS_SUPPORT]
    out = aibridge.put_bought(blocks, per)
    assert out[1]["hardware"][0]["item"].startswith("Glass shelf 364 x 362") and "hardware" not in blocks[1]   # the input is not changed
    assert not aibridge.bought_missing(out) and aibridge.bought_missing(blocks)
    hw = [h["desc"] for h in aibridge.bridge_hardware([], out, reply, (), request="glass shelf behind the shutter")]
    assert any(h.startswith("Glass shelf 364 x 362, 6 mm thick x1 (as drawn)") for h in hw), hw
    assert any(h.startswith("Glass shelf support stud (glass grip) x4 (4 per glass shelf, ASSUMED)") for h in hw), hw
    assert not any(h.startswith("Toughened glass shelf 6 mm x1") for h in hw), hw            # the AI's own line is not listed twice
    assert bridgecheck.hardware_listed(out, dict(hardware=[dict(desc=h) for h in hw]))["ok"]
    # the line the live desk had ("Shelf 390 x 362 x 6") now counts as listed; a list without it still fails
    one = [dict(name="shelf", box=[0, 40, 250, 390, 402, 256], mat="acc")]
    assert bridgecheck.hardware_listed(one, dict(hardware=[dict(desc="Shelf 390 x 362 x 6 x1 (as drawn)")]))["ok"]
    bad = bridgecheck.hardware_listed(one, dict(hardware=[dict(desc="Shelf pins x4")]))
    assert not bad["ok"] and "Shelf 390 x 362 x 6 is drawn but not on the hardware list" in bad["note"]


def test_supports_as_the_ai_named_them_or_drawn():
    """Supports the AI listed are split over the glass shelves; supports it drew are listed as drawn (nothing assumed)."""
    two = [dict(name="glass_shelf1", box=[18, 40, 250, 382, 400, 258], mat="acc"), dict(name="glass_shelf2", box=[18, 40, 400, 382, 400 + 360, 408], mat="acc")]
    per, lines, assumed, _ = aibridge.bought_in(two, (), dict(hardware=[dict(item="Glass stud 5 mm", qty=7)]))
    assert [h for h in per["glass_shelf1"] if "stud" in h["item"]] == [dict(item="Glass stud 5 mm", qty=4)]
    assert [h for h in per["glass_shelf2"] if "stud" in h["item"]] == [dict(item="Glass stud 5 mm", qty=3)]
    assert assumed == [] and any(l.startswith("Glass stud 5 mm x7 (as the AI listed them)") for l in lines)
    drawn = two[:1] + [dict(name="glass_support_%d" % k, box=[18 + 20 * k, 40, 242, 28 + 20 * k, 50, 250], mat="acc") for k in range(4)]
    per, lines, assumed, _ = aibridge.bought_in(drawn, ())
    assert assumed == [] and per["glass_support_0"] == [dict(item="Glass support 10 x 10 x 8", qty=1)]
    assert not any("ASSUMED" in l for l in lines)
    # a 6 mm accessory shelf with no word of glass anywhere is not called glass (never guessed)
    per, _, assumed, _ = aibridge.bought_in([GLASS], (), dict(said="A thin shelf", hardware=[]))
    assert per["shelf"] == [dict(item="Shelf 364 x 362 x 6", qty=1)] and assumed == []


def test_glass_shelf_bridge_passes_the_hardware_check_and_the_bom_lists_it():
    skip()
    j = _request("glass shelf behind the shutter")
    assert j.status == "ready"
    STATE["draw"] = dict(said="Glass shelf behind the shutter", remove=[], set=[], add=[GLASS],
                         hardware=[dict(item="Toughened clear glass shelf 6 mm", qty=1)], sizes=[])
    c.post("%s/bridge/3/ai/%d/draw" % (A, j.id))
    j = job()
    assert j.status == "drawn", j.error
    checks = {ch["title"]: ch for ch in j.auto}
    assert checks["Hardware list follows the drawing"]["ok"], checks["Hardware list follows the drawing"]
    assert checks["Bill of material matches the drawing"]["ok"], checks["Bill of material matches the drawing"]
    l = line(3)
    blocks = {b["name"]: b for b in l.drawing.spec["model"]["blocks"]}
    assert blocks["shelf"]["hardware"] == [dict(item="Glass shelf 364 x 362, 6 mm thick", qty=1), dict(item=aibridge.GLASS_SUPPORT, qty=4)]
    assert any("hinge" in h["item"].lower() for h in blocks["shutter"]["hardware"])            # #135's hinges stay
    bt = bom_text(l.drawing.files["bom"])
    assert "Glass shelf 364 x 362, 6 mm thick" in bt and aibridge.GLASS_SUPPORT in bt and "Drawer channel" in bt
    assert l.drawing.spec["bridge"]["bought"] is True
    assert "%s: 4 per glass shelf (not drawn)" % aibridge.GLASS_SUPPORT in l.drawing.spec["bridge"]["assumed"]
    v = c.get(A + "/view/3").text
    assert "Add the bought-in items" not in v and "Glass shelf 364 x 362, 6 mm thick" in v


# ---- 2. answered questions are never asked again -------------------------------------------------------------------------------

def test_known_answers_and_empty_values():
    qs = [dict(key="hinge", text="Which side is the shutter hinged?", answer="Left"), dict(key="shelves", text="How many shelves inside?", answer="  "),
          dict(key="note", text="The note says x", answer=None)]
    k = assistant.known(qs, {})
    assert k == [dict(key="hinge", text="Which side is the shutter hinged?", answer="Left", how="answered on Specify")]   # empty answers are not known
    assert assistant.known([], None) == [] and assistant.known(None, {"hinge": ""}) == []
    assert assistant.known(qs, {"hinge": "right"})[0]["answer"] == "Right"                       # a confirmed change is newer
    for t in ("Which side should the shutter be hinged?", "Hinge side: left or right?", "Which side is the shutter hinged?"):
        assert assistant.answered_by(t, k), t
    assert assistant.answered_by("Which hinge crank: 0, 8 or 16?", k) is None
    keep, done = assistant.drop_answered([dict(text="Which side should the shutter be hinged", options=["Left", "Right"]), dict(text="Glass type?", options=[])], k)
    assert [q["text"] for q in keep] == ["Glass type?"] and done[0]["answer"] == "Left" and done[0]["known"] == "answered on Specify"


def test_assistant_does_not_ask_the_hinge_side_again(monkeypatch):
    product = dict(product="Product 3", name="Pedestal", family="pedestal", qty=1, issued="not issued")
    # no answer yet: the desk asks (as before)
    r = assistant.ask("glass shelf behind the shutter, near the hinge", product, {}, [], "")
    assert r["kind"] == "cannot" and r["answer"].startswith("Which side should the shutter be hinged")
    # answered Left on Specify: never asked again; the AI gets the answer and an AI reply that asks it anyway is answered
    product["answered"] = [dict(key="hinge", text="Which side is the shutter hinged?", answer="Left", how="answered on Specify")]
    STATE["change"], STATE["prompts"] = dict(kind="cannot", said="", changes=[], answer="Which side should the shutter be hinged: left or right?"), []
    r = assistant.ask("glass shelf behind the shutter, near the hinge", product, {}, [], "")
    assert "Which side" not in r["answer"] and "hinged on the left (answered on Specify)" in r["answer"], r
    assert "ALREADY ANSWERED (use these answers; never ask them again): Which side is the shutter hinged? -> Left" in STATE["prompts"][-1]
    # without the AI key too
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    r = assistant.ask("near the hinge", product, {}, [], "")
    assert r["kind"] == "answer" and "hinged on the left" in r["answer"]
    assert assistant.ask("hinge right", product, {}, [], "")["values"] == {"hinge": "right"}   # a change of side still works


def test_bridge_does_not_ask_an_answered_question():
    skip()
    assert any(q.key == "hinge" and q.answer == "Left" for q in line(3).questions)
    STATE["prompts"] = []
    j = _request("glass shelf behind the shutter", [dict(text="Which side should the shutter be hinged?", options=["Left", "Right"], assume="Left")])
    assert "ALREADY ANSWERED" in STATE["prompts"][-1] and "Left" in STATE["prompts"][-1]
    assert j.status == "ready" and aibridge.open_questions(j) == []
    assert j.questions[0]["answer"] == "Left" and j.questions[0]["known"] == "answered on Specify"
    v = c.get(A + "/view/3").text
    assert "Draw the bridge drawing" in v and "(answered on Specify)" in v and "/ai/%d/answer" % j.id not in v
    # the answer goes to the AI with the drawing request
    STATE["draw"], STATE["prompts"] = dict(said="Glass", remove=[], set=[], add=[GLASS], hardware=[], sizes=[]), []
    c.post("%s/bridge/3/ai/%d/draw" % (A, j.id))
    assert job().status == "drawn", job().error
    assert "Which side should the shutter be hinged? -> Left" in STATE["prompts"][-1]


def test_old_open_request_gets_the_known_answer():
    """Old data: a request made before this change still asks the hinge side; the Bridge box answers it from Specify."""
    skip()
    j = _request("a glass shelf", [dict(text="Glass type?", options=["Clear"], assume="Clear")])
    with db.Session() as s:
        jj = s.get(db.BridgeJob, j.id)
        jj.questions = [dict(text="Which side should the shutter be hinged?", options=["Left", "Right"], answer="", assumed=False)]
        jj.status = "asking"; s.commit()
    v = c.get(A + "/view/3").text
    assert job().status == "ready" and job().questions[0]["answer"] == "Left"
    assert "Draw the bridge drawing" in v and "/ai/%d/answer" % j.id not in v
    c.post("%s/bridge/3/ai/%d/cancel" % (A, j.id))


# ---- the standing cases on drawings ------------------------------------------------------------------------------------------

def _old_glass_bridge():
    """A glass-shelf bridge drawing as the live desk made it before this change: no bought-in items on the blocks, the sheet's
    "Shelf ... (as drawn)" line, no "bought" mark, the hardware check failed."""
    j = _request("glass shelf behind the shutter")
    STATE["draw"] = dict(said="Glass shelf", remove=[], set=[], add=[GLASS], hardware=[], sizes=[])
    c.post("%s/bridge/3/ai/%d/draw" % (A, j.id))
    note = "Shelf 364 x 362 x 6 is drawn but not on the hardware list"
    with db.Session() as s:
        d = s.query(db.OrderLine).filter_by(no=3).one().drawing
        sp = json.loads(json.dumps(d.spec))
        sp["model"]["blocks"] = [dict(b, hardware=[h for h in b.get("hardware") or [] if "hinge" in h["item"].lower()]) if b.get("hardware") else b
                                 for b in sp["model"]["blocks"]]
        sp["hardware"] = [h for h in sp["hardware"] if "glass" not in h["desc"].lower()] + [
            dict(id="", desc="Shelf 364 x 362 x 6 x1 (as drawn) (bridge drawing, counted by the desk)", image=None)]
        sp["bridge"].pop("bought", None)
        sp["bridge"]["auto_ok"] = False
        d.spec = sp
        jj = s.get(db.BridgeJob, j.id)
        jj.auto = [dict(ch, ok=False, note=note) if ch["title"] == "Hardware list follows the drawing" else ch for ch in jj.auto]
        s.commit()
    return job()


def test_old_bridge_drawing_gets_its_bought_in_items_in_one_click_ai_change_waiting_first():
    skip()
    _old_glass_bridge()
    v = c.get(A + "/view/3").text
    assert "Add the bought-in items" in v and "leaves them out" in v and not _ready(line(3))
    # an AI change still waiting: refused, nothing changes
    with db.Session() as s:
        t = db.AiTurn(line_id=line(3).id, typed="x", kind="change", status="trial"); s.add(t); s.commit(); tid = t.id
    before = json.dumps(line(3).drawing.spec, sort_keys=True)
    r = c.post(A + "/bridge/3/hinges")
    assert r.status_code == 400 and "Accept or Undo" in r.text
    assert json.dumps(line(3).drawing.spec, sort_keys=True) == before
    with db.Session() as s:
        s.get(db.AiTurn, tid).status = "undone"; s.commit()
    # one click: listed on each part, the sheet line with the size, the BOM made, checks pass, the hand check needed again
    assert c.post(A + "/bridge/3/hinges", follow_redirects=False).status_code == 303
    l = line(3)
    sh = next(b for b in l.drawing.spec["model"]["blocks"] if b["name"] == "shelf")
    assert sh["hardware"][0] == dict(item="Glass shelf 364 x 362, 6 mm thick", qty=1)
    hw = [h["desc"] for h in l.drawing.spec["hardware"]]
    assert not any(h.startswith("Shelf 364 x 362 x 6") for h in hw) and any(h.startswith("Glass shelf 364 x 362, 6 mm thick x1") for h in hw), hw
    assert "Glass shelf 364 x 362, 6 mm thick" in bom_text(l.drawing.files["bom"])
    assert all(ch["ok"] for ch in job().auto), job().auto
    assert l.drawing.spec["bridge"]["bought"] is True and not bridge.checked(l.drawing)
    assert "Add the bought-in items" not in c.get(A + "/view/3").text


def test_approved_drawing_never_changes():
    skip()
    j = _request("glass shelf behind the shutter")
    STATE["draw"] = dict(said="Glass shelf", remove=[], set=[], add=[GLASS], hardware=[], sizes=[])
    c.post("%s/bridge/3/ai/%d/draw" % (A, j.id))
    assert c.post(A + "/bridge/3/check", follow_redirects=False).status_code == 303
    c.post(A + "/issue", data={"folder_no": "6", "nos": "3", "back": "issue"})
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref="Q-2026-10-444").one()
        r = s.query(db.Revision).join(db.OrderLine).filter(db.OrderLine.no == 3).one()
        s.add(db.Approval(order_id=o.id, revision_id=r.id, outcome="approved", name="Mr Singh", how="phone", note="ok")); s.commit()
        before = (json.dumps(r.spec, sort_keys=True), dict(r.files or {}))
    r_ = c.post(A + "/bridge/3/hinges")
    assert r_.status_code == 400
    r_ = c.post(A + "/bridge/3/ai", data={"text": "add a glass shelf"})
    assert r_.status_code == 400 and "locked" in r_.text
    with db.Session() as s:
        r = s.query(db.Revision).join(db.OrderLine).filter(db.OrderLine.no == 3).one()
        assert (json.dumps(r.spec, sort_keys=True), dict(r.files or {})) == before
