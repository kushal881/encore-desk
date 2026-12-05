"""Issue #144 (follow-up to #129, seen on the live desk 1 Dec 2026):
1. each hardware item keeps its own adjective: "Telescopic channel Normal, Hinges (Soft close), ..." is normal channels and
   soft-close hinges, never "soft-close channels";
2. a storage with drawers and shutters is drawn by the approved engine's storage_combo (a drawer bay and a shutter bay), not
   sent to the bridge; only what storage_combo can't express (drawers over shutters, sizes outside it) goes to the bridge with
   the engine request.
Also: old data, an AI change waiting, an approved (locked) drawing, an empty description. The sample order is written for
this test only and removed after."""
import os, sys, tempfile, json
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from types import SimpleNamespace as NS
import pytest
from fastapi.testclient import TestClient
from desk.app import app, load
from desk import db, engines, spec, reading
from desk.reading import read_line, storage_parts, hardware_items
from desk.sources import sample

REF = "TEST-144"
A = "/orders/" + REF
HW = "Hardware: Telescopic channel Normal, Hinges (Soft close), Handle (Aluminium), Lock"
LINES = [
    ("Storage 2 Drawer 2 Shutter", "Size: L750 D400 H750\n" + HW + "\nLaminate: Laurel Oak Dark 3416\n1 shelf"),
    ("Storage 2 Shutter 3 Drawer", "Size: L1200 D450 H750\n2 shelves"),
    ("Storage with drawers and shutters", "Size: L900 D450 H750\n1 shelf"),
    ("Storage ESP 06", "Size: L900 D450 H750\n2 drawers over 2 shutters\n1 shelf"),
    ("Storage 2 Drawer 2 Shutter (L750 D400 H750)", ""),
    ("Storage 2 Drawer 4 Shutter", "Size: L750 D400 H750\n1 shelf"),
    ("Storage Drawer Cabinet (3 drawers)", "Size: L450 D450 H750\n" + HW),
]
c = TestClient(app)


@pytest.fixture(autouse=True, scope="module")
def order():
    path = os.path.join(sample.HERE, REF + ".json")
    json.dump(dict(source="sample", ref=REF, job_order="", date="2026-12-01", salesperson="Anchal Dawar",
                   client=dict(name="Test 144", contact="Mr Test"), delivery=["Gurugram"],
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
        pytest.skip("needs the approved engines with storage_combo")
    if not os.path.exists(os.path.join(engines.ENGINES_DIR, "templates", "item_console_drawers_over_shutters.json")):
        pytest.skip("needs the approved engines with drawers over shutters (engines #63)")


def _order():
    o = sample.SampleSource().get_order("Q-2026-10-444")
    return NS(client=NS(name=o.client_name), delivery=o.delivery, source_ref=o.ref)


# ---- 1. hardware: each item keeps its own adjective -------------------------------------------------------------------------

def test_hardware_line_each_item_its_own_adjective():
    assert hardware_items(HW.split(":", 1)[1]) == [("channels", "telescopic, normal"), ("hinges", "soft close"),
                                                   ("handles", "aluminium"), ("lock", "")]
    assert spec.soft_close_channels(LINES[0][0], LINES[0][1]) is False
    r = read_line(*LINES[0])
    said = next(x["said"] for x in r["lines"] if x["text"] == HW)
    assert "channels (telescopic, normal)" in said and "hinges (soft close)" in said and "handles (aluminium)" in said
    assert "soft-close channels" not in said
    # the loose line (no label) is not read as soft-close channels either
    assert reading._loose_status(HW.split(":", 1)[1], "Storage", "storage", None, storage_parts("Storage", "")) != ("read", "soft-close channels", False)
    # what still means soft-close channels
    for t in ("Channels: telescopic, soft close", "Soft close: channels and hinges", "soft close hinges, soft close channels"):
        assert spec.soft_close_channels("Storage", t) is True, t
    for t in ("Telescopic channel normal, soft close hinges", "Hardware: Soft close hinges and telescopic channels"):
        assert spec.soft_close_channels("Storage", t) is False, t


def test_hardware_line_builds_normal_channels():
    _need_engines()
    for no in (1, 7):                                          # drawers + shutters, and an all-drawer cabinet
        n, d = LINES[no - 1]
        sp = spec.build(engines.ENGINES_DIR, _order(), NS(name=n, description=d, qty=1), read_line(n, d), {}, no)
        assert "soft_close_channels" not in sp
        ch = next(h["desc"] for h in sp["hardware"] if h["desc"].lower().startswith("telescopic channel"))
        assert "normal" in ch and "soft" not in ch


# ---- 2. drawers + shutters -> storage_combo ----------------------------------------------------------------------------------

def test_reading_drawers_and_shutters():
    sp = storage_parts(*LINES[0])
    assert (sp["drawers"], sp["shutter_n"], sp["first"], sp["stacked"], sp["shelves"]) == (2, 2, "drawers", False, 1)
    # engines #63 (Kushal 2-Dec-2026): as many drawers as shutters = the drawers over the shutters, one per bay
    assert spec.variant("storage", LINES[0][0], read_line(*LINES[0])["fields"], LINES[0][1]) == "console"
    assert spec.variant("storage", LINES[1][0], read_line(*LINES[1])["fields"], LINES[1][1]) == "mixed"
    assert spec.variant("storage", LINES[3][0], read_line(*LINES[3])["fields"], LINES[3][1]) == "console"   # "2 drawers over 2 shutters"
    assert spec.variant("storage", LINES[5][0], read_line(*LINES[5])["fields"], LINES[5][1]) == "mixed"     # 2 drawers, 4 shutters
    assert spec.template_label(("storage", "mixed")).startswith("drawers and shutters (storage_combo")
    assert read_line(*LINES[0])["questions"] == []                      # counts, size and shelves all given
    assert storage_parts(*LINES[1])["first"] == "shutters"
    assert storage_parts(*LINES[3])["stacked"] is True
    # drawer count not given: asked; shelves given: not asked
    assert [q["key"] for q in read_line(*LINES[2])["questions"]] == ["drawers"]
    # an all-drawer storage still has no shelves question
    assert "shelves" not in [q["key"] for q in read_line(*LINES[6])["questions"]]
    assert "shelves" not in [q["key"] for q in read_line("Storage", "Size: L450 D450 H750\n4 drawers")["questions"]]


def test_storage_2_drawer_2_shutter_draws_on_the_engine():
    _need_engines()
    v = c.get(A + "/specify/1").text
    assert "drawers over shutters" in v and "a drawing improvement is asked for" not in v
    c.post(A + "/draw", data={"no": 1})
    l = _line(1)
    assert l.drawing.status == "preview", l.drawing.error
    m = l.drawing.spec["model"]
    assert m["type"] == "console" and (m["L"], m["D"], m["H"]) == (750, 400, 750)            # engines #63: drawers over shutters
    assert m["bays"] == 2 and m["shutters_per_bay"] == 1 and m["shelves"] == 1
    assert all(ch["ok"] for ch in l.drawing.files["checks"])
    with db.Session() as s:
        assert s.query(db.EngineRequest).filter_by(order_ref=REF, product="Storage 2 Drawer 2 Shutter").count() == 0


def test_bay_order_counts_and_answers():
    _need_engines()
    c.post(A + "/draw", data={"no": 2})                         # shutters named first: shutter bay on the left
    m = _line(2).drawing.spec["model"]
    assert _line(2).drawing.status == "preview", _line(2).drawing.error
    assert [b["type"] for b in m["bays"]] == ["shutters", "drawers"] and m["bays"][0]["n"] == 2 and m["bays"][1]["drawers"] == 3
    assert m["bays"][0]["shelves"] == 2 and sum(b["w"] for b in m["bays"]) == 1200
    c.post(A + "/draw", data={"no": 3})                         # drawer count not answered yet: not drawn, asked
    assert _line(3).drawing is None or _line(3).drawing.status != "preview"
    with pytest.raises(spec.CannotDraw, match="How many drawers"):
        n, d = LINES[2]
        spec.build(engines.ENGINES_DIR, _order(), NS(name=n, description=d, qty=1), read_line(n, d), {}, 3)
    c.post("%s/answer/%d" % (A, _q(3, "drawers").id), data={"value": "2"})
    c.post(A + "/draw", data={"no": 3})
    l = _line(3)
    assert l.drawing.status == "preview", l.drawing.error
    sh = next(b for b in l.drawing.spec["model"]["bays"] if b["type"] == "shutters")
    assert sh["n"] == 1 and sh["w"] == 450                      # shutter count not given: one per 500 of bay width


def test_what_storage_combo_cant_express_goes_to_bridge_with_request():
    _need_engines()
    c.post(A + "/draw", data={"no": 4})                         # drawers over shutters: now the engine's console (engines #63)
    assert _line(4).drawing.status == "preview" and _line(4).drawing.spec["model"]["type"] == "console", _line(4).drawing.error
    c.post(A + "/draw", data={"no": 6})                         # 4 shutters in a 375 bay: shutters too narrow
    l = _line(6)
    assert l.drawing.status == "failed" and "Ask the AI to draw it" in l.drawing.error, l.drawing.error
    c.post(A + "/draw", data={"no": 6})                         # drawn again: no second request
    with db.Session() as s:
        rq = s.query(db.EngineRequest).filter_by(order_ref=REF).all()
        assert sorted(r.product for r in rq) == ["Storage 2 Drawer 4 Shutter"]
        assert "shutter width" in rq[0].text


def test_empty_description_reads_the_title():
    _need_engines()
    r = read_line(*LINES[4])
    assert r["lines"] == [] and r["size"] == (750, 400, 750) and [q["key"] for q in r["questions"]] == ["shelves"]
    c.post("%s/answer/%d" % (A, _q(5, "shelves").id), data={"value": "0"})
    c.post(A + "/draw", data={"no": 5})
    l = _line(5)
    assert l.drawing.status == "preview", l.drawing.error
    assert l.drawing.spec["model"]["type"] == "console" and l.drawing.spec["model"]["bays"] == 2     # engines #63
    assert l.drawing.spec["model"]["shelves"] == 0
    assert storage_parts("Storage", None)["shutter_n"] is None and spec.soft_close_channels(None, None) is False


# ---- earlier data, a waiting AI change, an approved drawing -----------------------------------------------------------------

def test_old_data_is_not_changed():
    """A drawing made by the earlier desk for a drawers + shutters storage (a shutter cabinet, or the failed bridge message) still
    opens and is not changed by reading it; old engine request stays; it changes only when drawn again."""
    with db.Session() as s:
        line = s.query(db.OrderLine).filter_by(no=4).one()
        line.drawing = line.drawing or db.Drawing(status="failed", spec={}, files={})
        line.drawing.status, line.drawing.error = "failed", "The approved cabinet template draws shutters only ... make it an AI bridge drawing"
        line.drawing.spec = dict(model=dict(type="cabinet", L=900, D=450, H=750, shutters=2, shelves=1))
        s.commit()
    assert c.get(A + "/specify/4").status_code == 200
    l = _line(4)
    assert l.drawing.spec["model"]["type"] == "cabinet" and "shutters only" in l.drawing.error
    # a product file from the earlier desk (no bays, no hardware words) still reads
    assert spec.soft_close_channels("Storage", "") is False


def test_ai_change_waiting_is_left_alone():
    _need_engines()
    c.post(A + "/draw", data={"no": 2})
    with db.Session() as s:
        line = s.query(db.OrderLine).filter_by(no=2).one()
        before = json.dumps(line.drawing.spec, sort_keys=True)
        bays = [dict(b, shelves=2) if b["type"] == "shutters" else b for b in line.drawing.spec["model"]["bays"]]
        s.add(db.AiTurn(line_id=line.id, typed="two shelves", kind="change", said="Shelves 1 -> 2", values={"model.bays": bays},
                        status="trial", spec=dict(line.drawing.spec, model=dict(line.drawing.spec["model"], bays=bays))))
        s.commit()
    l = _line(2)
    assert l.ai_waiting
    assert c.get(A + "/specify/2").status_code == 200
    with db.Session() as s:
        line = s.query(db.OrderLine).filter_by(no=2).one()
        assert s.query(db.AiTurn).filter_by(line_id=line.id).one().status == "trial"
        assert json.dumps(line.drawing.spec, sort_keys=True) == before


def test_approved_drawing_never_changes():
    """Product 2 issued and approved by the client: its revision and questions stay as they were."""
    _need_engines()
    with db.Session() as s:
        line = s.query(db.OrderLine).filter_by(no=2).one()
        o = s.get(db.Order, line.order_id)
        old = dict(line.drawing.spec, model=dict(type="cabinet", L=1200, D=450, H=750, shutters=3))   # as drawn before #144
        r = db.Revision(line_id=line.id, number="Encore-Dec-2026-00-02", rev="A", engine_version=line.drawing.engine_version,
                        spec=old, files=line.drawing.files, issued_by="Kushal Singhal")
        s.add(r); s.flush()
        s.add(db.Approval(order_id=o.id, revision_id=r.id, outcome="approved", name="Mr Test", how="email"))
        keys = sorted(q.key for q in s.query(db.Question).filter_by(line_id=line.id))
        before = json.dumps(r.spec, sort_keys=True)
        s.commit()
    l = _line(2)
    assert sorted(q.key for q in l.questions) == keys
    assert c.get(A + "/specify/2").status_code == 200
    with db.Session() as s:
        assert json.dumps(s.query(db.Revision).filter_by(line_id=l.id).one().spec, sort_keys=True) == before
