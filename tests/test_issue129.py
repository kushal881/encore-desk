"""Issue #129: the desk reads every line of the description and asks only what a drawing needs.
Every line gets a status (read / set aside with the reason / not understood); a line not understood is asked back in its own
words; an all-drawer storage is never asked about shelves and is drawn by the engine's drawer cabinet (storage_combo); outside
what that draws it goes to an AI bridge drawing with an engine request. Also: old data, an AI change waiting, an approved
(locked) drawing, an empty description. The sample order is written for this test only and removed after."""
import os, sys, tempfile, json
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from fastapi.testclient import TestClient
from desk.app import app, load, _why_not_ready, _ready
from desk import db, engines, spec, reading
from desk.reading import read_line, account, line_notes, storage_parts
from desk.sources import sample

REF = "TEST-129"
A = "/orders/" + REF
GLASS = "With glass top"
LINES = [
    ("Storage Drawer Cabinet (4 drawers)", "Size: L450 D450 H750mm\nLaminate: Laurel Oak Dark 3416\n" + GLASS + "\nDelivery: Gurugram\nInstallation extra"),
    ("Storage ESP 02", "Size: L900 D450 H750mm\nDrawers only"),
    ("Storage ESP 03", "Size: L1200 D450 H750mm\n2 shutters with 2 shelves\nLaminate: Laurel Oak Dark 3416"),
    ("Storage ESP 04 (Size: L900 D450 H750mm)", ""),
    ("Storage Drawer Unit", "Size: L450 D450 H750mm\n8 drawers\nLaminate: Laurel Oak Dark 3416"),
    ("Storage ESP 06", "Size: L900 D450 H750mm\n2 drawers over 2 shutters"),
    ("Storage ESP 07", "Size: L1200 D450 H750mm\n2 shutters, 1 shelf\nLaminate: Laurel Oak Dark 3416\n" + GLASS),
]
c = TestClient(app)


@pytest.fixture(autouse=True, scope="module")
def order():
    path = os.path.join(sample.HERE, REF + ".json")
    json.dump(dict(source="sample", ref=REF, job_order="", date="2026-12-01", salesperson="Anchal Dawar",
                   client=dict(name="Test 129", contact="Mr Test"), delivery=["Gurugram"],
                   lines=[dict(no=i + 1, qty=1, unit="PCS", name=n, description=d) for i, (n, d) in enumerate(LINES)]),
              open(path, "w", encoding="utf-8"))
    c.post("/login/dev/1")
    c.get(A)
    try:
        yield
    finally:
        os.remove(path)


def _line(no):
    return next(x for x in load(REF).lines if x.no == no)


def _q(no, key):
    with db.Session() as s:
        lid = s.query(db.OrderLine).filter_by(no=no).one().id
        return s.query(db.Question).filter_by(line_id=lid, key=key).first()


def _need_engines():
    if not engines.ENGINES_DIR or "storage_combo" not in open(os.path.join(engines.ENGINES_DIR, "tool", "encore_drawing.py"), encoding="utf-8").read():
        pytest.skip("needs the approved engines with the drawer cabinet (storage_combo)")


# ---- the reading rules ------------------------------------------------------------------------------------------------------

def test_all_drawer_storage_asks_no_shelves():
    r = read_line(*LINES[0])
    assert "shelves" not in [q["key"] for q in r["questions"]] and r["storage"]["drawers"] == 4
    assert spec.variant("storage", LINES[0][0], r["fields"], LINES[0][1]) == "drawers"
    r = read_line(*LINES[1])                                     # drawers, count not given: the count is asked, never shelves
    assert [q["key"] for q in r["questions"]] == ["drawers"]
    r = read_line(*LINES[2])                                     # shutters, and the description gives the shelves: nothing asked
    assert r["questions"] == [] and r["storage"]["shelves"] == 2
    # shutters (hinges), description silent about shelves: asked as before
    assert "shelves" in [q["key"] for q in read_line("Storage ESP 01", "Size: L1200 D450 H750mm\nHardware: Lock, Soft Close Hinges")["questions"]]
    assert storage_parts("Storage", "Size: L900 D450 H750\nDrawers")["drawers"] is None        # a size is never a count (H750)


def test_line_not_understood_is_asked_in_its_own_words():
    r = read_line(*LINES[0])
    x = next(x for x in r["lines"] if x["text"] == GLASS)
    assert x["status"] == "unclear" and x["key"]
    q = next(q for q in r["questions"] if q["key"] == x["key"])
    assert q["text"] == 'What does this line mean? "%s"' % GLASS
    assert q["options"] == ["Frame", "Finish", "Hardware", "Size", "Something else", "Ignore this line"]
    # an unknown label is asked too; a known label with an unreadable value is not asked twice (the size question covers it)
    r = read_line("Storage ESP 09", "Colour: Grey\nSize: big")
    assert [x["status"] for x in r["lines"]] == ["unclear", "unclear"]
    assert [q["key"] for q in r["questions"]].count(reading.line_key("Colour: Grey")) == 1
    assert reading.line_key("Size: big") not in [q["key"] for q in r["questions"]] and "size" in [q["key"] for q in r["questions"]]


def test_every_line_has_a_status():
    o = sample.SampleSource().get_order("Q-2026-10-444")
    for n, d in [(l.name, l.description) for l in o.lines] + LINES:
        r = read_line(n, d)
        texts = [s.strip() for s in d.splitlines() if s.strip()]
        assert [x["text"] for x in r["lines"]] == texts
        assert all(x["status"] in ("read", "set_aside", "unclear") and x["said"] for x in r["lines"])
    r = read_line(*LINES[0])
    st = {x["text"]: (x["status"], x["said"]) for x in r["lines"]}
    assert st["Delivery: Gurugram"] == ("set_aside", "delivery: not part of the drawing")
    assert st["Installation extra"][0] == "set_aside" and "installation" in st["Installation extra"][1]
    assert st["Size: L450 D450 H750mm"] == ("read", "size L450 D450 H750")
    # the sample order: nothing new is asked (every line there is read)
    assert [[q["key"] for q in read_line(l.name, l.description)["questions"]] for l in o.lines] == [["note"], ["size", "shelves"], ["hinge"]]
    assert read_line(o.lines[1].name, o.lines[1].description)["area"] == "Office Block"


def test_empty_description():
    r = read_line(*LINES[3])
    assert r["lines"] == [] and r["size"] == (900, 450, 750)
    assert [q["key"] for q in r["questions"]] == ["shelves"]   # no line questions; shelves: the cabinet has shutters
    assert read_line("Storage", None)["lines"] == [] and account(read_line("Storage", None), []) == []


def test_answers_go_into_the_drawing_notes():
    r = read_line(*LINES[0])
    k = reading.line_key(GLASS)
    assert line_notes(r, {k: "Finish"}) == ["FINISH: " + GLASS]
    assert line_notes(r, {k: "Ignore this line"}) == []
    assert line_notes(r, {k: "Something else"}) == [GLASS] and line_notes(r, {k: "toughened glass 8mm"}) == [GLASS + " (toughened glass 8mm)"]
    w = read_line("Workstation", "Size: L1200 D600 H750\nNote : Glass D in Black Colour")
    assert line_notes(w, {"note": "Black bracket"}) == ["NOTE: Glass D in Black Colour - Black bracket"]


# ---- through the desk -------------------------------------------------------------------------------------------------------

def test_specify_box_and_drawer_cabinet():
    _need_engines()
    v = c.get(A + "/specify/1").text
    assert 'id="described"' in v and "How many shelves inside?" not in v
    assert "What does this line mean? &#34;%s&#34;" % GLASS in v or 'What does this line mean? "%s"' % GLASS in v
    assert "Not understood" in v and "Set aside" in v and "delivery: not part of the drawing" in v
    assert "drawer cabinet (storage_combo, drawers)" in v
    assert 'id="described"' not in c.get(A + "/specify/4").text                  # no description: the box is hidden
    # answered "Finish": in the drawing notes; the engine draws the drawer cabinet with 4 drawers
    c.post("%s/answer/%d" % (A, _q(1, reading.line_key(GLASS)).id), data={"value": "Finish", "back": "specify"})
    c.post(A + "/draw", data={"no": 1})
    l = _line(1)
    assert l.drawing.status == "preview", l.drawing.error
    m = l.drawing.spec["model"]
    assert m["type"] == "storage_combo" and m["bays"] == [dict(type="drawers", w=450, drawers=4, lock=True)] and "shelves" not in m
    assert "FINISH: " + GLASS in l.drawing.spec["notes"]
    assert all(ch["ok"] for ch in l.drawing.files["checks"])
    st = {x["text"]: x for x in l.desc_lines}
    assert st[GLASS]["status"] == "read" and "in the drawing notes" in st[GLASS]["said"]
    # shelves given in the description are drawn
    c.post(A + "/draw", data={"no": 3})
    l = _line(3)
    assert l.drawing.status == "preview", l.drawing.error
    assert l.drawing.spec["model"]["shelves"] == 2


def test_out_of_range_goes_to_bridge_with_engine_request():
    _need_engines()
    c.post(A + "/draw", data={"no": 5})                         # 8 drawers in 750 high: fronts too low
    c.post("%s/answer/%d" % (A, _q(6, "shelves").id), data={"value": "1"})   # shutters, shelves not given: asked
    c.post(A + "/draw", data={"no": 6})                         # 2 drawers over 2 shutters: the engine's console now (engines #63)
    l = _line(5)
    assert l.drawing.status == "failed" and "Ask the AI to draw it" in l.drawing.error
    if os.path.exists(os.path.join(engines.ENGINES_DIR, "templates", "item_console_drawers_over_shutters.json")):
        assert _line(6).drawing.status == "preview" and _line(6).drawing.spec["model"]["type"] == "console", _line(6).drawing.error
        want = ["Storage Drawer Unit"]
    else:                                                       # older approved engines: still the AI drawing + request
        assert _line(6).drawing.status == "failed"
        want = ["Storage Drawer Unit", "Storage ESP 06"]
    c.post(A + "/draw", data={"no": 5})                         # drawn again: no second request
    with db.Session() as s:
        rq = s.query(db.EngineRequest).filter_by(order_ref=REF).all()
        assert sorted(r.product for r in rq) == want
        assert "8 drawers" in next(r.text for r in rq if r.product == "Storage Drawer Unit")


def test_something_else_needs_the_hand_check():
    _need_engines()
    q = _q(7, reading.line_key(GLASS))
    c.post("%s/answer/%d" % (A, q.id), data={"value": "Something else", "back": "specify"})
    c.post(A + "/draw", data={"no": 7})
    l = _line(7)
    assert l.drawing.status == "preview", l.drawing.error
    assert GLASS in l.drawing.spec["notes"]
    assert [x.id for x in l.hand_check] == [q.id] and not _ready(l) and "hand check" in _why_not_ready(l)
    v = c.get(A + "/specify/7").text
    assert "Check by hand before issue" in v and "/specify/7/linecheck/%d" % q.id in v
    c.post(A + "/specify/7/linecheck/%d" % q.id)
    l = _line(7)
    assert l.hand_check == [] and "hand check" not in _why_not_ready(l)
    assert "Checked by hand by Kushal Singhal" in c.get(A + "/specify/7").text


# ---- earlier data, a waiting AI change, an approved drawing -----------------------------------------------------------------

def test_old_data_from_an_earlier_version():
    """An order read by the earlier desk: a shelf question on the all-drawer storage and no line questions. After the update the
    unanswered shelf question goes, the line question is added as new since the update, and answers already given stay."""
    with db.Session() as s:
        l1 = s.query(db.OrderLine).filter_by(no=2).one()
        s.query(db.Question).filter_by(line_id=l1.id).delete()
        s.add(db.Question(line_id=l1.id, key="shelves", text="How many shelves inside?", options=["0", "1", "2"]))
        s.add(db.Question(line_id=l1.id, key="drawers", text="This storage is all drawers. How many drawers?", options=["2", "3", "4"],
                          answer="3", answered_by="Old Desk"))
        l4 = s.query(db.OrderLine).filter_by(no=4).one()
        s.query(db.Question).filter_by(line_id=l4.id).delete()
        s.add(db.Question(line_id=l4.id, key="shelves", text="How many shelves inside?", options=["0", "1", "2"], answer="1", answered_by="Old Desk"))
        s.commit()
    l = _line(2)
    assert [(q.key, q.answer) for q in l.questions] == [("drawers", "3")]             # stale shelf question gone; answer kept
    l = _line(4)
    assert [(q.key, q.answer, q.answered_by) for q in l.questions] == [("shelves", "1", "Old Desk")]   # never reset
    # a line question added after the update is marked so
    with db.Session() as s:
        lid = s.query(db.OrderLine).filter_by(no=1).one().id
        s.query(db.Question).filter_by(line_id=lid).delete(); s.commit()
    load(REF)
    q = _q(1, reading.line_key(GLASS))
    assert q.since == "update" and q.answer == ""
    assert "New since the update" in c.get(A + "/specify/1").text
    # a drawing made by the earlier desk (no notes, a shutter cabinet) still opens and is not changed by reading it
    with db.Session() as s:
        line = s.query(db.OrderLine).filter_by(no=1).one()
        line.drawing = line.drawing or db.Drawing(status="preview", spec={}, files={})
        line.drawing.spec = dict(line.drawing.spec or {}, model=dict(type="cabinet", L=450, D=450, H=750, shelves=1))
        line.drawing.spec.pop("notes", None); s.commit()
    assert c.get(A + "/specify/1").status_code == 200
    assert _line(1).drawing.spec["model"]["type"] == "cabinet"


def test_ai_change_waiting_is_left_alone():
    _need_engines()
    with db.Session() as s:
        lid = s.query(db.OrderLine).filter_by(no=3).one().id
        d = s.query(db.OrderLine).filter_by(no=3).one().drawing
        before = json.dumps(d.spec, sort_keys=True)
        s.add(db.AiTurn(line_id=lid, typed="three shelves", kind="change", said="Shelves 2 -> 3", values={"model.shelves": 3},
                        status="trial", spec=dict(d.spec, model=dict(d.spec["model"], shelves=3))))
        s.commit()
    l = _line(3)
    assert l.ai_waiting and _why_not_ready(l) == "Accept or Undo the change first"
    assert c.get(A + "/specify/3").status_code == 200
    with db.Session() as s:
        lid = s.query(db.OrderLine).filter_by(no=3).one().id
        assert s.query(db.AiTurn).filter_by(line_id=lid).one().status == "trial"
        assert json.dumps(s.query(db.OrderLine).filter_by(no=3).one().drawing.spec, sort_keys=True) == before


def test_approved_drawing_gets_no_new_questions():
    """Product 7 issued and approved by the client before the update: its line question is not asked again, its answers and its
    issued revision do not change; the box still lists the line."""
    _need_engines()
    with db.Session() as s:
        line = s.query(db.OrderLine).filter_by(no=7).one()
        o = s.get(db.Order, line.order_id)
        r = db.Revision(line_id=line.id, number="Encore-Dec-2026-00-07", rev="A", engine_version=line.drawing.engine_version,
                        spec=line.drawing.spec, files=line.drawing.files, issued_by="Kushal Singhal")
        s.add(r); s.flush()
        s.add(db.Approval(order_id=o.id, revision_id=r.id, outcome="approved", name="Mr Test", how="email"))
        s.query(db.Question).filter_by(line_id=line.id, key=reading.line_key(GLASS)).delete()
        s.add(db.Question(line_id=line.id, key="shelves", text="How many shelves inside?", options=["0", "1", "2"]))   # old, unanswered
        spec_before = json.dumps(r.spec, sort_keys=True)
        s.commit()
    l = _line(7)
    assert reading.line_key(GLASS) not in [q.key for q in l.questions] and l.hand_check == []
    assert "shelves" in [q.key for q in l.questions]                                      # an issued product's questions stay as they were
    x = next(x for x in l.desc_lines if x["text"] == GLASS)
    assert x["status"] == "unclear" and "not asked: this product is issued" in x["said"]
    assert 'id="described"' in c.get(A + "/specify/7").text
    with db.Session() as s:
        assert json.dumps(s.query(db.Revision).filter_by(line_id=l.id).one().spec, sort_keys=True) == spec_before
