"""v6 N10 (#266): the quotation from the approved costing: locked before, PDF in Encore's format, Ref 1 / 2, number kept,
exclusions and term exceptions, GST by state, send only with an email, the client's answer."""
import os, sys, tempfile, io
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
os.environ.pop("SMTP_PASSWORD", None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import openpyxl, fitz
from fastapi.testclient import TestClient
from desk.app import app
from desk import db, enqquote, issuing

c = TestClient(app)


def costed():
    c.post("/login/dev/1")
    wb = openpyxl.Workbook(); ws = wb.active
    ws.append(["S.No", "Description", "Unit", "Qty"]); ws.append(["1", "Cable tray 200 mm", "m", 10]); ws.append(["2", "Wall panelling", "sqft", 10])
    ws.append([None, "Warranty shall be 5 years on all items.", None, None])
    b = io.BytesIO(); wb.save(b)
    loc = c.post("/enquiries/new", data=dict(client="Quote Client", kind="trading", site="Sector 29, Gurugram"),
                 files=[("files", ("BOQ.xlsx", b.getvalue(), "application/octet-stream"))], follow_redirects=False).headers["location"]
    c.post(loc + "/read")
    n = loc.rsplit("/", 1)[1]
    with db.Session() as s:
        e = s.query(db.Enquiry).filter_by(number=n).one()
        L = {l.serial or "term": l.id for l in s.query(db.ReqLine).filter_by(enquiry_id=e.id)}
    c.post("/enquiries/lines/%d/save" % L["1"], data=dict(tag="trading", qty="10"))
    c.post("/enquiries/lines/%d/save" % L["term"], data=dict(tag="except", note="As per Encore warranty, 1 year"))
    return n, L


def test_locked_until_costing_approved():
    n, L = costed()
    assert "Approve the costing" in c.get("/enquiries/%s/quotation" % n).text
    c.post("/enquiries/%s/confirm" % n)
    c.post("/enquiries/lines/%d/cost" % L["1"], data=dict(cost="1000"))
    r = c.post("/enquiries/%s/quotation/make" % n, data=dict(qnumber="Q-2026-12-600"), follow_redirects=False)
    assert "Approve%20the%20costing" in r.headers["location"]


def test_make_revise_send_answer():
    n, L = costed()
    c.post("/enquiries/%s/confirm" % n)
    c.post("/enquiries/lines/%d/cost" % L["1"], data=dict(cost="1000"))
    c.post("/enquiries/%s/costing/approve" % n)
    r = c.post("/enquiries/%s/quotation/make" % n, data=dict(qnumber=""), follow_redirects=False)
    assert "quotation%20number" in r.headers["location"]
    c.post("/enquiries/%s/quotation/make" % n, data=dict(qnumber="Q-2026-12-601", address="Sector 29\nGurugram", email="buyer@client.in"))
    with db.Session() as s:
        q = s.query(db.EnqQuote).one()
        assert q.ref == 1 and q.status == "draft" and os.path.exists(q.pdf)
        d = q.data
    assert d["intra_state"] and d["items"][0]["rate"] == 1500 and d["exclusions"] == ["Wall panelling"]
    assert d["term_exceptions"][0][1] == "As per Encore warranty, 1 year"
    text = fitz.open(q.pdf)[0].get_text() + "".join(p.get_text() for p in fitz.open(q.pdf))
    for w in ("QUOTATION", "Q-2026-12-601", "Reference No. - 1", "CGST", "Cable tray 200 mm", "Not in our scope", "Wall panelling", "Bank Details"):
        assert w in text, w
    # remaking the unsent draft keeps Ref 1
    c.post("/enquiries/%s/quotation/make" % n, data=dict(qnumber="Q-2026-12-601", address="Sector 29\nGurugram"))
    with db.Session() as s:
        assert s.query(db.EnqQuote).count() == 1
    page = c.get("/enquiries/%s/quotation" % n).text
    assert "Send to client" in page and "Not sent" in page
    # sending needs email set up: a plain reason, nothing marked sent
    r = c.post("/enquiries/%s/quotation/%d/send" % (n, q.id), data=dict(to="buyer@client.in"), follow_redirects=False)
    assert "SMTP_PASSWORD" in r.headers["location"] or "Email" in r.headers["location"]
    r = c.post("/enquiries/%s/quotation/%d/send" % (n, q.id), data=dict(to="not-an-email"), follow_redirects=False)
    assert "email%20address" in r.headers["location"]
    sent = []
    issuing.send, orig = (lambda to, cc, sub, body, att=None, name=None: sent.append((to, sub, att))), issuing.send
    try:
        c.post("/enquiries/%s/quotation/%d/send" % (n, q.id), data=dict(to="buyer@client.in"))
    finally:
        issuing.send = orig
    assert sent and sent[0][0] == ["buyer@client.in"] and "Ref 1" in sent[0][1]
    with db.Session() as s:
        assert s.get(db.EnqQuote, q.id).status == "sent" and s.query(db.Enquiry).filter_by(number=n).one().status == "quoted"
    r = c.post("/enquiries/%s/quotation/%d/answer" % (n, q.id), data=dict(what="changes", note=""), follow_redirects=False)
    assert "Write%20what" in r.headers["location"]
    c.post("/enquiries/%s/quotation/%d/answer" % (n, q.id), data=dict(what="changes", note="Make it 12 m"))
    # Ref 2: same number, a different number is refused
    r = c.post("/enquiries/%s/quotation/make" % n, data=dict(qnumber="Q-2026-12-999"), follow_redirects=False)
    assert "stays%20the%20same" in r.headers["location"]
    c.post("/enquiries/%s/quotation/make" % n, data=dict(qnumber="Q-2026-12-601"))
    with db.Session() as s:
        refs = [(x.ref, x.status) for x in s.query(db.EnqQuote).order_by(db.EnqQuote.id)]
    assert refs == [(1, "changes"), (2, "draft")]


def test_gst_by_state():
    assert enqquote.intra_state("06AAACE7450M1ZH", "") and not enqquote.intra_state("07ABC", "Gurugram")
    assert enqquote.intra_state("", "Plot 5, IMT Manesar") and not enqquote.intra_state("", "Okhla, New Delhi")


def test_production_refused():
    n, L = costed()
    os.environ["DESK_USERS"] = os.environ.get("DESK_USERS", "")
    with db.Session() as s:
        u = s.query(db.User).first(); role = u.role; u.role = "production"; s.commit()
    try:
        assert c.get("/enquiries/%s/quotation" % n).status_code == 403
    finally:
        with db.Session() as s:
            s.query(db.User).first().role = role; s.commit()
