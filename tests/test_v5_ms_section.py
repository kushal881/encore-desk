"""Plan row E58 (desk #122, engines #58): an office table's MS frame in the quotation's section is sent to the engine as one
setting, "ms_section", when the pipe is one of the six sections the engine knows (50x50, 40x40, 50x25, 40x20 bolted; 25x25,
20x20 welded at 45 degrees, C and loop legs only). Any other size keeps the older member-by-member way.
Covers: Q-2026-11-508 type (40x40 C leg) draws with every frame member 40 x 40; 50x25 and 25x25 draw; a welded section on a
tilted leg stops plainly; an odd size (38x38) and an engine without the option keep the older way; old data (a spec saved
before E58 is remade unchanged); an AI change waiting (a size change keeps the section); an approved drawing; empty values
(no pipe size, empty frame line). The drawing part needs ENGINES_DIR."""
import os, sys, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from types import SimpleNamespace as NS
import pytest
from desk.reading import read_line
from desk import spec, engines

ORDER = NS(client=NS(name="Sudeva Test"), delivery=["Delhi"], source_ref="Q-TEST-E58")
NAME = "Office Table (C Leg)"
DESC = ("Size : L1500 D750 H750\nFrame : 40x40mm MS C leg Powder Coated\nPowder coating : White 9010 Satin\n"
        "Top : 25 mm PLPB\nLaminate : Frosty White 1103")
WHITE = lambda text, kind: NS(hex="#EEEEEA", source="estimate")


def _need():
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    if not spec.knows(engines.ENGINES_DIR, "ms_section"):
        pytest.skip("these engines have no ms_section")


def _build(description=DESC, name=NAME, changes=None):
    l = NS(name=name, description=description, qty=1)
    return spec.build(engines.ENGINES_DIR, ORDER, l, read_line(name, description), {}, 1, finish=WHITE, **({"changes": changes} if changes else {}))


def frame_members(files):
    """The MS SECTION block text on the drawing, from its DXF."""
    import ezdxf
    ms = ezdxf.readfile(files["dxf"]).modelspace()
    return " ".join([e.dxf.text for e in ms.query("TEXT")] + [e.text for e in ms.query("MTEXT")])


@pytest.mark.parametrize("pipe,key,leg", [("40x40mm", "40x40", "C"), ("50x25mm", "50x25", "C"), ("25x25mm", "25x25", "loop"), ("20 x 20", "20x20", "C")])
def test_known_sections_go_as_one_setting(pipe, key, leg):
    _need()
    d = DESC.replace("40x40mm MS C leg", "%s MS %s leg" % (pipe, leg))
    sp = _build(d)
    m = sp["model"]
    assert m["ms_section"] == key and m["leg"] == leg.lower() and sp["frame_read"]["ms_section"] == key
    assert not any(k in m for k in ("rail", "zee_beam", "u_joint_any_size"))         # the engine sizes every member
    files = engines.draw(sp, "e58/%s" % key)
    assert all(c["ok"] for c in files["checks"]), files["checks"]
    a, b = key.split("x")
    assert "All MS frame members %s x %s" % (a, b) in frame_members(files)


def test_q508_small_table_two_beams():
    _need()
    m = _build(DESC.replace("L1500 D750", "L1200 D600"))["model"]
    assert m["ms_section"] == "40x40" and m["two_beams"] is True
    assert "two_beams" not in _build(DESC.replace("40x40mm", "25x25mm").replace("L1500 D750", "L1200 D600"))["model"]   # welded


def test_welded_section_on_a_tilted_leg_stops_plainly():
    _need()
    with pytest.raises(spec.CannotDraw) as e:
        _build(DESC.replace("40x40mm MS C leg", "25x25mm MS tilted leg"))
    assert "welded at 45 degrees" in str(e.value) and "C or loop legs" in str(e.value)


def test_other_sizes_and_older_engines_keep_the_older_way(monkeypatch):
    _need()
    m = _build(DESC.replace("40x40mm", "38x38mm"))["model"]                         # not one of the six sections
    assert "ms_section" not in m and m["pipe"] == [38, 38]
    monkeypatch.setattr(spec, "knows", lambda d, o: False if o == "ms_section" else True)
    m = _build()["model"]                                                            # an engine version before ms_section
    assert "ms_section" not in m and m["pipe"] == [40, 40]


def test_empty_values():
    _need()
    m = _build(DESC.replace("40x40mm ", ""))["model"]                                # no pipe size: the approved leg's own pipe
    assert "ms_section" not in m and m["pipe"] == [25, 50]
    assert "ms_section" not in _build("Size : L1400 D700 H750\nFrame : ", name="Office Table")["model"]   # empty frame: panel legs
    assert spec.ms_section_for({}, {}, engines.ENGINES_DIR) == "" and spec.ms_section_for({"pipe": None}, {}, engines.ENGINES_DIR) == ""


def test_old_data_ai_change_and_approved_drawing():
    """A spec saved before E58 (members set one by one) is remade exactly as saved (issued / approved drawings never change);
    a confirmed or waiting size change on a new one keeps the section."""
    _need()
    old = _build()
    old["model"].pop("ms_section")
    old["model"].update(rail=[40, 40], zee_beam=[40, 40], u_joint_any_size=True)
    again = spec.remake(ORDER, NS(name=NAME, description=DESC, qty=1, no=1), old, 1)
    assert "ms_section" not in again["model"] and again["model"]["rail"] == [40, 40]
    sp = _build(changes={"L": 1800})
    assert sp["model"]["L"] == 1800 and sp["model"]["ms_section"] == "40x40"
