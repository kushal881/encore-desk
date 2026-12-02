"""Workstation screens from the quotation (Kushal 2-Dec-2026; live desk Q-2026-11-507 Products 3, 5, 6, 7, 8):
- an aluminium (AL) screen is the engine's AL frame screen, as long as the table top at most (shorter: centred);
- glass and magnetic fabric screens are at most 1050 long;
- no screen is ever longer than the table top: that is a wrong Odoo variant, said plainly.
Before, every screen was drawn as a pin-up screen and stopped at 1050, and AL screens were drawn as pin-up screens.
Covers old data, an AI change waiting, an issued / approved drawing and empty values. The drawing part needs ENGINES_DIR."""
import os, sys, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from types import SimpleNamespace as NS
import pytest
from desk.reading import read_line
from desk import spec, engines

ORDER = NS(client=NS(name="Screen Test"), delivery=["Delhi"], source_ref="Q-TEST-SCR")
GREY = lambda text, kind: NS(hex="#888888", source="estimate")


def _build(name, answers=None, changes=None):
    l = NS(name=name, description="", qty=1)
    return spec.build(engines.ENGINES_DIR, ORDER, l, read_line(name, ""), answers or {}, 1, changes=changes, finish=GREY)


def _need():
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")


@pytest.mark.parametrize("name,kind", [
    ("Workstation ZEE (Both side sharing) (Size: L900 D600 H750mm, Omega Leg, 32mm Al Screen L1500 H300mm)", "al"),
    ("Workstation Zee (Single Seat) (Size: L1200 D600 H750mm, C Leg, Aluminium Screen L1200 H300mm)", "al"),
    ("Workstation Zee (Single Seat) (Size: L1200 D600 H750mm, C Leg, Colored Glass Screen L1200 H300mm)", "glass"),
    ("Workstation ZEE (Both side sharing) (Size: L900 D600 H750mm, Omega Leg, Colored Magnetic Glass Screen L900 H300mm)", "glass"),
    ("Workstation Zee (Single Seat) (Size: L1200 D600 H750mm, C Leg, Fabric Magnetic Screen L1200 H300mm)", "fabric"),
    ("Workstation Fort (Single Side Sharing) (Size: L900 D600 H750mm, No Screen)", ""),
    ("", ""),
])
def test_screen_kind(name, kind):
    assert spec.screen_kind(name) == kind


def test_al_screen_as_long_as_the_top():
    _need()
    sp = _build("Workstation Zee (Single Seat) (Size: L1200 D600 H750mm, C Leg, 32mm Al Screen L1200 H300mm)")
    s = sp["model"]["screen"]
    assert s["type"] == "al" and s["h"] == 300 and "x0" not in s
    assert any("AL frame screen" in h["desc"] for h in sp["hardware"])
    assert not any("bracket" in h["desc"].lower() for h in sp["hardware"])
    assert [h["id"] for h in sp["hardware"]] == ["HW-%02d" % i for i in range(1, len(sp["hardware"]) + 1)]
    files = engines.draw(sp, "screen/al1200")
    assert all(c["ok"] for c in files["checks"]), files["checks"]


def test_shorter_al_screen_centred():
    _need()
    sp = _build("Workstation Zee (Single Seat) (Size: L1200 D600 H750mm, C Leg, 32mm Al Screen L900 H300mm)")
    s = sp["model"]["screen"]
    assert s["type"] == "al" and s["x0"] == 150 and s["x1_in"] == 150
    files = engines.draw(sp, "screen/al900")
    assert all(c["ok"] for c in files["checks"]), files["checks"]


@pytest.mark.parametrize("what", ["Colored Glass Screen", "Fabric Magnetic Screen"])
def test_glass_and_fabric_at_most_1050(what):
    _need()
    with pytest.raises(spec.CannotDraw) as e:
        _build("Workstation Zee (Single Seat) (Size: L1200 D600 H750mm, C Leg, %s L1200 H300mm)" % what)
    assert "at most 1050" in str(e.value) and "Odoo" in str(e.value)
    sp = _build("Workstation Zee (Single Seat) (Size: L1200 D600 H750mm, C Leg, %s L1050 H300mm)" % what)
    assert sp["model"]["screen"]["w"] == 1050 and sp["model"]["screen"].get("type") != "al"


def test_never_longer_than_the_top():
    _need()
    with pytest.raises(spec.CannotDraw) as e:
        _build("Workstation ZEE (Both side sharing) (Size: L900 D600 H750mm, Omega Leg, 32mm Al Screen L1500 H300mm)")
    assert "longer than the table top" in str(e.value) and "Odoo" in str(e.value)


def test_old_data_and_empty_values():
    """Old data: a line with no screen size keeps the template's own screen as before; "No Screen" keeps no screen size."""
    _need()
    sp = _build("Workstation Zee (Single Seat) (Size: L1200 D600 H750mm, C Leg)")
    assert sp["model"].get("screen", {}).get("type") != "al"
    sp = _build("Workstation Zee (Single Seat) (Size: L1200 D600 H750mm, C Leg, Colored Glass Screen L900 H300mm)")
    assert sp["model"]["screen"]["w"] == 900


def test_ai_change_waiting_and_issued_untouched():
    """A confirmed change to the screen size still applies on a glass screen; issued revisions are copies of their own spec
    (spec.remake) and are never rebuilt from the quotation, so this rule cannot change them."""
    _need()
    sp = _build("Workstation Zee (Single Seat) (Size: L1200 D600 H750mm, C Leg, Colored Glass Screen L900 H300mm)", changes={"screen_w": 1000})
    assert sp["model"]["screen"]["w"] == 1000
    past = _build("Workstation Zee (Single Seat) (Size: L1200 D600 H750mm, C Leg, Colored Glass Screen L900 H300mm)")
    again = spec.remake(ORDER, NS(name="x", description="", qty=1, no=1), past, 1)
    assert again["model"]["screen"] == past["model"]["screen"]
