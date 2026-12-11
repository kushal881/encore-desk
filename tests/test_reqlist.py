"""v6 N5 (desk #261): the BOQ (Requirement List): auto tags, deciding lines, split / add / remove, terms, confirm as a
revision, compare revisions, and who may use it."""
import os, sys, tempfile, io
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
os.environ["DESK_USERS"] = ("kushal@encoreprimefurniture.com|Kushal Singhal|admin;production@encoreprimefurniture.com|Prod One|production")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import openpyxl
from fastapi.testclient import TestClient
from desk.app import app
from desk import db, reqlist

c = TestClient(app)


def boq():
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "BOQ"
    ws.append(["S.No", "Description", "Unit", "Qty"])
    ws.append([None, "Open office", None, None])
    ws.append(["1", "Workstation linear 1200 x 600 with pin-up screen", "Nos", 12])
    ws.append(["2", "Workstation chair, mesh back", "Nos", 12])
    ws.append(["3", "Wall panelling in laminate", "Sqft", 200])
    ws.append(["4", "Storage 900 x 450 x 750", "Nos", 4])
    ws.append([None, "Warranty shall be 5 years on all chairs.", None, None])
    b = io.BytesIO(); wb.save(b); return b.getvalue()


def setup_enquiry():
    c.post("/login/dev/1")
    loc = c.post("/enquiries/new", data=dict(client="Made-up Client", kind="boq"),
                 files=[("files", ("BOQ.xlsx", boq(), "application/octet-stream"))], follow_redirects=False).headers["location"]
    c.post(loc + "/read")
    return loc.rsplit("/", 1)[1]


def lines(number):
    with db.Session() as s:
        e = s.query(db.Enquiry).filter_by(number=number).one()
        out = {l.serial or l.text[:12]: l for l in s.query(db.ReqLine).filter_by(enquiry_id=e.id) if not l.removed_at}
        s.expunge_all()
    return out


def test_auto_tags():
    assert reqlist.auto_tag("Workstation chair, mesh back") == "bought"
    assert reqlist.auto_tag("Wall panelling in laminate") == "scope"
    assert reqlist.auto_tag("Storage 900 x 450") == "to_confirm"
    assert reqlist.auto_tag("anything", "term") == "to_confirm"


def test_decide_confirm_compare():
    n = setup_enquiry()
    L = lines(n)
    assert L["2"].tag == "bought" and L["3"].tag == "scope" and L["1"].tag == "to_confirm"
    page = c.get("/enquiries/%s/list" % n).text
    assert "BOQ" in page and "Choose how it is supplied" in page and "Accept or except this term" in page
    r = c.post("/enquiries/%s/confirm" % n, follow_redirects=False)                   # blocked: lines to decide
    assert "still%20to%20decide" in r.headers["location"] or "still to decide" in r.headers["location"]
    c.post("/enquiries/lines/%d/save" % L["1"].id, data=dict(tag="encore", model="ZEE linear 1200 x 600", qty="12"))
    c.post("/enquiries/lines/%d/save" % L["2"].id, data=dict(tag="bought", model="Evolve EEC 589", qty="12"))
    c.post("/enquiries/lines/%d/save" % L["4"].id, data=dict(tag="encore", model="", qty="4"))          # model missing
    assert "Pick the Encore model" in c.get("/enquiries/%s/list?show=open" % n).text
    c.post("/enquiries/lines/%d/save" % L["4"].id, data=dict(tag="encore", model="Storage 2 drawer 2 shutter", qty="4"))
    term = [l for l in L.values() if l.kind == "term"][0]
    c.post("/enquiries/lines/%d/save" % term.id, data=dict(tag="except", note=""))
    assert "Write the exception" in c.get("/enquiries/%s/list" % n).text
    c.post("/enquiries/lines/%d/save" % term.id, data=dict(tag="except", note="As per Encore warranty"))
    r = c.post("/enquiries/%s/confirm" % n, follow_redirects=False)
    assert "Rev%201" in r.headers["location"] or "Rev 1" in r.headers["location"]
    with db.Session() as s:
        e = s.query(db.Enquiry).filter_by(number=n).one()
        assert e.list_rev == 1 and e.status == "confirmed" and s.query(db.ReqListRev).filter_by(enquiry_id=e.id).count() == 1
    # client change: qty, split, add, remove -> Rev 2
    c.post("/enquiries/lines/%d/save" % L["1"].id, data=dict(tag="encore", model="ZEE linear 1200 x 600", qty="16"))
    r = c.post("/enquiries/lines/%d/split" % L["1"].id, data=dict(qty="2", area="Cabin 2"), follow_redirects=False)
    assert "Split" in r.headers["location"]
    bad = c.post("/enquiries/lines/%d/split" % L["1"].id, data=dict(qty="40"), follow_redirects=False)
    assert "error=" in bad.headers["location"]
    c.post("/enquiries/%s/lines/add" % n, data=dict(area="Store", text="Locker 15 doors", qty="2"))
    c.post("/enquiries/lines/%d/remove" % L["2"].id)
    new = [l for l in lines(n).values() if l.text.startswith("Locker")][0]
    c.post("/enquiries/lines/%d/save" % new.id, data=dict(tag="bought", model="Locker 15 door", qty="2"))
    r = c.post("/enquiries/%s/confirm" % n, follow_redirects=False)
    assert "Rev%202" in r.headers["location"] or "Rev 2" in r.headers["location"]
    page = c.get("/enquiries/%s/compare" % n).text
    assert "Rev 1" in page and "Rev 2" in page and "Changed: quantity" in page and "Added" in page and "Removed" in page
    assert "Locker 15 doors" in page and "12 → 14" in page and "Cabin 2" in page
    assert c.get("/enquiries/%s/compare?a=1&b=2" % n).status_code == 200


def test_empty_and_errors():
    c.post("/login/dev/1")
    loc = c.post("/enquiries/new", data=dict(client="No files client"), follow_redirects=False).headers["location"]
    n = loc.rsplit("/", 1)[1]
    assert "Nothing read yet" in c.get("/enquiries/%s/list" % n).text
    r = c.post("/enquiries/%s/confirm" % n, follow_redirects=False)
    assert "empty" in r.headers["location"]
    r = c.post("/enquiries/%s/lines/add" % n, data=dict(text="  "), follow_redirects=False)
    assert "Enter%20the%20item" in r.headers["location"] or "Enter the item" in r.headers["location"]
    assert c.post("/enquiries/lines/999999/save", data=dict(tag="encore")).status_code == 404
    assert c.get("/enquiries/ENQ-1999-0001/list").status_code == 404


def test_bad_qty_and_production():
    n = setup_enquiry()
    L = lines(n)
    r = c.post("/enquiries/lines/%d/save" % L["1"].id, data=dict(tag="encore", qty="twelve"), follow_redirects=False)
    assert "number" in r.headers["location"]
    c.post("/logout"); c.post("/login/dev/2")
    assert c.get("/enquiries/%s/list" % n).status_code == 403
    assert c.post("/enquiries/%s/confirm" % n).status_code == 403


def test_old_enquiry_without_new_columns():
    """Lines read before N5 (no model, no checked) still show and count as undecided."""
    n = setup_enquiry()
    with db.Session() as s:
        l = s.query(db.ReqLine).first()
        l.model, l.checked, l.tag = "", False, "encore"
        s.commit(); s.refresh(l)
        assert "Pick the Encore model" in reqlist.open_points(l)
