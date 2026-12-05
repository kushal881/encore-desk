"""Modular kitchen on the desk (approved engines v17+, Encore kitchen standard of 28-Nov-2026): a quotation line with
"kitchen" in its name is a kitchen; the desk asks only what the standard doesn't decide (base units, wall units, handles)
and the approved engine draws it. Covers old lines (other products unchanged), empty / missing values (no runs, a width that
is not standard, two sinks, an unreadable run), an older engine without the kitchen, accessories on the BOM.
Needs ENGINES_DIR (approved engines v17 or later for the drawing)."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from types import SimpleNamespace as NS
import pytest
from desk.sources.sample import SampleSource
from desk.reading import read_line
from desk import spec, engines

DESC = """Base units: 600 sink, 800, 800, 800
Wall units: 600, 800, 800, 800
Handles: Base only
Laminate: FROSTY WHITE
Accessories: Cutlery tray x2 (base 2); Double dustbin, pull-out (base 1); Dish rack 900 (wall 2)
Kitchen"""


def _order():
    o = SampleSource().get_order("Q-2026-10-444")
    return NS(client=NS(name=o.client_name), delivery=o.delivery, source_ref=o.ref)


def has_kitchen():
    return bool(engines.ENGINES_DIR) and os.path.exists(os.path.join(engines.ENGINES_DIR, "templates", "item_kitchen_straight.json"))


def test_reading_a_kitchen_line():
    r = read_line("Modular kitchen (Sudeva)", DESC)
    assert r["family"] == "kitchen" and r["questions"] == []             # everything given: nothing to ask, no size question
    r = read_line("Modular Kitchen", "Laminate: FROSTY WHITE")
    keys = [q["key"] for q in r["questions"]]
    assert keys == ["base_run", "wall_run", "handles"]                    # only what the standard doesn't decide
    assert next(q for q in r["questions"] if q["key"] == "handles")["options"] == ["Base and wall", "Base only", "Wall only", "None"]
    # old lines: other products read as before
    assert read_line("Storage ESP 01", "Size: L1200 D450 H750mm")["family"] == "storage"
    assert read_line("Kitchen storage unit", "")["family"] == "kitchen"   # "kitchen" in the name wins
    assert ("Modular kitchen (straight wall)", "kitchen") in __import__("desk.reading", fromlist=["TYPE_OPTIONS"]).TYPE_OPTIONS


def test_modules_and_accessories_read_or_asked():
    assert spec.kitchen_modules("600 sink, 800, 800 + 800", "base") == [dict(w=600, kind="sink"), dict(w=800), dict(w=800), dict(w=800)]
    assert spec.kitchen_modules("None", "wall") == [] and spec.kitchen_modules("", "wall") == []
    with pytest.raises(spec.CannotDraw, match="not a kitchen standard width"):
        spec.kitchen_modules("600, 750", "base")
    with pytest.raises(spec.CannotDraw, match="could not be read"):
        spec.kitchen_modules("600, tall unit", "base")
    assert spec.kitchen_accessories("Cutlery tray x2 (base 2); Dustbin") == [dict(item="Cutlery tray", qty=2, module="base 2"),
                                                                             dict(item="Dustbin", qty=1, module="the kitchen")]


@pytest.mark.skipif(not has_kitchen(), reason="needs approved engines v17 or later")
def test_kitchen_spec_and_drawing():
    line = NS(name="Modular kitchen (Sudeva)", description=DESC, qty=1)
    sp = spec.build(engines.ENGINES_DIR, _order(), line, read_line(line.name, line.description), {}, 4)
    m = sp["model"]
    assert m["type"] == "kitchen" and [b["w"] for b in m["base"]["modules"]] == [600, 800, 800, 800] and m["base"]["modules"][0]["kind"] == "sink"
    assert [w["w"] for w in m["wall"]["modules"]] == [600, 800, 800, 800]
    assert m["handles_base"] and not m["handles_wall"]
    assert m["accessories"][0] == dict(item="Cutlery tray", qty=2, module="base 2") and len(m["accessories"]) == 3
    D = m["base"]["D"]                                                   # 560 from engines v68 on (Kushal 4-Dec-2026), 580 before
    assert D in (560, 580)
    assert sp["item"]["product_code"] == "3000 x %d x 840 + wall units 3000 x 350 x 600" % D and sp["item"]["serial"] == "04"
    assert sp["swatches"][0]["code"] == "FROSTY WHITE"
    files = engines.draw(sp, "test/kitchen-desk")
    assert os.path.exists(files["pdf"]) and files.get("pages", 1) >= 1
    # answers instead of lines on the quotation: the same kitchen
    line2 = NS(name="Modular kitchen", description="Laminate: FROSTY WHITE", qty=1)
    sp2 = spec.build(engines.ENGINES_DIR, _order(), line2, read_line(line2.name, line2.description),
                     dict(base_run="600 sink, 800, 800, 800", wall_run="None", handles="None"), 5)
    assert sp2["model"]["wall"]["modules"] == [] and not sp2["model"]["handles_base"] and sp2["item"]["product_code"] == "3000 x %d x 840" % D
    assert not sp2["model"]["accessories"] and not any(n.startswith("Accessories") for n in sp2["notes"])


@pytest.mark.skipif(not has_kitchen(), reason="needs approved engines v17 or later")
def test_kitchen_refusals():
    o = _order()
    for desc, why in (("Handles: None", "No kitchen units given"), ("Base units: 600 sink, 600 sink\nHandles: None", "More than one sink")):
        line = NS(name="Modular kitchen", description=desc, qty=1)
        with pytest.raises(spec.CannotDraw, match=why):
            spec.build(engines.ENGINES_DIR, o, line, read_line(line.name, line.description), {}, 1)


def test_older_engine_without_the_kitchen(tmp_path):
    (tmp_path / "templates").mkdir()
    line = NS(name="Modular kitchen", description=DESC, qty=1)
    with pytest.raises(spec.CannotDraw, match="no kitchen yet"):
        spec.build(str(tmp_path), _order(), line, read_line(line.name, line.description), {}, 1)
