"""Issue #115: room and item names from a client's drawing go into the plan picture escaped, so the SVG is valid XML and the
name shows as written ("A & B <C>"). Also: an old plan read by an earlier desk (no label point), an empty name."""
import os, sys
import xml.etree.ElementTree as ET
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from desk import plan as planmod

NS = "{http://www.w3.org/2000/svg}"


def plan(name, at=True):
    r = dict(id=1, name=name, poly=[[0, 0], [5000, 0], [5000, 4000], [0, 4000]], area_m2=20.0, w=5000, l=4000)
    if at:
        r["at"] = [2500, 2000]
    return dict(units="mm", bbox=[0, 0, 5000, 4000], walls=[dict(a=[0, 0], b=[5000, 0], kind="wall")], doors=[], windows=[], columns=[],
                beams=[], rooms=[r], layers={})


def texts(svg):
    root = ET.fromstring(svg)                                           # fails on an unescaped & or <
    return [t.text for t in root.iter(NS + "text")], [t.text for t in root.iter(NS + "title")]


def test_ampersand_and_angle_brackets_are_escaped():
    t, titles = texts(planmod.svg(plan("A & B <C>")))
    assert "A & B <C>" in t and any(x.startswith("A & B <C>") for x in titles)
    t, _ = texts(planmod.svg(plan("GLASS WARE, CHEMICAL& SOLVENT STORE")))
    assert "GLASS WARE, CHEMICAL& SOLVENT STORE" in t


def test_furniture_names_are_escaped_too():
    items = [dict(id=7, F=[100, 100, 1300, 700], Z=[], name='Desk "R&D" <1>', red=False, sel=False, rot=0)]
    root = ET.fromstring(planmod.svg(plan("Office"), items=items))
    assert 'Desk "R&D" <1>' in [x.text for x in root.iter(NS + "title")]


def test_old_plan_and_empty_name():
    t, _ = texts(planmod.svg(plan("Cabin & Store", at=False)))         # an old plan without a label point
    assert "Cabin & Store" in t
    ET.fromstring(planmod.svg(plan("")))                               # an empty name still makes a valid picture


def test_lab_layout_picture_is_valid_xml():
    path = os.environ.get("TEST_LAB_PLAN", "")
    if not os.path.exists(path):                                        # Kushal's file is not in git
        return
    p, _ = planmod.read_dxf(path, area="First Floor")
    t, _ = texts(planmod.svg(p))
    assert any("CHEMICAL& SOLVENT STORE" in (x or "") for x in t)
