"""v5 N07, Files tab (desk #168): the client's files for a quotation in one table: upload, list, open.
Covers: an empty list; upload (photo, PDF, DWG, Excel) and a wrong type refused; newest first, 10 a page, search;
open through the desk; production sees only files for production; old data (a file kept by an earlier desk version, with
no note and no uploader name, a portal attachment); a quotation with an AI change waiting and with an approved (locked)
drawing still lists files and takes new ones. Needs no engines."""
import os, sys, tempfile, io
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
for k in ("BUCKET", "AWS_S3_BUCKET_NAME", "SMTP_PASSWORD"):
    os.environ.pop(k, None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from PIL import Image
from fastapi.testclient import TestClient
from desk.app import app
from desk import db, references

REF = "Q-2026-10-444"
A = "/orders/" + REF
c = TestClient(app)


def jpg():
    b = io.BytesIO(); Image.new("RGB", (400, 300), (200, 180, 160)).save(b, "JPEG"); return b.getvalue()


def as_(uid):
    c.post("/logout"); c.post("/login/dev/%d" % uid)


def up(name, data, **form):
    form.setdefault("back", A + "/files")
    return c.post(A + "/references", data=form, files={"file": (name, data, "application/octet-stream")}, follow_redirects=False)


def oid():
    with db.Session() as s:
        return s.query(db.Order).filter_by(source_ref=REF).one().id


def test_files_tab():
    as_(1); c.get(A)
    # empty: the tab is in the order's bar and says so plainly
    page = c.get(A + "/files")
    assert page.status_code == 200
    assert 'href="%s/files"' % A in c.get(A).text and "No files from the client yet." in page.text and "Upload" in page.text

    # old data: a file kept by an earlier desk version (no note, no date) and a client's portal attachment
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref=REF).one()
        p = os.path.join(os.environ["FILES_DIR"], "old-site.pdf"); open(p, "wb").write(b"%PDF-1.4 old")
        old = db.Reference(order_id=o.id, line_no=0, name="old-site.pdf", kind="pdf", path=p, note="", by="", source="desk")
        s.add(old)
        s.add(db.Reference(order_id=o.id, line_no=2, name="client-markup.jpg", kind="image", path=p, by="Mr Singh", source="portal", show_client=True))
        s.commit()
    v = c.get(A + "/files").text
    assert "old-site.pdf" in v and "Whole quotation" in v and "client-markup.jpg" in v and ">client</span>" in v and "—" in v

    # upload: wrong type refused; photo, PDF, DWG and the client's Excel BOQ kept; back on the Files tab
    assert up("notes.docx", b"PK..").status_code == 400
    assert up("empty.xlsx", b"").status_code == 400
    r = up("floor-plan.dwg", b"AC1027 dwg", note="ground floor", for_production="1")
    assert r.status_code == 303 and r.headers["location"] == A + "/files"
    assert up("boq.xlsx", b"PK\x03\x04 sheet", line_no="1").status_code == 303
    assert up("site.jpg", jpg(), line_no="2").status_code == 303
    rows, found, _, _ = references.files_rows(oid(), "Administrator")
    assert found == 5 and [r.name for r in rows[:3]] == ["site.jpg", "boq.xlsx", "floor-plan.dwg"]      # newest first
    assert [references.type_of(r) for r in rows[:3]] == ["JPG", "XLSX", "DWG"]
    v = c.get(A + "/files").text
    assert "Product 1" in v and "ground floor" in v and ">XLSX<" in v
    # open through the desk; an Excel file downloads
    boq = rows[1]
    r = c.get("/references/%d" % boq.id)
    assert r.status_code == 200 and r.content.startswith(b"PK") and "attachment" in r.headers.get("content-disposition", "")

    # search
    assert "boq.xlsx" in c.get(A + "/files?q=xlsx").text and "site.jpg" not in c.get(A + "/files?q=xlsx").text
    assert 'No files match "zzz".' in c.get(A + "/files?q=zzz").text

    # 10 a page, newest first; a page number out of range shows the last page
    for i in range(8):
        up("photo-%02d.jpg" % i, jpg())
    p0, p1 = c.get(A + "/files").text, c.get(A + "/files?page=1").text
    assert "1–10 of 13" in p0 and "Page 1 of 2" in p0 and "photo-07.jpg" in p0 and "old-site.pdf" not in p0
    assert "11–13 of 13" in p1 and "old-site.pdf" in p1
    assert "11–13 of 13" in c.get(A + "/files?page=9").text and c.get(A + "/files?page=-3").status_code == 200


def test_production_sees_only_files_for_production():
    """Production is kept off quotation pages; anything that lists files for production shows only those ticked."""
    with db.Session() as s:
        if not s.query(db.User).filter_by(name="Prod").count():
            s.add(db.User(email="prod.files@encoreprimefurniture.com", name="Prod", role="production")); s.commit()
        pid = s.query(db.User).filter_by(name="Prod").one().id
    as_(pid)
    r = c.get(A + "/files")                                         # production keeps off quotation pages (as today) ...
    assert "floor-plan.dwg" not in r.text and "boq.xlsx" not in r.text and 'id="fupform"' not in r.text
    rows, _, _, _ = references.files_rows(oid(), "Production")      # ... and its own list holds only files for production
    assert [x.name for x in rows] == ["floor-plan.dwg"]
    assert c.post(A + "/references", data={}, files={"file": ("x.pdf", b"%PDF", "application/pdf")}).status_code == 403
    as_(1)


def test_ai_change_waiting_and_approved_drawing_keep_files():
    """An AI change still waiting (Accept / Undo not pressed) and an approved, locked drawing change nothing here."""
    as_(1)
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref=REF).one()
        ls = {l.no: l for l in s.query(db.OrderLine).filter_by(order_id=o.id)}
        s.add(db.AiTurn(line_id=ls[2].id, shown="", typed="2 shelves", kind="change", said="Shelves 2", status="trial",
                        values={"model.shelves": 2}, by="Anchal"))
        r = db.Revision(line_id=ls[1].id, number="Encore-Dec-2026-99-01", rev="A", engine_version="v64", spec={}, files={}, issued_by="Kushal")
        s.add(r); s.flush()
        s.add(db.Approval(order_id=o.id, revision_id=r.id, outcome="approved", name="Mr Singh", how="email", by="Kushal"))
        s.commit()
    assert c.get(A + "/files").status_code == 200
    assert up("approved-site-photo.jpg", jpg(), line_no="1").status_code == 303
    v = c.get(A + "/files").text
    assert "approved-site-photo.jpg" in v
    with db.Session() as s:                                         # the approved revision is untouched
        assert s.query(db.Revision).filter_by(number="Encore-Dec-2026-99-01").one().spec == {}
