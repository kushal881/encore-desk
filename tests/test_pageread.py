"""v6 N4 (#260): PDF pages, photos and sketches read into Requirement List lines. Rules first (a PDF table goes through the BOQ
rules), the AI only for pages the rules cannot read and only with the key, nothing guessed (unreadable = a question on the line),
no page lost without the key, a locked PDF said plainly, reading again replaces the file's lines. Made-up files only."""
import io, os, sys, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
os.environ.pop("ANTHROPIC_API_KEY", None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from reportlab.lib.pagesizes import A4
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle
from reportlab.lib import colors
from desk.app import app
from desk import db, pageread, assistant
from desk.boqread import NotReadable

c = TestClient(app)
D = tempfile.mkdtemp()


def table_pdf(path):
    rows = [["Sr No", "Item Description", "Size", "Qty"], ["", "Ground floor", "", ""], ["1", "Workstation linear", "1200x600", "24"],
            ["2", "Manager table with side unit", "1800 x 750", "4"], ["3", "Storage", "", ""]]
    t = Table(rows); t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.black)]))
    SimpleDocTemplate(path, pagesize=A4).build([t])
    return path


def scan_pdf(path):
    import pymupdf
    im = Image.new("RGB", (800, 1000), "white"); ImageDraw.Draw(im).rectangle((100, 100, 600, 400), outline="black", width=4)
    buf = io.BytesIO(); im.save(buf, "PNG")
    doc = pymupdf.open(); page = doc.new_page(); page.insert_image(page.rect, stream=buf.getvalue()); doc.save(path)
    return path


def photo(path):
    im = Image.new("RGB", (1200, 900), "white"); ImageDraw.Draw(im).line((100, 450, 1100, 450), fill="black", width=6); im.save(path)
    return path


def test_pdf_table_by_rules():
    lines = pageread.read(table_pdf(os.path.join(D, "boq.pdf")), "boq.pdf", "pdf")
    got = [(l["area"], l["text"], l["size"], l["qty"]) for l in lines]
    assert ("Ground floor", "Workstation linear", "1200x600", 24.0) in got and ("Ground floor", "Manager table with side unit", "1800 x 750", 4.0) in got
    storage = next(l for l in lines if l["text"] == "Storage")
    assert storage["qty"] is None and "No quantity" in storage["flags"]                      # empty value: a check, never a guess
    assert all(l["picture_data"] and l["where"].startswith("boq.pdf, page 1") for l in lines)
    assert not any("AI" in " ".join(l["flags"]) for l in lines)                                 # the rules read it: no AI


def test_scan_without_key_is_never_lost():
    lines = pageread.read(scan_pdf(os.path.join(D, "scan.pdf")), "scan.pdf", "pdf")
    assert len(lines) == 1 and lines[0]["qty"] is None and lines[0]["picture_data"]
    assert "Type the items on this page by hand" in lines[0]["flags"] and "no API key" in lines[0]["flags"][0]


def test_photo_by_ai_never_guesses(monkeypatch):
    monkeypatch.setattr(assistant, "configured", lambda: True)
    monkeypatch.setattr(assistant, "page_read", lambda image, where: dict(summary="A sketch", lines=[
        dict(kind="item", area="Cabin 1", serial="", text="Manager table", size="1800 x 750", unit="Nos", qty=1.0, box=[0.1, 0.3, 0.9, 0.6], unclear=[]),
        dict(kind="item", area="Cabin 1", serial="", text="Side storage", size="", unit="", qty=None, box=None, unclear=["Is the length 900 or 1200?"]),
        dict(kind="term", area="", serial="", text="Fabric to be fire retardant", size="", unit="", qty=None, box=None, unclear=[])]))
    lines = pageread.read(photo(os.path.join(D, "sketch.jpg")), "sketch.jpg", "image")
    t = {l["text"]: l for l in lines}
    assert t["Manager table"]["qty"] == 1.0 and "Read by the AI from the picture: check it" in t["Manager table"]["flags"]
    assert t["Side storage"]["qty"] is None and "Not readable: Is the length 900 or 1200?" in t["Side storage"]["flags"]
    assert "No quantity on the page" in t["Side storage"]["flags"] and t["Fabric to be fire retardant"]["kind"] == "term"
    assert all(l["picture_data"] for l in lines)


def test_ai_failure_keeps_the_page(monkeypatch):
    monkeypatch.setattr(assistant, "configured", lambda: True)
    def boom(image, where):
        raise RuntimeError("The assistant is busy")
    monkeypatch.setattr(assistant, "page_read", boom)
    lines = pageread.read(photo(os.path.join(D, "p2.png")), "p2.png", "image")
    assert len(lines) == 1 and "The assistant is busy" in lines[0]["flags"][0]


def test_locked_and_broken_files():
    import pymupdf
    p = scan_pdf(os.path.join(D, "open.pdf")); doc = pymupdf.open(p)
    lp = os.path.join(D, "locked.pdf"); doc.save(lp, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="x", owner_pw="y")
    for path, name, kind, says in ((lp, "locked.pdf", "pdf", "locked with a password"), (os.path.join(D, "x.heic"), "x.heic", "photo", "Save it as JPG")):
        if not os.path.exists(path):
            open(path, "wb").write(b"not a picture")
        try:
            pageread.read(path, name, kind); assert False
        except NotReadable as x:
            assert says in str(x)


def test_enquiry_reads_pdf_and_photo_once(monkeypatch):
    c.post("/login/dev/1")
    with open(table_pdf(os.path.join(D, "b2.pdf")), "rb") as a, open(photo(os.path.join(D, "s2.jpg")), "rb") as b:
        r = c.post("/enquiries/new", data=dict(client="Made-up Office", kind="office"),
                   files=[("files", ("BOQ scan.pdf", a.read(), "application/pdf")), ("files", ("site sketch.jpg", b.read(), "image/jpeg"))],
                   follow_redirects=False)
    loc = r.headers["location"]
    r = c.post(loc + "/read")
    assert "BOQ scan.pdf: 3 items read." in r.text and "site sketch.jpg: 1 item read." in r.text and "comes in the next updates" not in r.text
    with db.Session() as s:
        n = s.query(db.ReqLine).count()
        hand = s.query(db.ReqLine).filter(db.ReqLine.text.like("site sketch.jpg%")).one()
        assert n == 4 and "Type the items on this page by hand" in hand.flags and hand.picture and hand.tag == "to_confirm"
    assert c.get("/enquiries/lines/%d/picture" % hand.id).status_code == 200
    c.post(loc + "/read")                                                                       # again: replaced, never doubled
    with db.Session() as s:
        assert s.query(db.ReqLine).count() == 4
