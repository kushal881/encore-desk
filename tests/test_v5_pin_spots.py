"""v5 N17 (desk #184): where a question's ? / ! pin goes on the drawing, from the drawing's own part map.
Covers: each question type on real drawings (cabinet with shutters and shelves, pedestal with drawers, workstation,
planter, kitchen) when ENGINES_DIR is set; the product as a whole for size and notes; solid parts before dashed ones and the
front view first; old data (a drawing made before part maps: no pin, never an error); an approved drawing and a drawing with
an AI change waiting (the spot comes from that drawing's own saved map, nothing is redrawn); empty values."""
import os, sys, json, glob, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from desk import parts, engines


def P(name, view, box, hidden=False, kind="box"):
    return dict(part=name, view=view, kind=kind, hidden=hidden, order=1, box=box, outline=[[box[0], box[1]], [box[2], box[1]], [box[2], box[3]], [box[0], box[3]]])


MAP = [P("top", "front", [0.30, 0.20, 0.70, 0.22]), P("side_L", "front", [0.30, 0.22, 0.32, 0.50]), P("side_R", "front", [0.68, 0.22, 0.70, 0.50]),
       P("drawer_front", "front", [0.32, 0.22, 0.68, 0.30]), P("drawer_front", "front", [0.32, 0.30, 0.68, 0.38]),
       P("shelf", "front", [0.32, 0.40, 0.68, 0.41], hidden=True), P("shutter", "front", [0.32, 0.38, 0.68, 0.50]),
       P("shelf", "iso", [0.75, 0.30, 0.90, 0.32]), P("hole_1", "front", [0.40, 0.40, 0.41, 0.41], kind="hole"),
       P("handle_drawer", "front", [0.48, 0.25, 0.52, 0.26], kind="prism")]


def test_spots_on_a_made_up_map():
    s = parts.pin_spot(MAP, "drawers")                                   # the first (top) drawer, not between two
    assert (s["x"], s["y"], s["view"], s["name"]) == (0.5, 0.26, "front", "Drawer front (front view)")
    assert parts.pin_spot(MAP, "hinge")["name"] == "Shutter (front view)"
    s = parts.pin_spot(MAP, "shelves")                                   # only dashed in the front view: still the front view
    assert s["view"] == "front" and s["name"] == "Shelf (front view)" and s["hidden"]
    assert parts.pin_spot(MAP, "drawers")["hidden"] is False
    s = parts.pin_spot([P("unit_b1_side_L", "front", [0.1, 0.5, 0.12, 0.8]), P("unit_b3_shutter", "front", [0.5, 0.5, 0.7, 0.8])], "base_run")
    assert s["name"] == "Base units (front view)" and s["x"] == 0.4                    # the whole row of base units
    s = parts.pin_spot(MAP, "size")                                      # the product as a whole
    assert s["name"] == "The product (front view)" and (s["x"], s["y"]) == (0.5, 0.35)
    assert parts.pin_spot(MAP, "note")["part"] == ""
    assert parts.pin_spot(MAP, "handles")["name"] == "Handle (front view)"
    # a part only in another view: that view
    assert parts.pin_spot([P("shelf", "iso", [0.7, 0.3, 0.9, 0.32])], "shelves")["view"] == "iso"


def test_old_data_and_empty_values():
    assert parts.pin_spot(None, "drawers") is None                       # a drawing made before part maps
    assert parts.pin_spot(parts.load("/no/such/parts.json"), "size") is None
    assert parts.pin_spot([], "size") is None
    assert parts.pin_spot(MAP, "") is None and parts.pin_spot(MAP, None) is None
    assert parts.pin_spot(MAP, "something new") is None                  # a question the desk does not place: chat only
    assert parts.pin_spot(MAP, "plants") is None                         # nothing of it on this sheet
    assert parts.pin_spot([P("hole", "front", [0.4, 0.4, 0.41, 0.41], kind="hole")], "size") is None   # nothing visible


def test_approved_and_ai_waiting_drawings_use_their_own_saved_map(tmp_path):
    """The spot is read from the part map saved with that drawing or revision; nothing is drawn again."""
    from types import SimpleNamespace as NS
    from desk.app import _part_map
    import datetime
    f = tmp_path / "parts.json"
    f.write_text(json.dumps(dict(sheet=1, parts=MAP)))
    made = datetime.datetime(2026, 12, 1, 10, 0, tzinfo=datetime.timezone.utc)
    approved = NS(id=7, files=dict(parts=str(f)))                        # an approved (locked) revision
    waiting = NS(files=dict(parts=str(f)), made_at=made)                 # the drawing an AI change waits on
    l = NS(revisions=[approved], drawing=waiting)
    assert parts.pin_spot(_part_map(l, "r7"), "hinge")["name"] == "Shutter (front view)"
    assert parts.pin_spot(_part_map(l, "d%d" % int(made.timestamp())), "drawers")["view"] == "front"
    assert _part_map(l, "d1") is None and parts.pin_spot(_part_map(l, "d1"), "drawers") is None    # another drawing
    assert parts.pin_spot(_part_map(NS(revisions=[NS(id=8, files={})], drawing=None), "r8"), "size") is None   # old revision


CASES = {"item_cabinet_shutters_partition_shelves.json": {"size": "The product", "hinge": "Shutter", "shelves": "Shelf"},
         "item_pedestal_3drawer.json": {"drawers": "Drawer front", "handles": "Handle"},
         "item_workstation_loop_leg.json": {"size": "The product"},
         "item_kitchen_straight.json": {"base_run": "Base units", "handles": "Handle"}}


@pytest.mark.parametrize("name", sorted(CASES))
def test_on_real_drawings(name):
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    path = os.path.join(engines.ENGINES_DIR, "templates", name)
    if not os.path.exists(path):
        pytest.skip("no such template in these engines")
    res = engines.draw(json.load(open(path)), "pins/" + name[:-5])
    pm = parts.load(res.get("parts"))
    assert pm, "these engines gave no part map"
    for key, words in CASES[name].items():
        s = parts.pin_spot(pm, key)
        assert s and s["view"] == "front" and s["name"].startswith(words), (key, s)
        assert 0 < s["x"] < 1 and 0 < s["y"] < 1
        # the spot really is on that part: reading the marker there gives the same part back (for single parts)
        if s["part"] and not s["hidden"]:
            hit = parts.part_at(pm, s["x"], s["y"])
            assert hit and parts.plain_name(hit["part"]).split(" (")[0] == parts.plain_name(s["part"]).split(" (")[0], (key, hit, s)


def test_planter_fixture():
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    fx = os.path.join(engines.ENGINES_DIR, "tests", "fixtures", "planter_storage_curved.json")
    if not os.path.exists(fx):
        pytest.skip("no planter fixture in these engines")
    pm = parts.load(engines.draw(json.load(open(fx)), "pins/planter").get("parts"))
    s = parts.pin_spot(pm, "plants")
    assert s and s["name"].startswith("Planter")
