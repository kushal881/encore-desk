"""Read this sketch (issue #95 sketch to drawing, #103 part 6): on a client reference picture the AI reads the sketch, asks about
what it cannot read (never guesses), the designer corrects and confirms the list, then an engine product gets an AI change of its
product file (the engine draws) and anything else an AI bridge drawing; every size from the sketch is ticked off against the
drawing before it can be issued. The AI is faked (assistant._call); drawings are made by the approved engines (ENGINES_DIR).

Covers: an unreadable sketch, sizes that don't add up, an engine product (stays on the engine), a product the engine can't draw
(bridge), references stay off the portal unless ticked, a locked drawing (new revision only), empty / wrong values, old data
(products without a sketch reading), an AI change still waiting."""
import io, os, sys, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from fastapi.testclient import TestClient
from desk.app import app, load, _why_not_ready
from desk import db, engines, assistant, bridge, references, sketch

A = "/orders/Q-2026-10-444"
c = TestClient(app)
KUSHAL, ANCHAL = 1, 3
STATE = dict(sketch=None, change=None, draw=None, plan=None, compare=None)


def as_(uid):
    c.post("/logout"); c.post("/login/dev/%d" % uid)


def fake_call(system, user, schema=None):
    if schema is assistant.SKETCH_SCHEMA:
        return STATE["sketch"]
    if schema is assistant.DRAW_SCHEMA:
        return STATE["draw"]
    if schema is assistant.PLAN_SCHEMA:
        return STATE["plan"]
    if schema is assistant.COMPARE_SCHEMA:
        return STATE["compare"] or dict(lines=[])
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


def latest():
    with db.Session() as s:
        return s.query(db.SketchRead).order_by(db.SketchRead.id.desc()).first()


def upload(no, name="sketch.jpg"):
    from PIL import Image
    b = io.BytesIO(); Image.new("RGB", (400, 300), (250, 250, 250)).save(b, "JPEG")
    c.post(A + "/references", data={"line_no": str(no), "note": "client hand sketch"}, files={"file": (name, b.getvalue(), "image/jpeg")})
    with db.Session() as s:
        return s.query(db.Reference).order_by(db.Reference.id.desc()).first().id


def setup_module():
    if not engines.ENGINES_DIR:
        return
    as_(KUSHAL); c.get(A)
    with db.Session() as s:
        qs = {q.key: q.id for q in s.query(db.Question)}
    for key, val in (("note", "Black bracket"), ("size", "L1200 D450 H750"), ("shelves", "1"), ("hinge", "Right")):
        c.post("%s/answer/%d" % (A, qs[key]), data={"value": val})
    c.post(A + "/draw")


def test_old_products_and_button():
    skip()
    as_(ANCHAL)
    v = c.get(A + "/view/2").text
    assert 'id="sketchbox"' not in v and "Read this sketch" not in v          # old data: no reading, no picture yet
    upload(2)
    v = c.get(A + "/view/2").text
    assert "Read this sketch" in v and 'id="sketchbox"' not in v


def test_no_key_and_not_a_picture(monkeypatch):
    skip()
    as_(ANCHAL)
    rid = upload(2)
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    r = c.post("%s/sketch/2/%d/read" % (A, rid))
    assert r.status_code == 400 and "API key" in r.text
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    c.post(A + "/references", data={"line_no": "2"}, files={"file": ("plan.pdf", b"%PDF-1.4 x", "application/pdf")})
    with db.Session() as s:
        pdf = s.query(db.Reference).order_by(db.Reference.id.desc()).first().id
    assert c.post("%s/sketch/2/%d/read" % (A, pdf)).status_code == 400
    assert c.post("%s/sketch/3/%d/read" % (A, rid)).status_code == 404       # a sketch of another product


def test_unreadable_sketch_asks_never_guesses():
    skip()
    as_(ANCHAL)
    rid = upload(2)
    STATE["sketch"] = dict(lines=[dict(text="Width 1300", value=1300, unclear=False), dict(text="Height (smudged)", value=0, unclear=True)],
                           questions=[], assumptions=[], engine=True, summary="A cabinet")
    c.post("%s/sketch/2/%d/read" % (A, rid))
    sr = latest()
    assert sr.status == "asking" and any("smudged" in q["text"] for q in sr.questions)           # the unread line became a question
    assert c.post("%s/sketch/2/job/%d/confirm" % (A, sr.id)).status_code == 400                  # nothing drawn before the answers
    c.post("%s/sketch/2/job/%d/answer" % (A, sr.id), data={"k": 0, "value": ""})                 # an empty answer keeps it open
    assert latest().status == "asking"
    c.post("%s/sketch/2/job/%d/answer" % (A, sr.id), data={"k": 0, "typed": "750"})
    assert latest().status == "confirm"
    assert c.post("%s/sketch/2/job/%d/confirm" % (A, sr.id)).status_code == 400                  # the unread line still not corrected
    assert c.post("%s/sketch/2/job/%d/line/1" % (A, sr.id), data={"text": "", "value": "750"}).status_code == 400
    assert c.post("%s/sketch/2/job/%d/line/1" % (A, sr.id), data={"text": "Height 750", "value": "abc"}).status_code == 400
    c.post("%s/sketch/2/job/%d/line/1" % (A, sr.id), data={"text": "Height 750", "value": "750"})
    assert c.post("%s/sketch/2/job/%d/draw" % (A, sr.id)).status_code == 400                     # not confirmed yet
    assert c.post("%s/sketch/2/job/%d/confirm" % (A, sr.id), follow_redirects=False).status_code == 303
    assert latest().status == "confirmed" and latest().lines[1]["fixed_by"]
    c.post("%s/sketch/2/job/%d/cancel" % (A, sr.id))


def test_sizes_that_dont_add_up_are_asked():
    skip()
    as_(ANCHAL)
    rid = upload(2)
    STATE["sketch"] = dict(lines=[dict(text="Run: 600 + 800 = 1500 (adds up to 1400)", value=1500, unclear=False)],
                           questions=[dict(text="The parts add up to 1400 but the total says 1500. Which is right?", options=["1400", "1500"])],
                           assumptions=["Base units 580 deep"], engine=False, summary="A run")
    c.post("%s/sketch/2/%d/read" % (A, rid))
    sr = latest()
    v = c.get(A + "/view/2").text
    assert "Which is right?" in v and "Base units 580 deep" in v and 'id="sketchbox"' in v
    assert sr.status == "asking"
    c.post("%s/sketch/2/job/%d/cancel" % (A, sr.id))


def test_engine_product_stays_on_the_engine_and_compare_blocks_issue():
    skip()
    as_(ANCHAL)
    rid = upload(2)
    STATE["sketch"] = dict(lines=[dict(text="Length 1300", value=1300, unclear=False), dict(text="Hook at 777 from the left", value=777, unclear=False)],
                           questions=[], assumptions=[], engine=True, summary="The cabinet, 1300 long")
    c.post("%s/sketch/2/%d/read" % (A, rid))
    sr = latest()
    assert sr.status == "confirm"
    c.post("%s/sketch/2/job/%d/confirm" % (A, sr.id))
    STATE["change"] = dict(kind="change", said="Length 1200 -> 1300", answer="", changes=[dict(path="model.L", value="1300")])
    STATE["compare"] = dict(lines=[dict(marker=0, matches=True, asked="1300 long", drew="1300 long")])
    c.post("%s/sketch/2/job/%d/draw" % (A, sr.id))
    sr = latest()
    assert sr.status == "drawn" and sr.route == "engine" and sr.turn_id, sr.error
    assert not bridge.is_bridge(line(2))                                    # the engine draws it; no bridge drawing
    assert sr.ticks.get("0") == "drawing"                                  # 1300 is a dimension on the engine drawing
    assert "1" not in sr.ticks                                              # 777 isn't on it
    assert _why_not_ready(line(2)) == "Accept or Undo the change first"     # an AI change still waiting comes first
    assert "777" in sketch.blocking(line(2))
    v = c.get(A + "/view/2").text
    assert "Not found" in v and "I checked it" in v
    c.post("%s/sketch/2/job/%d/tick/1" % (A, sr.id))
    assert latest().ticks["1"] and not sketch.blocking(line(2))
    assert c.post("%s/sketch/2/job/%d/tick/0" % (A, 999)).status_code == 404
    with db.Session() as s:
        tid = s.query(db.AiTurn).order_by(db.AiTurn.id.desc()).first().id
    c.post("%s/view/2/ai/%d/undo" % (A, tid))


def test_product_the_engine_cannot_draw_becomes_a_bridge():
    skip()
    as_(ANCHAL)
    with db.Session() as s:
        d = s.query(db.OrderLine).filter_by(no=1).one().drawing
        d.status, d.error = "failed", "The engine cannot draw this product"
        s.commit()
    rid = upload(1)
    STATE["sketch"] = dict(lines=[dict(text="Table top 1200 x 600", value=1200, unclear=False), dict(text="Height 750", value=750, unclear=False)],
                           questions=[], assumptions=["Board 18 mm"], engine=True, summary="A plain table")
    c.post("%s/sketch/1/%d/read" % (A, rid))
    sr = latest()
    assert sr.engine is False or sr.status == "confirm"                     # no engine model to change: drawn as a bridge
    c.post("%s/sketch/1/job/%d/confirm" % (A, sr.id))
    STATE["draw"] = dict(said="Table", remove=[], set=[], hardware=[], sizes=[1200, 600, 750], add=[
        dict(name="top", box=[0, 0, 725, 1200, 600, 750], mat="board"),
        dict(name="side_L", box=[0, 0, 0, 18, 600, 725], mat="board"), dict(name="side_R", box=[1182, 0, 0, 1200, 600, 725], mat="board")])
    c.post("%s/sketch/1/job/%d/draw" % (A, sr.id))
    sr = latest()
    assert sr.status == "drawn" and sr.route == "bridge" and sr.job_id, sr.error
    assert bridge.is_bridge(line(1))
    with db.Session() as s:
        j = s.get(db.BridgeJob, sr.job_id)
    assert "Table top 1200 x 600" in j.request and "Board 18 mm" in j.request
    assert sr.ticks == {"0": "drawing", "1": "drawing"} and not sketch.blocking(line(1))


def test_sketch_stays_off_the_portal_unless_ticked():
    skip()
    with db.Session() as s:
        oid = s.query(db.Order).filter_by(source_ref="Q-2026-10-444").one().id
    assert all(not r.show_client for r in references.listed(oid, client=True)) and references.listed(oid, client=True) == []


def test_locked_drawing_needs_a_new_revision(monkeypatch):
    skip()
    as_(ANCHAL)
    rid = upload(2)
    monkeypatch.setattr(bridge, "_locked", lambda o, l: "Rev A is approved by the client and locked.")
    r = c.post("%s/sketch/2/%d/read" % (A, rid))
    assert r.status_code == 400 and "new revision" in r.text
