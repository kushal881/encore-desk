"""Products from the layout (Kushal 01-Dec-2026, #102 option A): the desk lists the placed furniture for sales to add to the
Odoo quotation (on the approval step and as a CSV) and never creates products itself. Same item and size in several rooms is
one line. Covers: old projects (no layout), before the furniture is confirmed, a sent (locked) layout, production staff,
products / revisions / a waiting AI change untouched."""
import csv, io, os, sys, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
for k in ("BUCKET", "AWS_S3_BUCKET_NAME", "SMTP_PASSWORD", "ANTHROPIC_API_KEY"):
    os.environ.pop(k, None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from fastapi.testclient import TestClient
from desk.app import app
from desk import db, layout, layoutrooms as LR, layoutout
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


def post(path, **data):
    return c.post(A + "/layout" + path, data=data, follow_redirects=False)


def products():
    with db.Session() as s:
        return (sorted((l.no, l.name, l.qty) for l in s.query(db.OrderLine)), sorted((r.id, r.status) for r in s.query(db.Revision)),
                sorted((t.id, t.status) for t in s.query(db.AiTurn)))


def rows(resp):
    return list(csv.reader(io.StringIO(resp.content.decode("utf-8-sig"))))


def test_list_for_odoo():
    as_(1); c.get(A)
    assert c.get(A + "/layout/odoo.csv").status_code == 404               # old project: no layout
    p = os.path.join(TMP, "plan.dxf"); planfixture.make(p)
    c.post(A + "/layout/plan", files={"file": ("plan.dxf", open(p, "rb").read(), "application/octet-stream")})
    post("/plan-ok")
    rs = {r.name: r for r in LR.rooms(lay())}
    hall, cab = rs["WORK HALL"], rs["MD CABIN"]
    post("/room/%d" % hall.id, site_w="7000", site_l="6000", verified="1")
    post("/rooms-ok")
    post("/room/%d/brief" % hall.id, text="6 linear workstations 1200 x 600")
    post("/room/%d/brief" % cab.id, text="1 director table")
    post("/brief-ok"); post("/suggest")
    assert c.get(A + "/layout/odoo.csv").status_code == 404               # furniture not confirmed yet
    assert "For the Odoo quotation" not in c.get(A + "/layout?step=approval").text
    before = products()
    assert post("/furniture-ok").status_code == 303
    page = c.get(A + "/layout?step=approval").text
    assert "For the Odoo quotation" in page and "doesn&#39;t create products" in page.replace("'", "&#39;")
    got = rows(c.get(A + "/layout/odoo.csv"))
    assert got[0] == ["Product", "Size (L x D x H mm)", "Quantity", "Standard / custom", "Rooms"]
    lines = {r[0]: r for r in got[1:]}
    ws = next(r for k, r in lines.items() if "orkstation" in k)
    assert ws[2] == str(sum(x["qty"] for x in layoutout.odoo_list(lay(), LR.rooms(lay())) if "orkstation" in x["item"])) and "WORK HALL" in ws[4]
    assert any("irector" in k for k in lines) and all(r[2].isdigit() and int(r[2]) > 0 for r in got[1:])
    assert products() == before                                           # no product, revision or AI change created or touched
    as_(3)                                                                # a coordinator may download it
    assert c.get(A + "/layout/odoo.csv").status_code == 200
    with db.Session() as s:
        s.add(db.User(email="production2@encoreprimefurniture.com", name="Prod2", role="production")); s.commit()
        pid = s.query(db.User).filter_by(name="Prod2").one().id
    as_(pid)
    assert c.get(A + "/layout/odoo.csv").status_code in (403, 404)
    as_(1)
    with db.Session() as s:                                               # a sent layout (locked) still lists its furniture
        s.get(db.Layout, lay().id).status = "sent"; s.commit()
    assert len(rows(c.get(A + "/layout/odoo.csv"))) == len(got)


def test_same_item_in_two_rooms_is_one_line():
    class L:
        pass
    rows_ = [dict(room="A", item="Linear workstation", size="1200 x 600 x 750", qty=4, std="standard"),
             dict(room="B", item="Linear workstation", size="1200 x 600 x 750", qty=2, std="standard"),
             dict(room="B", item="Linear workstation", size="1350 x 600 x 750", qty=1, std="custom")]
    orig = layoutout.schedule
    layoutout.schedule = lambda lay, rows: rows_
    try:
        got = layoutout.odoo_list(L(), [])
    finally:
        layoutout.schedule = orig
    assert got == [dict(item="Linear workstation", size="1200 x 600 x 750", std="standard", qty=6, rooms=["A", "B"]),
                   dict(item="Linear workstation", size="1350 x 600 x 750", std="custom", qty=1, rooms=["B"])]
