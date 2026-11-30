"""Layout tool steps 2 and 3 (issues #102 / #103): rooms and site sizes, then the brief per room.
Rooms are made from the confirmed plan (also for a layout confirmed before this version); a room without a size asks instead
of guessing; the site size replaces the client's and every difference is recorded; site-verified needs a site size; the brief
is one line per item and a line without a quantity asks; a sent layout can't be changed; the steps can't be skipped."""
import os, sys, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
for k in ("BUCKET", "AWS_S3_BUCKET_NAME", "SMTP_PASSWORD", "ANTHROPIC_API_KEY"):
    os.environ.pop(k, None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from fastapi.testclient import TestClient
from desk.app import app
from desk import db, layout, layoutrooms as LR
from tests import planfixture

R = "Q-2026-10-444"
A = "/orders/" + R
c = TestClient(app)
TMP = tempfile.mkdtemp()


def as_(uid):
    c.post("/logout"); c.post("/login/dev/%d" % uid)


def oid():
    with db.Session() as s:
        return s.query(db.Order).filter_by(source_ref=R).one().id


def lay():
    return layout.current(oid())


def rows():
    return {r.name: r for r in LR.rooms(lay())}


def post(path, **data):
    return c.post(A + "/layout" + path, data=data, follow_redirects=False)


def test_parse_line():
    b = LR.parse_line("24 linear workstations 1200 x 600")
    assert (b["qty"], b["what"], b["sizes"], b["ask"]) == (24, "linear workstations", [1200, 600], "")
    assert LR.parse_line("manager table")["ask"].startswith("How many?")       # no quantity: asked, not 1
    assert LR.parse_line("1200 x 600 table")["qty"] is None                      # a size is not a quantity
    assert LR.parse_line("3 1200x600")["ask"].startswith("Which item?")
    assert LR.parse_line("0 sofa")["ask"]
    assert LR.parse_line("2 nos visitor chairs")["qty"] == 2


def test_rooms_and_brief():
    as_(1); c.get(A)
    p = os.path.join(TMP, "plan.dxf"); planfixture.make(p)
    c.post(A + "/layout/plan", files={"file": ("plan.dxf", open(p, "rb").read(), "application/octet-stream")})
    # steps can't be skipped: before the plan is confirmed, no rooms and the rooms step opens step 1
    assert post("/rooms-ok").status_code == 400
    assert "1. Plan" in c.get(A + "/layout?step=brief").text
    assert post("/plan-ok").status_code == 303
    # old data: a layout confirmed before this version has no room rows; they are made when the rooms step opens
    with db.Session() as s:
        assert s.query(db.LayoutRoom).count() == 0
    page = c.get(A + "/layout?step=rooms").text
    assert "2. Rooms and site sizes" in page and "Not site-verified" in page
    rs = rows()
    assert set(rs) == {"WORK HALL", "MD CABIN"}
    hall = rs["WORK HALL"]
    assert (hall.client_w, hall.client_l) == (7000, 6000) and LR.size(hall) == (7000, 6000)
    # site-verified needs a site size; one of width / length alone is refused; letters are refused
    assert post("/room/%d" % hall.id, verified="1").status_code == 400
    assert post("/room/%d" % hall.id, site_w="6950").status_code == 400
    assert post("/room/%d" % hall.id, site_w="abc", site_l="6000").status_code == 400
    # the site size replaces the client's; the difference shows and is recorded
    assert post("/room/%d" % hall.id, name="WORK HALL", site_w="6900", site_l="6000", verified="1").status_code == 303
    hall = rows()["WORK HALL"]
    assert LR.size(hall) == (6900, 6000) and LR.differs(hall) and hall.verified and hall.verified_by
    with db.Session() as s:
        log = {(x.field, x.old, x.new) for x in s.query(db.LayoutRoomLog).filter_by(room_id=hall.id)}
    assert ("site_w", "", "6900") in log and ("verified", "False", "True") in log
    page = c.get(A + "/layout?step=rooms").text
    assert "differs" in page and "Site-verified on" in page and "1 differ" in page
    # a room with no size at all (as from an unreadable sketch) asks instead of guessing
    cab = rows()["MD CABIN"]
    with db.Session() as s:
        x = s.get(db.LayoutRoom, cab.id); x.client_w = x.client_l = None; s.commit()
    r = post("/rooms-ok")
    assert r.status_code == 400 and "What is the size of MD CABIN" in r.text
    assert post("/room/%d" % cab.id, site_w="3000", site_l="6000").status_code == 303
    assert post("/rooms-ok").status_code == 303 and LR.reached(lay()) == 2
    # the brief: empty refused; a line without a quantity asks and blocks "Brief is done"
    assert post("/brief-ok").status_code == 400
    post("/room/%d/brief" % hall.id, text="24 linear workstations 1200 x 600\nmanager table\n\n")
    hall = rows()["WORK HALL"]
    assert [b["qty"] for b in hall.brief] == [24, None]
    page = c.get(A + "/layout?step=brief&room=%d" % hall.room).text
    assert "How many?" in page and "1 to answer" in page
    assert post("/brief-ok").status_code == 400
    post("/room/%d/brief/1/del" % hall.id)
    post("/room/%d/brief" % hall.id, text="1 manager table 1800 x 900")
    assert post("/room/%d/brief/9/del" % hall.id).status_code == 400
    assert post("/brief-ok").status_code == 303 and LR.reached(lay()) == 3
    assert "Brief done" in c.get(A + "/layout?step=brief").text
    # sizes stay editable after the brief (site sizes can come in any time)
    assert post("/room/%d" % hall.id, site_w="6950", site_l="6000").status_code == 303
    # coordinator may edit; production may not
    with db.Session() as s:
        s.add(db.User(email="production@encoreprimefurniture.com", name="Prod", role="production")); s.commit()
        pid = s.query(db.User).filter_by(name="Prod").one().id
    as_(pid)
    assert post("/room/%d" % hall.id, site_w="7000", site_l="6000").status_code == 403
    as_(3)
    assert post("/room/%d/brief" % hall.id, text="2 visitor chairs").status_code == 303
    # a sent layout is locked: no size or brief change, the page shows no Save buttons
    as_(1)
    with db.Session() as s:
        s.get(db.Layout, lay().id).status = "sent"; s.commit()
        before = sorted((x.id, x.status) for x in s.query(db.Revision))
    assert post("/room/%d" % hall.id, site_w="7100", site_l="6000").status_code == 400
    assert post("/room/%d/brief" % hall.id, text="1 sofa").status_code == 400
    assert ">Save</button>" not in c.get(A + "/layout?step=rooms").text
    with db.Session() as s:                                               # drawings (and any AI change waiting) untouched
        assert sorted((x.id, x.status) for x in s.query(db.Revision)) == before
    # another project's room can't be changed through this one
    assert post("/room/99999", site_w="3000", site_l="3000").status_code in (400, 404)
