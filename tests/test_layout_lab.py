"""Layout tool step 1, Kushal's Lab_Layout test (#106): a sheet with several plans asks "Which of these is the floor plan?" with
pictures and reads only that one; rooms come from the room labels (name and W x L), pipe notes and room-number tags are not
rooms; doors are door blocks and door swings on any layer; a column drawn as a hatch and an outline counts once, and a hatched
rectangle on the wall layer is a column; prefab layers are partitions; the plan-layer table on Standards decides what a layer
holds and an unknown busy layer is asked about; old plans read by the earlier desk still open; a sent layout does not change.
The client's own file is never in git: the golden test reads it from TEST_LAB_PLAN when given (skipped otherwise)."""
import os, sys, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
for k in ("BUCKET", "AWS_S3_BUCKET_NAME", "SMTP_PASSWORD", "ANTHROPIC_API_KEY"):
    os.environ.pop(k, None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from fastapi.testclient import TestClient
from desk.app import app
from desk import db, layout, plan as planmod, standards
from tests import planfixture

R = "Q-2026-10-444"
A = "/orders/" + R
c = TestClient(app)
TMP = tempfile.mkdtemp()
JUNK = ('OD TC', 'F- 01', 'CHAIR', 'FLOOR', 'SCHEMATIC')


def as_(uid):
    c.post("/logout"); c.post("/login/dev/%d" % uid)


def sheet():
    p = os.path.join(TMP, "sheet%d.dxf" % len(os.listdir(TMP)))
    return open(planfixture.make_sheet(p), "rb").read()


def up(name, data):
    return c.post(A + "/layout/plan", files={"file": (name, data, "application/octet-stream")}, follow_redirects=False)


def oid():
    with db.Session() as s:
        return s.query(db.Order).filter_by(source_ref=R).one().id


def qi(lay, key):
    return [q["key"] for q in lay.questions].index(key)


def test_two_plans_on_one_sheet_labels_doors_columns_partitions():
    as_(1); c.get(A)
    assert up("sheet.dxf", sheet()).status_code == 303
    lay = layout.current(oid())
    q = lay.questions[qi(lay, "plan_area")]
    assert q["options"] == ["Ground Floor", "First Floor"] and len(q["thumbs"]) == 2 and q["thumbs"][0].startswith("<svg")
    page = c.get(A + "/layout").text
    assert "Which of these is the floor plan" in page and page.count('aria-hidden="true" style="background:#fff"') >= 2
    assert c.post(A + "/layout/plan-ok", follow_redirects=False).status_code == 400            # the plan area is not chosen yet
    c.post(A + "/layout/answer", data={"k": qi(lay, "plan_area"), "value": "First Floor"})
    lay = layout.current(oid())
    p = lay.plan
    assert p["area"] == "First Floor" and p["bbox"][0] >= 19000                                # only that plan is read
    rooms = {r["name"]: r for r in p["rooms"]}
    assert set(rooms) == {"MD CABIN", "STORE", "OPEN OFFICE"}, sorted(rooms)
    assert (rooms["MD CABIN"]["w"], rooms["MD CABIN"]["l"]) == (5770, 3770)                   # name and size in one label
    assert (rooms["STORE"]["w"], rooms["STORE"]["l"]) == (5770, 3770)                         # a room tag and its size just below
    assert (rooms["OPEN OFFICE"]["w"], rooms["OPEN OFFICE"]["l"]) == (5700, 7500)
    assert not any(j in n for n in rooms for j in JUNK)
    assert len(p["doors"]) == 2                                                                # a door block and a loose swing on layer 0
    assert len(p["columns"]) == 2                                                              # hatch + outline once; hatched rectangle on WALL
    assert {w["kind"] for w in p["walls"]} == {"wall", "partition"}
    assert sum(w["kind"] == "partition" for w in p["walls"]) == 5                              # prefab wall + 50MM PREFAB
    # the unknown busy layer is a question; answering it reads the plan again and keeps the plan area
    lay = layout.current(oid())
    k = qi(lay, "layer:XLINES")
    assert layout.open_questions(lay) and "Plan layers" not in c.get(A + "/layout").text
    c.post(A + "/layout/answer", data={"k": k, "value": dict(planmod.ROLES)["ignore"]})
    lay = layout.current(oid())
    assert not layout.open_questions(lay) and lay.plan["area"] == "First Floor"
    assert {q["key"] for q in lay.questions} >= {"plan_area", "layer:XLINES"}
    # the plan on screen: thin walls, one name per room
    svg = c.get(A + "/layout/plan.svg").text
    assert svg.count(">MD CABIN</text>") == 1
    assert c.post(A + "/layout/plan-ok", follow_redirects=False).status_code == 303


def test_layer_table_on_standards():
    as_(1)
    page = c.get("/standards").text
    assert "Plan layers" in page and "prefab, drywall" in page
    with db.Session() as s:
        row = s.query(db.Standard).filter_by(kind="layer", note="partition").one()
    assert c.post("/standards/%d" % row.id, data={"item": row.item, "note": ""}, follow_redirects=False).status_code == 400   # empty
    assert c.post("/standards/%d" % row.id, data={"item": row.item, "note": "sofa"}, follow_redirects=False).status_code == 400  # not a role
    assert c.post("/standards/%d" % row.id, data={"item": row.item, "note": "wall"}, follow_redirects=False).status_code == 303
    assert ("prefab, drywall, gypsum, partition, ptn", "wall") in standards.layer_table()
    p, _ = planmod.read_dxf(planfixture.make_sheet(os.path.join(TMP, "t.dxf")), area="First Floor", table=standards.layer_table())
    assert not any(w["kind"] == "partition" for w in p["walls"])                               # the next read follows the table
    c.post("/standards/%d" % row.id, data={"item": row.item, "note": "partition"})


def test_old_plan_from_the_earlier_desk_still_opens():
    as_(1)
    old = dict(units="mm", bbox=[0, 0, 10000, 6000], walls=[dict(a=[0, 0], b=[10000, 0], kind="wall")], doors=[], windows=[], columns=[], beams=[],
               rooms=[dict(id=1, name="WORK HALL", poly=[[0, 0], [7000, 0], [7000, 6000], [0, 6000]], area_m2=42.0, w=7000, l=6000)], layers={})
    with db.Session() as s:
        s.add(db.Layout(order_id=oid(), source_kind="dxf", by="old", plan=old, questions=[dict(key="wall_layers_done", text="Walls are on layer X", options=[], answer="X")]))
        s.commit()
    assert "WORK HALL" in c.get(A + "/layout").text
    assert c.get(A + "/layout/plan.svg").text.count(">WORK HALL</text>") == 1
    assert planmod.reader_answers(layout.current(oid()).questions) == dict(layers={"X": "wall"}, area=None)
    assert planmod.reader_answers([dict(key="plan_area", text="", options=[], answer="")]) == dict(layers={}, area=None)   # empty answer


def test_sent_layout_answers_nothing():
    as_(1)
    assert up("sheet.dxf", sheet()).status_code == 303
    lay = layout.current(oid())
    with db.Session() as s:
        s.get(db.Layout, lay.id).status = "sent"; s.commit()
        before = sorted((x.id, x.status) for x in s.query(db.Revision))                       # products and a waiting AI change untouched
    r = c.post(A + "/layout/answer", data={"k": qi(lay, "plan_area"), "value": "First Floor"}, follow_redirects=False)
    assert r.status_code == 400
    assert layout.current(oid()).plan["area"] == lay.plan["area"]
    with db.Session() as s:
        assert sorted((x.id, x.status) for x in s.query(db.Revision)) == before


@pytest.mark.skipif(not os.path.exists(os.environ.get("TEST_LAB_PLAN", "")), reason="Kushal's Lab_Layout.dxf is not in git; set TEST_LAB_PLAN to its path")
def test_lab_layout_golden():
    path = os.environ["TEST_LAB_PLAN"]
    p, qs = planmod.read_dxf(path)
    area = next(q for q in qs if q["key"] == "plan_area")
    assert sorted(area["options"]) == ["First Floor", "Ground Floor"]                          # the part copy and the detail are not plans
    total = 0
    for a in area["options"]:
        p, _ = planmod.read_dxf(path, area=a, layers={"0": "ignore"})
        names = [r["name"] for r in p["rooms"]]
        total += len(names)
        assert not any(j in n for n in names for j in JUNK), names
        assert all(r["w"] > 0 and r["l"] > 0 for r in p["rooms"])
        assert len(p["doors"]) > 5 and 10 <= len(p["columns"]) <= 40, (a, len(p["doors"]), len(p["columns"]))
        if a == "First Floor":
            assert sum(w["kind"] == "partition" for w in p["walls"]) > 50
            r = {x["name"]: x for x in p["rooms"]}
            assert (r["M.D.-2 ROOM"]["w"], r["M.D.-2 ROOM"]["l"]) == (3600, 4311)
            assert (r["WORKING STATION"]["w"], r["WORKING STATION"]["l"]) == (2945, 4165)
            assert "CHEMICAL TEST LAB." in r and (r["CHEMICAL TEST LAB."]["w"], r["CHEMICAL TEST LAB."]["l"]) == (4280, 4342)
    assert 80 <= total <= 100, total
