"""Issue #122: a desk / office table on a metal frame (Q-2026-11-508 "Office Table (C Leg)", Frame : 40x40mm MS C leg Powder
Coated) is drawn on the approved leg (C, loop or tilted) with the pipe size and powder-coating colour from the quotation, never
with panel legs. A metal frame the engines don't know is refused plainly. An empty or missing Frame line keeps panel legs.
Covers old data, an AI change waiting, an issued / approved drawing and empty values. The drawing part needs ENGINES_DIR."""
import os, sys, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from types import SimpleNamespace as NS
import pytest
from fastapi.testclient import TestClient
from desk.app import app
from desk.reading import read_line, frame, frame_text
from desk import spec, engines, db

A = "/orders/Q-2026-10-444"
ORDER = NS(client=NS(name="Sudeva Test"), delivery=["Delhi"], source_ref="Q-TEST-122")
NAME = "Office Table (C Leg)"
DESC = ("Size : L1500 D750 H750\nFrame : 40x40mm MS C leg Powder Coated\nPowder coating : White 9010 Satin\n"
        "Top : 25 mm PLPB\nLaminate : Frosty White 1103")
WHITE = lambda text, kind: NS(hex="#EEEEEA", source="estimate")


def _build(name=NAME, description=DESC, answers=None):
    l = NS(name=name, description=description, qty=2)
    return spec.build(engines.ENGINES_DIR, ORDER, l, read_line(name, description), answers or {}, 1, finish=WHITE)


def test_frame_read_from_the_line():
    r = read_line(NAME, DESC)
    assert r["family"] == "desk"
    assert r["frame"] == dict(text="40x40mm MS C leg Powder Coated", metal=True, leg="c", pipe=(40, 40), coat="White 9010 Satin")
    assert frame_text(r["frame"]) == "C leg, MS pipe 40 x 40, powder coated White 9010 Satin"
    assert frame("Office Table", {"under structure": "MS loop leg 50x25"})["leg"] == "loop"
    assert frame("Office Desk", {"legs": "Tilted leg, powder coated black"}) == dict(
        text="Tilted leg, powder coated black", metal=True, leg="tilted", pipe=None, coat="")
    assert frame("Office Table", {"frame": "MS H leg 60x30"})["leg"] == ""             # metal, but a leg the engines don't know


def test_empty_or_missing_frame_keeps_panel_legs():
    assert read_line("Office Desk L1400 D700 H750", "")["frame"] == {}                   # missing
    assert read_line("Office Table", "Size : L1400 D700 H750\nFrame : ")["frame"] == {}  # empty
    assert read_line("Office Table", "Size : L1400 D700 H750\nLegs : 18 mm panel legs")["frame"] == {}
    assert frame_text({}) == ""
    assert read_line("Workstation C leg", "")["frame"] == {}                             # workstations read as before
    assert spec.variant("desk", "Office Table", {}) == "" and spec.variant("desk", NAME, {}) == "c"


def test_built_on_the_approved_c_leg():
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    sp = _build()
    m = sp["model"]
    assert (m["type"], m["leg"], m["pipe"], m["L"], m["D"], m["H"], m["top_t"], m["frame_H"]) == ("workstation_loop", "c", [40, 40], 1500, 750, 750, 25, 725)
    assert not any(k in m for k in ("screen", "raceway", "grommet"))                    # an office table: none asked
    sw = {x["use"].split(" (")[0]: x["code"] for x in sp["swatches"]}
    assert sw == {"Table top laminate": "FROSTY WHITE 1103", "Table top edge": "MATCHING PVC EDGEBAND (FROSTY WHITE 1103)",
                  "MS frame, adjustors": "WHITE 9010 SATIN POWDER COAT"}
    assert m["frame_rgb"] == [238, 238, 234] and m["edgeband_rgb"] == m["top_rgb"]
    assert sp["hardware"] == [] and sp["item"]["product_name"] == "Office Table" and sp["item"]["qty"] == 2
    assert sp["frame_read"]["pipe"] == [40, 40]
    # asked on the quotation: the screen / raceway stay, and a named edge band is used
    sp2 = _build(description=DESC + "\nRaceway length : 600\nEdge band : Black")
    assert "raceway" in sp2["model"] and "screen" not in sp2["model"] and sp2["model"]["edgeband"] == "BLACK"
    # no pipe size on the line: the approved leg's own pipe
    assert _build(description=DESC.replace("40x40mm ", ""))["model"]["pipe"] == [25, 50]


def test_whole_frame_only_on_an_engine_that_joints_any_beam(monkeypatch):
    """Kushal 1-Dec-2026: beams 40 x 40 too. Only when the engine version in use draws the U-bracket joint on a 40 x 40 beam
    ("u_joint_any_size", encore-engines branch engine-beam-joint-any-size); an older version keeps the 50 x 25 beams and joints."""
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    monkeypatch.setattr(spec, "whole_frame", lambda d: False)
    m = _build()["model"]
    assert m["pipe"] == [40, 40] and not any(k in m for k in ("rail", "zee_beam", "u_joint_any_size", "two_beams"))
    monkeypatch.setattr(spec, "whole_frame", lambda d: True)
    sp = _build()
    m = sp["model"]
    assert (m["pipe"], m["rail"], m["zee_beam"], m["u_joint_any_size"]) == ([40, 40], [40, 40], [40, 40], True) and "two_beams" not in m
    assert sp["frame_read"]["whole_frame"] is True
    assert _build(description=DESC.replace("L1500 D750", "L1200 D600"))["model"]["two_beams"] is True   # small table: two beams
    m2 = _build(description=DESC.replace("40x40mm", "60x30mm"))["model"]                                  # a non-square pipe
    assert (m2["pipe"], m2["rail"], m2["zee_beam"]) == ([30, 60], [30, 60], [60, 30])
    assert "u_joint_any_size" not in _build(description=DESC.replace("40x40mm ", ""))["model"]           # no size: approved frame


def test_whole_frame_reads_the_engine_file():
    d = tempfile.mkdtemp(); os.makedirs(os.path.join(d, "tool"))
    open(os.path.join(d, "tool", "encore_drawing.py"), "w").write("# old engine\n")
    assert spec.whole_frame(d) is False and spec.whole_frame("") is False and spec.whole_frame(None) is False
    d2 = tempfile.mkdtemp(); os.makedirs(os.path.join(d2, "tool"))
    open(os.path.join(d2, "tool", "encore_drawing.py"), "w").write('any_size=m.get("u_joint_any_size", False)\n')
    assert spec.whole_frame(d2) is True


@pytest.mark.skipif(not os.environ.get("TEST_ENGINES_NEXT"), reason="TEST_ENGINES_NEXT (engines with u_joint_any_size) not set")
@pytest.mark.parametrize("size", ["L1500 D750", "L1200 D600"])
def test_whole_frame_drawn_by_the_next_engine(size):
    edir = os.environ["TEST_ENGINES_NEXT"]
    l = NS(name=NAME, description=DESC.replace("L1500 D750", size), qty=1)
    sp = spec.build(edir, ORDER, l, read_line(l.name, l.description), {}, 1, finish=WHITE)
    assert sp["model"]["u_joint_any_size"] is True
    files = engines.draw(sp, "metal/next%s" % size[1:5], edir)
    assert all(c["ok"] for c in files["checks"]), files["checks"]


@pytest.mark.parametrize("leg", ["C leg", "loop leg", "tilted leg"])
def test_drawn_by_the_engine(leg):
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    sp = _build("Office Table (%s)" % leg.title(), DESC.replace("C leg", leg))
    files = engines.draw(sp, "metal/%s" % leg.split()[0])
    assert os.path.exists(files["pdf"]) and all(c["ok"] for c in files["checks"]), files["checks"]


def test_unknown_metal_frame_refused_plainly():
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    with pytest.raises(spec.CannotDraw) as e:
        _build("Office Table", "Size : L1500 D750 H750\nFrame : 60x30 MS H leg powder coated")
    assert '"60x30 MS H leg powder coated"' in str(e.value) and "not drawn with panel legs" in str(e.value)
    assert "bridge drawing" in str(e.value)


def test_panel_leg_desk_unchanged():
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    assert _build("Office Desk L1400 D700 H750", "")["model"]["type"] == "desk"
    assert _build("Office Table", "Size : L1400 D700 H750\nFrame : ")["model"]["type"] == "desk"


c = TestClient(app)


def _add_line(no, name, description):
    with db.Session() as s:
        o = s.query(db.Order).one()
        s.add(db.OrderLine(order_id=o.id, no=no, name=name, description=description, qty=2)); s.commit()


def test_desk_flow_old_data_ai_change_and_issued():
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    c.post("/login/dev/2"); c.get(A)
    _add_line(4, NAME, DESC)
    _add_line(5, "Office Table", "Size : L1200 D600 H750\nFrame : ")                    # empty Frame line
    v = c.get(A + "/specify/4").text
    assert ("Frame read as: <b>C leg, MS pipe 40 x 40, powder coated White 9010 Satin (the approved C leg design; " +
            ("the whole frame, beams too, in the quotation&#39;s pipe)" if spec.whole_frame(engines.ENGINES_DIR) else
             "legs in the quotation&#39;s pipe, beams 50 x 25 until the engine update for 40 x 40 beams is approved)")) + "</b>" in v
    assert "workstation_c_leg" in v and "desk_panel_legs" not in v
    v5 = c.get(A + "/specify/5").text
    assert "Frame read as" not in v5 and "desk_panel_legs" in v5

    # old data: a panel-leg preview made before this change stays as it is until drawn again
    with db.Session() as s:
        l4 = s.query(db.OrderLine).filter_by(no=4).one()
        s.add(db.Drawing(line_id=l4.id, status="ready", spec={"model": {"type": "desk"}, "item": {"product_name": "Office Table"}},
                         engine_version="v16")); s.commit()
    c.get(A); c.get(A + "/specify/4")
    with db.Session() as s:
        d = s.query(db.Drawing).join(db.OrderLine).filter(db.OrderLine.no == 4).one()
        assert d.spec["model"]["type"] == "desk" and d.engine_version == "v16"
    c.post(A + "/draw", data={"no": 4})
    with db.Session() as s:
        d = s.query(db.Drawing).join(db.OrderLine).filter(db.OrderLine.no == 4).one()
        assert d.status != "failed", d.error
        assert (d.spec["model"]["leg"], d.spec["model"]["pipe"]) == ("c", [40, 40])

    # an AI change waiting still blocks issue
    with db.Session() as s:
        l4 = s.query(db.OrderLine).filter_by(no=4).one()
        t = db.AiTurn(line_id=l4.id, typed="make it 1600", kind="change", status="trial"); s.add(t); s.commit(); tid = t.id
    r = c.post(A + "/issue", data={"folder_no": "6", "nos": "4", "back": "issue"})
    assert r.status_code == 400 and "Accept or Undo the change first" in r.text
    with db.Session() as s:
        s.delete(s.get(db.AiTurn, tid)); s.commit()

    # issued: the issued file keeps its frame; reading the order again changes nothing
    assert c.post(A + "/issue", data={"folder_no": "6", "nos": "4", "back": "issue"}, follow_redirects=False).status_code == 303
    with db.Session() as s:
        r = s.query(db.Revision).join(db.OrderLine).filter(db.OrderLine.no == 4).one()
        before, rid = dict(r.spec), r.id
    assert before["model"]["pipe"] == [40, 40] and before["model"]["leg"] == "c"
    c.get(A); c.get(A + "/specify/4")
    with db.Session() as s:
        assert s.get(db.Revision, rid).spec == before
        assert s.query(db.Revision).join(db.OrderLine).filter(db.OrderLine.no == 4).count() == 1


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
