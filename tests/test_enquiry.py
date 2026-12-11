"""v6 N1 (desk #257): New enquiry from the client's files, before any Odoo quotation.
Numbering, the client match, file checks, who may use it, remove, and that New project and old projects are unchanged."""
import os, sys, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
os.environ["DESK_USERS"] = ("kushal@encoreprimefurniture.com|Kushal Singhal|admin;sales@encoreprimefurniture.com|Sales One|sales;"
                            "production@encoreprimefurniture.com|Prod One|production")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import datetime
from fastapi.testclient import TestClient
from desk.app import app
from desk import db, enquiry

c = TestClient(app)
ADMIN, SALES, PROD = 1, 2, 3
PDF = b"%PDF-1.4 test"
XLSX = b"PK\x03\x04 test sheet"


def login(uid):
    c.post("/logout"); c.post("/login/dev/%d" % uid)


def new(client="Arya Vista Energy Solutions", files=(), **kw):
    data = dict(client=client, contact=kw.get("contact", ""), phone="", email="", site=kw.get("site", ""), kind=kw.get("kind", "office"), notes="")
    return c.post("/enquiries/new", data=data, files=[("files", f) for f in files], follow_redirects=False)


def test_create_number_and_files():
    login(SALES)
    r = new(files=[("plan.pdf", PDF, "application/pdf"), ("BOQ.xlsx", XLSX, "application/octet-stream")], site="Gurugram")
    assert r.status_code == 303
    year = datetime.date.today().year
    assert r.headers["location"] == "/enquiries/ENQ-%d-0001" % year
    page = c.get(r.headers["location"]).text
    assert "Arya Vista Energy Solutions" in page and "plan.pdf" in page and "BOQ.xlsx" in page and "Gurugram" in page
    assert "New client (kept on this enquiry)" in page                     # no such client on the desk: kept here only
    with db.Session() as s:
        e = s.query(db.Enquiry).one()
        assert e.by == "Sales One" and e.client_id is None and e.status == "new" and e.list_rev == 0
        paths = [f.path for f in e.files]
    assert all(os.path.exists(p) and "%sInputs%s" % (os.sep, os.sep) in p for p in paths)
    assert new("Second client").headers["location"].endswith("-0002")      # counted per year


def test_client_matches_desk_copy_and_fills_blanks():
    with db.Session() as s:
        s.add(db.Client(name="Kraftsmen Design & Build", contact="Uday Jain", phone="99999", email="uday@kraftsmen.in")); s.commit()
    login(ADMIN)
    loc = new("Kraftsmen Design & Build", kind="boq").headers["location"]
    with db.Session() as s:
        e = s.query(db.Enquiry).filter_by(number=loc.rsplit("/", 1)[1]).one()
        assert e.client_id is not None and e.contact == "Uday Jain" and e.phone == "99999" and e.kind == "boq"
    assert "Open client" in c.get(loc).text


def test_empty_and_wrong_values_refused():
    login(SALES)
    with db.Session() as s:
        before = s.query(db.Enquiry).count()
    r = new("   ")
    assert r.status_code == 400 and "Enter the client" in r.text
    r = new("Bad file client", files=[("tool.exe", b"MZ", "application/octet-stream")])
    assert r.status_code == 400 and "cannot be kept" in r.text
    r = new("Empty file client", files=[("empty.pdf", b"", "application/pdf")])
    assert r.status_code == 400 and "is empty" in r.text
    with db.Session() as s:
        assert s.query(db.Enquiry).count() == before                       # a bad file never leaves a half-made enquiry
    r = new("No site, no contact", kind="nonsense")                         # missing optional values are fine; unknown type -> office
    assert r.status_code == 303
    with db.Session() as s:
        e = s.query(db.Enquiry).filter_by(client_name="No site, no contact").one()
        assert e.kind == "office" and e.site == "" and e.contact == ""
    assert "—" in c.get(r.headers["location"]).text


def test_add_open_and_remove_file():
    login(SALES)
    loc = new("File client").headers["location"]
    number = loc.rsplit("/", 1)[1]
    assert "No files yet." in c.get(loc).text
    c.post(loc + "/files", files=[("files", ("site photo.jpg", b"\xff\xd8\xff jpg", "image/jpeg"))], data={"note": "From site"})
    r = c.post(loc + "/files", files=[("files", ("x.exe", b"MZ", "application/octet-stream"))], follow_redirects=False)
    assert "error=" in r.headers["location"]
    with db.Session() as s:
        f = s.query(db.EnquiryFile).join(db.Enquiry).filter(db.Enquiry.number == number).one()
        fid = f.id
    assert c.get("/enquiries/files/%d" % fid).status_code == 200
    c.post("/enquiries/files/%d/remove" % fid)
    assert "site photo.jpg" not in c.get(loc).text
    assert c.get("/enquiries/files/%d" % fid).status_code == 404
    with db.Session() as s:
        f = s.get(db.EnquiryFile, fid)
        assert f.removed_at is not None and f.removed_by == "Sales One" and os.path.exists(f.path)   # only marked, kept


def test_production_refused():
    login(PROD)
    assert c.get("/enquiries").status_code == 403
    assert c.get("/enquiries/new").status_code == 403
    assert new("Prod client").status_code == 403
    assert "enquiry-door" not in c.get("/new").text


def test_list_and_search():
    login(ADMIN)
    page = c.get("/enquiries").text
    assert "Arya Vista Energy Solutions" in page and "Kraftsmen" in page
    page = c.get("/enquiries?q=kraftsmen").text
    assert "Kraftsmen" in page and "Arya Vista" not in page
    assert "No enquiries match" in c.get("/enquiries?q=zzzz").text


def test_old_data_new_project_unchanged():
    """Projects from Odoo quotations (old data) and the New project page work as before; the enquiry door is only added."""
    login(ADMIN)
    page = c.get("/new").text
    assert "From an Odoo quotation" in page and "enquiry-door" in page and "/enquiries/new" in page
    with db.Session() as s:
        cl = db.Client(name="Old Client")
        s.add(cl); s.flush()
        s.add(db.Order(client_id=cl.id, source="sample", source_ref="Q-OLD-1")); s.commit()
        assert s.query(db.Order).count() == 1 and s.query(db.Enquiry).filter_by(client_name="Old Client").count() == 0
    assert "Old Client" not in c.get("/enquiries").text                    # orders are not enquiries


def test_next_number_ignores_other_years():
    with db.Session() as s:
        s.add(db.Enquiry(number="ENQ-2025-0042", client_name="Last year")); s.commit()
        assert enquiry.next_number(s, datetime.date(2025, 6, 1)) == "ENQ-2025-0043"
        assert enquiry.next_number(s, datetime.date(2030, 1, 1)) == "ENQ-2030-0001"
