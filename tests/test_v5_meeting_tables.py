"""Engines #64 on the desk (Kushal 5-Dec-2026): conference and meeting tables drawn on the approved templates: Chancellor Uni
(Peak legs, 36 mm top), a rectangular meeting table (loop-leg frame, grommet at the centre) and a round meeting table (one
column; the size read from "Dia 1050 x H750", "1050 dia x 750" or "D1050 H750"). The normal Chancellor (layered top) goes to
the AI drawing with a request. Older approved engines without the templates: "not ready to draw yet", as before.
Covers old data (older engines), empty values (no size), an approved drawing is never rebuilt (specs only built for new drawings)."""
import os, sys, tempfile, shutil
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from types import SimpleNamespace as NS
import pytest
from desk import engines, spec
from desk.reading import read_line, size_of
from desk.sources import sample


def _need():
    if not engines.ENGINES_DIR or not os.path.exists(os.path.join(engines.ENGINES_DIR, "templates", "item_meeting_table_round.json")):
        pytest.skip("needs the approved engines with the meeting table templates (engines #64)")


def _order():
    o = sample.SampleSource().get_order("Q-2026-10-444")
    return NS(client=NS(name=o.client_name), delivery=o.delivery, source_ref=o.ref)


def build(name, desc="", answers=None, edir=None):
    return spec.build(edir or engines.ENGINES_DIR, _order(), NS(name=name, description=desc, qty=1), read_line(name, desc), answers or {}, 1)


def test_round_sizes_and_variants():
    assert size_of("Dia 1050 x H750mm") == (1050, 1050, 750) and size_of("1050 dia x 750") == (1050, 1050, 750)
    assert size_of("Size: D1200 H750") == (1200, 1200, 750) and size_of("Size: L1200 D600 H750") == (1200, 600, 750)
    assert size_of("") is None and size_of(None) is None
    v = lambda n, d="": spec.variant("conference", n, {}, d)
    assert v("Meeting Table (Round)") == "round" and v("Meeting Table") == "rect" and v("Discussion table") == "rect"
    assert v("Conference Table CT 01") == "" and v("Vertex Conference Table") == "" and v("Vertex Meeting Table") == ""   # no template yet
    assert v("Chancellor Uni Conference Table") == "chancellor_uni" and v("Chancellor Conference Table", "Top: 36 mm") == "chancellor_uni"
    assert v("Chancellor Conference Table Lam (L1500 D750 H750)") == "chancellor"


def test_models():
    _need()
    m = build("Chancellor Uni Conference Table (L3000 D1200 H750)")["model"]
    assert (m["type"], m["L"], m["D"], m["top_t"]) == ("peak_table", 3000, 1200, 36)
    m = build("Meeting Table", "Size: L1800 D900 H750mm")["model"]
    assert m["type"] == "workstation_loop" and (m["frame_L"], m["frame_D"], m["frame_H"]) == (1780, 880, 725)
    assert (m["grommet"]["x"], m["grommet"]["y"]) == (900, 450) and "screen" not in m
    m = build("Meeting Table (Round)", "Size: Dia 1050 x H750mm")["model"]
    assert m["type"] == "round_table" and m["dia"] == 1050 and m["H"] == 750 and "L" not in m


def test_normal_chancellor_and_no_size():
    _need()
    with pytest.raises(spec.CannotDraw, match="normal Chancellor") as e:
        build("Chancellor Conference Table Lam (L1500 D750 H750)")
    assert e.value.request
    with pytest.raises(spec.CannotDraw, match="No size"):
        build("Meeting Table", "")


def test_older_engines_not_ready():
    _need()
    old = tempfile.mkdtemp()
    shutil.copytree(os.path.join(engines.ENGINES_DIR, "templates"), os.path.join(old, "templates"))
    for t in ("item_chancellor_conference_uni.json", "item_meeting_table_rect.json", "item_meeting_table_round.json"):
        os.remove(os.path.join(old, "templates", t))
    with pytest.raises(spec.CannotDraw, match="not ready to draw yet"):
        build("Meeting Table", "Size: L1800 D900 H750mm", edir=old)


def test_draws_on_the_engine():
    _need()
    for name, desc in (("Meeting Table", "Size: L1800 D900 H750mm"), ("Meeting Table (Round)", "Size: Dia 1050 x H750mm"),
                       ("Chancellor Uni Conference Table (L2400 D1200 H750)", "")):
        files = engines.draw(build(name, desc), "t/%s" % name.split("(")[0].strip().replace(" ", "_"))
        assert files.get("pdf") and os.path.exists(files["pdf"]), files
        assert all(ch["ok"] for ch in files.get("checks", [])), files.get("checks")
