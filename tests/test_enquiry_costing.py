"""v6 N9 part 2 (#265): costing of an enquiry's confirmed BOQ: locked while anything is open, approval by Kushal or
Sushil, a second approval over Rs 25 lakh by the other one, out of date after a BOQ change, the sheet download."""
import os, sys, tempfile, io
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
os.environ["DESK_USERS"] = ("kushal@encoreprimefurniture.com|Kushal Singhal|admin;sushil@encoreprimefurniture.com|Sushil Singhal|admin2;"
                            "sales@encoreprimefurniture.com|Sales One|sales;production@encoreprimefurniture.com|Prod One|production")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import openpyxl
from fastapi.testclient import TestClient
from desk.app import app
from desk import db, costing

c = TestClient(app)
KUSHAL, SUSHIL, SALES, PROD = 1, 2, 3, 4


def login(u):
    c.post("/logout"); c.post("/login/dev/%d" % u)


def enquiry(qty=12, kind="trading"):
    login(KUSHAL)
    wb = openpyxl.Workbook(); ws = wb.active
    ws.append(["S.No", "Description", "Unit", "Qty"]); ws.append(["1", "Cable tray 200 mm", "m", qty]); ws.append(["2", "Wall panelling", "sqft", 10])
    b = io.BytesIO(); wb.save(b)
    loc = c.post("/enquiries/new", data=dict(client="Cost client", kind=kind), files=[("files", ("BOQ.xlsx", b.getvalue(), "application/octet-stream"))],
                 follow_redirects=False).headers["location"]
    c.post(loc + "/read")
    n = loc.rsplit("/", 1)[1]
    with db.Session() as s:
        e = s.query(db.Enquiry).filter_by(number=n).one()
        lid = s.query(db.ReqLine).filter_by(enquiry_id=e.id, serial="1").one().id
    return n, lid


def test_locked_until_confirmed_and_costed():
    n, lid = enquiry()
    sh = costing.sheet(n)
    assert "Confirm the BOQ first" in sh["opens"]
    c.post("/enquiries/lines/%d/save" % lid, data=dict(tag="trading", qty="12"))
    c.post("/enquiries/%s/confirm" % n)
    sh = costing.sheet(n)
    assert any("No cost yet" in o for o in sh["opens"]) and len(sh["rows"]) == 1           # not our scope is not costed
    r = c.post("/enquiries/%s/costing/approve" % n, follow_redirects=False)
    assert "Still%20open" in r.headers["location"]
    c.post("/enquiries/lines/%d/cost" % lid, data=dict(cost="1,000"))
    sh = costing.sheet(n)
    assert not sh["opens"] and sh["totals"]["factory"] == 12000 and sh["totals"]["total"] == 12000 + 3600 + 3120 + 3500
    page = c.get("/enquiries/%s/costing" % n).text
    assert "Quoted, before GST" in page and "Approve costing" in page
    r = c.post("/enquiries/%s/costing/approve" % n, follow_redirects=False)
    assert "Costing%20approved" in r.headers["location"]
    with db.Session() as s:
        e = s.query(db.Enquiry).filter_by(number=n).one()
        co = s.query(db.Costing).filter_by(enquiry_id=e.id).one()
        assert e.status == "costed" and co.rates["margin_pct"] == 30 and co.approved_by == "Kushal Singhal"
    # a BOQ change after approval: the approved costing is out of date
    c.post("/enquiries/lines/%d/save" % lid, data=dict(tag="trading", qty="20"))
    assert any("not yet confirmed" in o for o in costing.sheet(n)["opens"])
    c.post("/enquiries/%s/confirm" % n)
    assert not costing.sheet(n)["current"]
    assert "Approved costing is for Rev 1" in c.get("/enquiries/%s/costing" % n).text


def test_second_approval_over_25_lakh():
    n, lid = enquiry(qty=3000)
    c.post("/enquiries/lines/%d/save" % lid, data=dict(tag="trading", qty="3000"))
    c.post("/enquiries/%s/confirm" % n)
    c.post("/enquiries/lines/%d/cost" % lid, data=dict(cost="1000"))
    c.post("/enquiries/%s/costing/approve" % n)
    with db.Session() as s:
        assert s.query(db.Costing).order_by(db.Costing.id.desc()).first().status == "waiting"
    r = c.post("/enquiries/%s/costing/approve" % n, follow_redirects=False)           # Kushal again: not the second approval
    assert "other%20of%20Kushal%20or%20Sushil" in r.headers["location"]
    login(SUSHIL)
    c.post("/enquiries/%s/costing/approve" % n)
    with db.Session() as s:
        co = s.query(db.Costing).order_by(db.Costing.id.desc()).first()
        assert co.status == "approved" and co.second_by == "Sushil Singhal"


def test_who_may_and_wrong_values():
    n, lid = enquiry()
    r = c.post("/enquiries/lines/%d/cost" % lid, data=dict(cost="abc"), follow_redirects=False)
    assert "number" in r.headers["location"]
    r = c.post("/enquiries/lines/%d/cost" % lid, data=dict(cost="-5"), follow_redirects=False)
    assert "below%20zero" in r.headers["location"]
    login(SALES)
    assert c.get("/enquiries/%s/costing" % n).status_code == 200
    assert c.post("/enquiries/%s/costing/approve" % n).status_code == 403
    login(PROD)
    assert c.get("/enquiries/%s/costing" % n).status_code == 403
    login(KUSHAL)
    x = c.get("/enquiries/%s/costing.xlsx" % n)
    assert x.status_code == 200 and x.content[:2] == b"PK"


def test_drawn_products_needed():
    n, lid = enquiry(kind="office")
    c.post("/enquiries/lines/%d/save" % lid, data=dict(tag="encore", model="Cable tray system", qty="12"))
    c.post("/enquiries/%s/confirm" % n)
    c.post("/enquiries/lines/%d/cost" % lid, data=dict(cost="500"))
    assert any("Not drawn yet" in o for o in costing.sheet(n)["opens"])                  # an Encore model needs its drawing first
