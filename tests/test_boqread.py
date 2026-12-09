"""v6 N3 (desk #259): the Excel / CSV BOQ reader and "Read files" on the enquiry page. Every BOQ here is made up."""
import os, sys, tempfile, io
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import openpyxl
from openpyxl.drawing.image import Image as XLImage
from PIL import Image
from fastapi.testclient import TestClient
from desk.app import app
from desk import db, boqread

c = TestClient(app)
TMP = tempfile.mkdtemp()


def png():
    b = io.BytesIO(); Image.new("RGB", (20, 20), (200, 120, 40)).save(b, "PNG"); b.seek(0)
    return b


def make_boq(path):
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "Loose Furniture"
    ws.append(["Made-up Hotel Project", None, None, None, None])
    ws.append([])
    ws.append(["S.No", "Description", "Unit", "Qty", "Image"])
    ws.append([None, "Office / Collaboration", None, None, None])                         # section -> area
    ws.append(["1.01", "Centre table Ø900, marble top, duco base", "Nos", 1, None])        # row 5
    ws.append(["1.02", "Table 3800 x 900, 25 mm prelam top, MS legs", "Nos", 1, None])     # row 6
    ws.append(["1.03", "Booth sofa 1500x650 with fabric upholstery as per approved shade", "Nos", 4, None])   # row 7
    ws.append([None, "Cafeteria", None, None, None])
    ws.append(["2.04", "Booth sofa 1500x650 with fabric upholstery as per approved shade", "Nos", 2, None])   # pasted text
    ws.append(["2.04", "Cafe table 1800 x 800, foldable MS legs", "Nos", "11 nos", None])  # repeated serial
    ws.append(["2.06", "Cafe table with wooden legs", "Nos", "as req", None])              # unreadable qty
    ws.append([None, "All fabric shall be fire retardant and the warranty shall be 5 years on chairs.", None, None, None])
    for r in (5, 6, 7, 9, 10):
        ws.add_image(XLImage(png()), "E%d" % r)
    wb.save(path)


def test_reader_rules():
    p = os.path.join(TMP, "boq.xlsx"); make_boq(p)
    lines = boqread.read(p)
    items = [l for l in lines if l["kind"] == "item"]
    terms = [l for l in lines if l["kind"] == "term"]
    assert [l["serial"] for l in items] == ["1.01", "1.02", "1.03", "2.04", "2.04", "2.06"]
    assert items[0]["area"] == "Office / Collaboration" and items[3]["area"] == "Cafeteria"
    assert items[0]["size"] == "Ø900" and items[1]["size"] == "3800 x 900" and items[2]["size"] == "1500 x 650"
    assert items[4]["qty"] == 11.0 and items[2]["qty"] == 4.0
    assert items[0]["picture_data"] is not None and items[5]["picture_data"] is None
    assert "No picture" in items[5]["flags"]
    assert any("Serial 2.04 is used 2 times" in f for f in items[3]["flags"]) and any("Serial 2.04" in f for f in items[4]["flags"])
    assert any("Same description as" in f for f in items[2]["flags"]) and any("Same description as 1.03" in f for f in items[3]["flags"])
    assert any("not a number" in f for f in items[5]["flags"])
    assert len(terms) == 1 and "warranty" in terms[0]["text"]
    assert items[0]["where"] == "Sheet Loose Furniture, row 5"


def test_csv_and_old_xls_and_no_table():
    p = os.path.join(TMP, "list.csv")
    with open(p, "w") as f:
        f.write("Sr No,Item Description,Size,Quantity\n1,Workstation linear,1200x600,24\n2,Storage,,\n")
    lines = boqread.read(p)
    assert [(l["text"], l["size"], l["qty"]) for l in lines] == [("Workstation linear", "1200x600", 24.0), ("Storage", "", None)]
    assert lines[1]["flags"] == ["No quantity"]
    try:
        boqread.read(p.replace(".csv", ".xls"), "old.xls"); assert False
    except boqread.NotReadable as x:
        assert "save it as .xlsx" in str(x)
    p2 = os.path.join(TMP, "notes.xlsx"); wb = openpyxl.Workbook(); wb.active.append(["Just a note"]); wb.save(p2)
    assert boqread.read(p2) == []


def test_read_files_on_the_enquiry_page():
    c.post("/login/dev/1")
    p = os.path.join(TMP, "boq2.xlsx"); make_boq(p)
    with open(p, "rb") as f:
        r = c.post("/enquiries/new", data=dict(client="Made-up Hotel", kind="boq"),
                   files=[("files", ("BOQ.xlsx", f.read(), "application/octet-stream")), ("files", ("plan.pdf", b"%PDF-1.4", "application/pdf"))],
                   follow_redirects=False)
    loc = r.headers["location"]
    page = c.get(loc).text
    assert "Requirement List" not in page                                    # old enquiry / not read yet: no list
    r = c.post(loc + "/read")
    assert "BOQ.xlsx: 6 items and 1 term read." in r.text and "Reading PDF pages comes in the next updates." in r.text
    assert "Centre table" in r.text and "Serial 2.04 is used 2 times" in r.text and "fire retardant" in r.text and "List read" in r.text
    with db.Session() as s:
        n = s.query(db.ReqLine).count()
        pic = s.query(db.ReqLine).filter(db.ReqLine.picture != "").first()
        assert n == 7 and {l.tag for l in s.query(db.ReqLine)} <= {"to_confirm", "bought", "scope"}
        assert s.query(db.ReqLine).filter(db.ReqLine.text.like("Booth sofa%")).first().tag == "bought"   # N5 first guess: seating is bought out
    assert c.get("/enquiries/lines/%d/picture" % pic.id).status_code == 200
    c.post(loc + "/read")                                                    # reading again replaces, never doubles
    with db.Session() as s:
        assert s.query(db.ReqLine).count() == 7


def test_empty_enquiry_read():
    c.post("/login/dev/1")
    loc = c.post("/enquiries/new", data=dict(client="Nothing yet"), follow_redirects=False).headers["location"]
    assert "Add the client" in c.post(loc + "/read").text
