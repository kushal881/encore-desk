"""v6 (Kushal 11-Dec-2026): quick edits on the quotation draft and the chatter: staff change quantity, description and
picture (logged, undo); a rate below list, every discount and a list price change wait for Kushal or Sushil; sending is
held while anything waits; a new Ref keeps the edits; old drafts without the edit fields still work."""
import os, sys, tempfile, io, copy
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
os.environ["DESK_USERS"] = ("kushal@encoreprimefurniture.com|Kushal Singhal|admin;sushil@encoreprimefurniture.com|Sushil Singhal|admin2;"
                            "sales@encoreprimefurniture.com|Sales One|sales;production@encoreprimefurniture.com|Prod One|production")
os.environ.pop("SMTP_PASSWORD", None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import openpyxl, fitz
from fastapi.testclient import TestClient
from desk.app import app
from desk import db, issuing, quoteedit, notify

c = TestClient(app)
KUSHAL, SUSHIL, SALES, PROD = 1, 2, 3, 4
PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf"
       b"\xc0\x00\x00\x03\x01\x01\x00\xc9\xfe\x92\xef\x00\x00\x00\x00IEND\xaeB`\x82")


def login(u):
    c.post("/logout"); c.post("/login/dev/%d" % u)


def draft():
    login(KUSHAL)
    wb = openpyxl.Workbook(); ws = wb.active
    ws.append(["S.No", "Description", "Unit", "Qty"]); ws.append(["1", "Cable tray 200 mm", "m", 10]); ws.append(["2", "Cable tray 100 mm", "m", 5])
    b = io.BytesIO(); wb.save(b)
    loc = c.post("/enquiries/new", data=dict(client="Edit Client", kind="trading", site="Sector 29, Gurugram"),
                 files=[("files", ("BOQ.xlsx", b.getvalue(), "application/octet-stream"))], follow_redirects=False).headers["location"]
    c.post(loc + "/read")
    n = loc.rsplit("/", 1)[1]
    with db.Session() as s:
        e = s.query(db.Enquiry).filter_by(number=n).one()
        L = {l.serial: l.id for l in s.query(db.ReqLine).filter_by(enquiry_id=e.id)}
    for k, q in (("1", "10"), ("2", "5")):
        c.post("/enquiries/lines/%d/save" % L[k], data=dict(tag="trading", qty=q))
    c.post("/enquiries/%s/confirm" % n)
    c.post("/enquiries/lines/%d/cost" % L["1"], data=dict(cost="1000"))
    c.post("/enquiries/lines/%d/cost" % L["2"], data=dict(cost="500"))
    c.post("/enquiries/%s/costing/approve" % n)
    c.post("/enquiries/%s/quotation/make" % n, data=dict(qnumber="Q-2026-12-700", email="buyer@client.in"))
    with db.Session() as s:
        q = s.query(db.EnqQuote).filter_by(enquiry_id=e.id).one()
    return n, q.id


def item(qid, i=0):
    with db.Session() as s:
        return quoteedit.norm(dict(s.get(db.EnqQuote, qid).data["items"][i]))


def line(n, qid, i, **k):
    files = {"picture": k.pop("picture")} if "picture" in k else None
    return c.post("/enquiries/%s/quotation/%d/line/%d" % (n, qid, i), data=k, files=files, follow_redirects=False)


def test_staff_quick_edits_logged_with_undo():
    n, qid = draft()
    assert item(qid)["list_rate"] == 1560 and item(qid)["rate"] == 1560
    login(SALES)
    r = line(n, qid, 0, qty="12", text="Cable tray 200 mm, perforated\nGI, 1.2 mm", picture=("tray.png", PNG, "image/png"))
    assert "quantity, description, picture changed" in r.headers["location"].replace("%2C", ",").replace("%20", " ")
    it = item(qid)
    assert it["qty"] == 12 and it["name"] == "Cable tray 200 mm, perforated" and it["details"] == ["GI, 1.2 mm"] and os.path.exists(it["image"])
    with db.Session() as s:
        q = s.get(db.EnqQuote, qid)
        text = "".join(p.get_text() for p in fitz.open(q.pdf))
        edits = s.query(db.QuoteEdit).filter_by(quote_id=qid).order_by(db.QuoteEdit.id).all()
    assert "perforated" in text and [e.kind for e in edits] == ["qty", "text", "picture"] and all(e.status == "done" for e in edits)
    page = c.get("/enquiries/%s/quotation" % n).text
    assert "Product 1 quantity 10 → 12" in page and "Undo" in page and "Chatter" in page
    # undo the quantity
    c.post("/enquiries/%s/quotation/edits/%d/undo" % (n, edits[0].id))
    assert item(qid)["qty"] == 10
    assert "Undid: Product 1 quantity 10 → 12" in c.get("/enquiries/%s/quotation" % n).text
    # undo only while the draft still shows that change
    line(n, qid, 0, text="Tray two")
    r = c.post("/enquiries/%s/quotation/edits/%d/undo" % (n, edits[1].id), follow_redirects=False)
    assert "changed%20again" in r.headers["location"]
    c.post("/enquiries/%s/quotation/%d/note" % (n, qid), data=dict(text="Client wants delivery by 20th"))
    assert "Client wants delivery by 20th" in c.get("/enquiries/%s/quotation" % n).text
    login(PROD)
    assert line(n, qid, 0, qty="3").status_code == 403


def test_rate_discount_price_need_approval_and_hold_sending():
    n, qid = draft()
    login(SALES)
    line(n, qid, 0, rate="1700")                                                   # above the list price: no approval
    assert item(qid)["rate"] == 1700
    line(n, qid, 0, rate="1400", note="Client's budget")                           # below the list price: waits
    assert item(qid)["rate"] == 1700
    line(n, qid, 1, disc="5")                                                      # every discount waits
    line(n, qid, 1, price="900")                                                   # list price: only a proposal
    with db.Session() as s:
        w = s.query(db.QuoteEdit).filter_by(quote_id=qid, status="waiting").order_by(db.QuoteEdit.id).all()
    assert [e.kind for e in w] == ["rate", "discount", "price"]
    with db.Session() as s:
        bell = notify._open_items(s) if hasattr(notify, "_open_items") else {}
    assert any(k.startswith("quoteedit:") for k in bell)
    r = c.post("/enquiries/%s/quotation/%d/send" % (n, qid), data=dict(to="buyer@client.in"), follow_redirects=False)
    assert "waiting%20for%20Kushal" in r.headers["location"]
    assert c.post("/enquiries/%s/quotation/edits/%d/approve" % (n, w[0].id), follow_redirects=False).headers["location"].find("Kushal%20or%20Sushil") > 0
    c.post("/enquiries/%s/quotation/edits/%d/withdraw" % (n, w[2].id))           # the asker withdraws the price proposal
    login(SUSHIL)
    c.post("/enquiries/%s/quotation/edits/%d/approve" % (n, w[0].id))
    c.post("/enquiries/%s/quotation/edits/%d/reject" % (n, w[1].id))
    assert item(qid)["rate"] == 1400 and item(qid, 1)["disc"] == 0
    # Kushal / Sushil change directly
    line(n, qid, 1, disc="10")
    assert item(qid, 1)["disc"] == 10 and item(qid, 1)["rate"] == round(780 * 0.9, 2)
    with db.Session() as s:
        text = "".join(p.get_text() for p in fitz.open(s.get(db.EnqQuote, qid).pdf))
    assert "Discount 10% on Rs 780.00" in text
    login(SALES)
    with db.Session() as s:
        d = s.query(db.QuoteEdit).filter_by(quote_id=qid, kind="discount", status="done").one()
    r = c.post("/enquiries/%s/quotation/edits/%d/undo" % (n, d.id), follow_redirects=False)   # back to no discount: anyone
    assert "Undone" in r.headers["location"] and item(qid, 1)["disc"] == 0
    issuing.send = lambda *a, **k: None
    r = c.post("/enquiries/%s/quotation/%d/send" % (n, qid), data=dict(to="buyer@client.in"), follow_redirects=False)
    assert "sent%20to" in r.headers["location"]
    # a sent quotation cannot be changed; the next Ref keeps the edits (rate 1400 approved, description)
    assert "Only%20a%20draft" in line(n, qid, 0, qty="2").headers["location"]
    login(KUSHAL)
    c.post("/enquiries/%s/quotation/%d/answer" % (n, qid), data=dict(what="changes", note="Less quantity"))
    c.post("/enquiries/%s/quotation/make" % n, data=dict(qnumber="Q-2026-12-700"))
    with db.Session() as s:
        q2 = s.query(db.EnqQuote).filter_by(ref=2).filter(db.EnqQuote.number == "Q-2026-12-700").one()
        it = quoteedit.norm(dict(q2.data["items"][0]))
    assert it["rate"] == 1400 and it["list_rate"] == 1560


def test_old_draft_without_edit_fields():
    n, qid = draft()
    with db.Session() as s:
        q = s.get(db.EnqQuote, qid)
        d = copy.deepcopy(q.data)
        for it in d["items"]:
            for k in ("list_rate", "line_id"):
                it.pop(k, None)
        q.data = d; s.commit()
    login(SALES)
    assert "Product 1" in c.get("/enquiries/%s/quotation" % n).text
    line(n, qid, 0, qty="3")
    assert item(qid)["qty"] == 3 and item(qid)["list_rate"] == 1560
    r = line(n, qid, 0, qty="")                                                     # empty values: nothing changed
    assert "Nothing%20changed" in r.headers["location"]
    r = line(n, qid, 0, qty="abc")
    assert "number" in r.headers["location"]
    r = line(n, qid, 5, qty="2")
    assert "not%20on%20the%20quotation" in r.headers["location"]
