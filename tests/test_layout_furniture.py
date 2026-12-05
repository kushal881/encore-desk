"""Layout tool step 4 (issues #102 / #103): furniture from the brief, by the rules.
Standard sizes before custom; an unsafe custom size is blocked with the nearest safe size; the chair zone is never in an aisle;
what doesn't fit is a red flag, not squeezed; an item the rules can't tell is asked, not guessed; only the brief is placed,
room by room; a move into a clash shows red and blocks "Furniture is right"; a changed brief makes the layout stale; a sent
layout is locked; drawings are untouched."""
import os, sys, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
for k in ("BUCKET", "AWS_S3_BUCKET_NAME", "SMTP_PASSWORD", "ANTHROPIC_API_KEY"):
    os.environ.pop(k, None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from fastapi.testclient import TestClient
from desk.app import app
from desk import db, layout, layoutrooms as LR, layoutfurn as LF, furniture as F
from tests import planfixture

R = "Q-2026-10-444"
A = "/orders/" + R
c = TestClient(app)
TMP = tempfile.mkdtemp()


def as_(uid):
    c.post("/logout"); c.post("/login/dev/%d" % uid)


def lay():
    with db.Session() as s:
        return layout.current(s.query(db.Order).filter_by(source_ref=R).one().id)


def rows():
    return {r.name: r for r in LR.rooms(lay())}


def post(path, **data):
    return c.post(A + "/layout" + path, data=data, follow_redirects=False)


def items(room=None):
    its = LF.items(lay())
    return [i for i in its if room is None or i.room_id == rows()[room].id]


def test_rules():
    clear = dict(chair_zone=700, main_aisle=1200, secondary_aisle=900, conference_wall=900, storage_front=900, door_swing=150,
                 column_passage=600, seating_path=900)
    sh = F.shapes("desk", 0, 0, 1200, 600, 0, clear)
    assert sh["F"] == (0, 0, 1200, 600) and sh["Z"] == [(0, 600, 1200, 1300)] and sh["A"] == [(0, 1300, 1200, 2200)]
    # a desk whose chair zone would fall in another desk's aisle doesn't fit there; its aisle may share another aisle
    taken = []; F.take(taken, sh)
    assert not F.fits(F.shapes("desk", 0, 1300, 1200, 600, 0, clear), (0, 0, 5000, 5000), taken, [])
    assert F.fits(F.shapes("desk", 0, 2900, 1200, 600, 180, clear), (0, 0, 5000, 5000), taken, [])     # facing, aisles shared
    assert not F.fits(F.shapes("desk", 0, 2500, 1200, 600, 180, clear), (0, 0, 5000, 5000), taken, [])  # chair zone in the aisle
    assert F.match("24 linear workstations".split(" ", 1)[1]) == "ws_linear" and F.match("sofa") == "" and F.match("storage") == ""


def test_furniture():
    as_(1); c.get(A)
    p = os.path.join(TMP, "plan.dxf"); planfixture.make(p)
    c.post(A + "/layout/plan", files={"file": ("plan.dxf", open(p, "rb").read(), "application/octet-stream")})
    post("/plan-ok")
    rs = rows()
    hall, cab = rs["WORK HALL"], rs["MD CABIN"]
    # before the brief is done: no furniture step
    assert post("/suggest").status_code == 400
    post("/rooms-ok")
    post("/room/%d/brief" % hall.id, text="8 linear workstations\n24 linear workstations 1200 x 600")
    post("/room/%d/brief" % cab.id, text="1 director table\n2 visitor chairs\n1 sofa\n1 manager table 2000 x 1900")
    assert post("/brief-ok").status_code == 303
    assert "4. Furniture" in c.get(A + "/layout").text and "Suggest layout" in c.get(A + "/layout").text
    assert post("/suggest").status_code == 303
    v = LF.view(lay(), LR.rooms(lay()))
    # only the brief, room by room: 8 + 24 in the hall, 1 + 2 + 1 in the cabin (the sofa is asked about, not placed)
    assert len(items("WORK HALL")) == 32 and len(items("MD CABIN")) == 4
    assert {i.std_key for i in items("WORK HALL")} == {"ws_linear"}
    # standard first: no size in the brief -> a standard size; the brief's 1200 x 600 is standard too
    assert all(not i.custom for i in items("WORK HALL"))
    # what doesn't fit is flagged, not squeezed
    assert any("fit in WORK HALL" in f for f in v["flags"]) and v["unplaced"]
    # the sofa: asked, never guessed
    assert any("sofa" in x["ask"] for _, x in v["asks"])
    # an unsafe custom size is blocked, with the nearest safe size
    mt = [i for i in items("MD CABIN") if i.std_key == "manager_table"][0]
    assert mt.custom and mt.block and mt.block[0]["safe"][1] == 1800
    page = c.get(A + "/layout?step=furniture&room=%d" % cab.room).text
    assert "Nearest safe size" in page and "Which standard item is" in page and "custom" in page
    assert "1 of 1 placed" in page and "2 of 2 placed" in page                # the counts the designer reads
    assert 'class="item"' in page                                        # items drawn on the plan
    assert post("/furniture-ok").status_code == 400
    # fix the brief: answer the sofa, a safe manager table, fewer workstations -> stale until suggested again
    k_sofa = [k for k, b in enumerate(rows()["MD CABIN"].brief) if b["what"] == "sofa"][0]
    assert post("/line/%d/%d/item" % (cab.id, k_sofa), value="nonsense").status_code == 400
    assert post("/line/%d/%d/item" % (cab.id, k_sofa), value="sofa_2").status_code == 303
    assert LF.view(lay(), LR.rooms(lay()))["stale"]
    post("/room/%d/brief/3/del" % cab.id)                                 # the oversized manager table goes
    post("/room/%d/brief/1/del" % hall.id)
    # a size not in the standard can't be picked from the list
    assert post("/line/%d/0/size" % hall.id, value="1111 x 600 x 750").status_code == 400
    assert post("/line/%d/0/size" % hall.id, value="1200 x 600 x 750").status_code == 303
    post("/brief-ok"); post("/suggest")
    v = LF.view(lay(), LR.rooms(lay()))
    assert not v["stale"] and not v["asks"] and not v["blocked"] and not v["flags"] and v["ready"], (v["flags"], v["asks"])
    assert {(i.L, i.D) for i in items("WORK HALL")} == {(1200, 600)}
    # a move into a clash: red, and "Furniture is right" waits
    a, b = items("WORK HALL")[:2]
    assert c.post(A + "/layout/item/%d/move" % a.id, data={"dx": b.x - a.x, "dy": b.y - a.y}, follow_redirects=False).status_code == 303
    v = LF.view(lay(), LR.rooms(lay()))
    assert a.id in v["clash"] and not v["ready"]
    assert post("/furniture-ok").status_code == 400
    ck = c.get(A + "/layout?step=check").text                                 # the Check step shows the clash as a Fix, button off
    assert ">Fix<" in ck and "moved into a clash" in ck and "disabled>Layout is right" in ck
    assert 'fill="#FEE2E2"' in c.get(A + "/layout?step=furniture&item=%d" % a.id).text
    c.post(A + "/layout/item/%d/move" % a.id, data={"dx": a.x - b.x, "dy": a.y - b.y})                # back
    assert post("/item/%d/rotate" % a.id).status_code == 303 and post("/item/%d/rotate" % a.id).status_code == 303
    v = LF.view(lay(), LR.rooms(lay()))
    if v["clash"]:                                                       # turned into something: suggest again puts it right
        post("/suggest")
    assert post("/furniture-ok").status_code == 303 and LR.reached(lay()) == 4
    ck = c.get(A + "/layout?step=check").text                                 # v5 N29: the Check step lists every rule
    assert "5. Check" in ck and ">OK<" in ck and "Every seat reaches an exit" in ck and ">Confirm<" in ck
    assert "Checked" in c.get(A + "/layout?step=furniture").text and "Layout is right" not in c.get(A + "/layout?step=check").text
    # another layout's item can't be moved through this project
    assert c.post(A + "/layout/item/99999/move", data={"dx": 10, "dy": 0}).status_code == 404
    # production can't change furniture
    with db.Session() as s:
        s.add(db.User(email="production@encoreprimefurniture.com", name="Prod", role="production")); s.commit()
        pid = s.query(db.User).filter_by(name="Prod").one().id
    as_(pid)
    assert post("/suggest").status_code == 403
    # a sent layout is locked; drawings (and any AI change waiting) untouched
    as_(1)
    with db.Session() as s:
        s.get(db.Layout, lay().id).status = "sent"; s.commit()
        before = sorted((x.id, x.status) for x in s.query(db.Revision))
    assert post("/suggest").status_code == 400
    assert c.post(A + "/layout/item/%d/move" % a.id, data={"dx": 10, "dy": 0}).status_code == 400
    assert "Suggest again" not in c.get(A + "/layout?step=furniture").text
    with db.Session() as s:
        assert sorted((x.id, x.status) for x in s.query(db.Revision)) == before
