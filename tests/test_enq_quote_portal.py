"""v6 N10 part 2 (#266): the client answers the quotation online from the link in the email. No sign-in needed; the link
is for one Ref only; accept needs a name and the tick, changes need the text; answered once; an older Ref is read-only and
says which Ref replaced it; a bad or expired link is refused plainly; staff see the online answer and the bell clears when
they open it; quotations answered before this part (old data) still show. Made-up client only."""
import os, re, sys, tempfile, io
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
os.environ["DESK_URL"] = "https://desk.example"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import openpyxl
from fastapi.testclient import TestClient
from desk.app import app
from desk import db, enqquote, issuing, notify

c = TestClient(app)
SENT = []


def sent_quote():
    c.post("/login/dev/1")
    wb = openpyxl.Workbook(); ws = wb.active
    ws.append(["S.No", "Description", "Unit", "Qty"]); ws.append(["1", "Cable tray 200 mm", "m", 10])
    b = io.BytesIO(); wb.save(b)
    loc = c.post("/enquiries/new", data=dict(client="Portal Client", kind="trading", site="Sector 29, Gurugram"),
                 files=[("files", ("BOQ.xlsx", b.getvalue(), "application/octet-stream"))], follow_redirects=False).headers["location"]
    c.post(loc + "/read")
    n = loc.rsplit("/", 1)[1]
    with db.Session() as s:
        e = s.query(db.Enquiry).filter_by(number=n).one()
        lid = s.query(db.ReqLine).filter_by(enquiry_id=e.id).first().id
    c.post("/enquiries/lines/%d/save" % lid, data=dict(tag="trading", qty="10"))
    c.post("/enquiries/%s/confirm" % n)
    c.post("/enquiries/lines/%d/cost" % lid, data=dict(cost="1000"))
    c.post("/enquiries/%s/costing/approve" % n)
    c.post("/enquiries/%s/quotation/make" % n, data=dict(qnumber="Q-2026-12-700", address="Sector 29\nGurugram"))
    return n


def send(n):
    with db.Session() as s:
        q = s.query(db.EnqQuote).filter_by(status="draft").order_by(db.EnqQuote.id.desc()).first()
    issuing.send, orig = (lambda to, cc, sub, body, att=None, name=None: SENT.append(body)), issuing.send
    try:
        c.post("/enquiries/%s/quotation/%d/send" % (n, q.id), data=dict(to="Buyer@Client.in"))
    finally:
        issuing.send = orig
    return q.id, re.search(r"https://desk\.example(/portal/quotation/\S+)", SENT[-1]).group(1)


def test_accept_online_once_and_staff_see_it():
    n = sent_quote()
    qid, link = send(n)
    anon = TestClient(app)                                               # the client: not signed in to the desk
    page = anon.get(link).text
    assert "Quotation Q-2026-12-700 · Ref 1" in page and "Cable tray 200 mm" in page and "Waiting for your answer" in page
    assert anon.get(link + "/pdf").status_code == 200
    r = anon.post(link + "/answer", data=dict(what="accepted", name="", agree="1"), follow_redirects=False)
    assert "write%20your%20name" in r.headers["location"]
    r = anon.post(link + "/answer", data=dict(what="accepted", name="Ritika Arora", agree=""), follow_redirects=False)
    assert "tick%20the%20box" in r.headers["location"]
    page = anon.post(link + "/answer", data=dict(what="accepted", name="Ritika Arora", agree="1", note="PO 4471")).text
    assert "Your acceptance has been sent" in page and "Accepted online (PO 4471)" in page
    with db.Session() as s:
        q = s.get(db.EnqQuote, qid)
        assert q.status == "accepted" and q.answer_by == "client: Ritika Arora <buyer@client.in>" and q.seen_at is None
        assert any(k == "enqquote:%d" % qid for k in notify._open_items(s))                      # on the staff bell
    r = anon.post(link + "/answer", data=dict(what="changes", name="X", note="more"), follow_redirects=False)
    assert "no%20longer%20be%20answered" in r.headers["location"]                                 # answered once
    assert "online by Ritika Arora" in c.get("/enquiries/%s/quotation" % n).text
    with db.Session() as s:
        assert s.get(db.EnqQuote, qid).seen_at is not None and "enqquote:%d" % qid not in notify._open_items(s)


def test_changes_then_new_ref_replaces_old_link():
    n = sent_quote()
    qid, link = send(n)
    anon = TestClient(app)
    r = anon.post(link + "/answer", data=dict(what="changes", name="Ritika", note=""), follow_redirects=False)
    assert "what%20you%20would%20like%20changed" in r.headers["location"]
    anon.post(link + "/answer", data=dict(what="changes", name="Ritika", note="Make it 12 m"))
    c.post("/enquiries/%s/quotation/make" % n, data=dict(qnumber="Q-2026-12-700"))
    qid2, link2 = send(n)
    old = anon.get(link).text
    assert "Replaced by Ref 2" in old and "Make it 12 m" in old and 'name="what"' not in old
    assert "Ref 2" in anon.get(link2).text and 'value="accepted"' in anon.get(link2).text


def test_bad_and_expired_links():
    anon = TestClient(app)
    assert anon.get("/portal/quotation/not-a-token").status_code == 404
    tok = enqquote.token(999999, "a@b.in")
    assert anon.get("/portal/quotation/" + tok).status_code == 404                               # no such quotation
    n = sent_quote(); qid, link = send(n)
    old, enqquote.LINK_DAYS = enqquote.LINK_DAYS, -1
    try:
        assert "expired" in anon.get(link).text
    finally:
        enqquote.LINK_DAYS = old


def test_old_answer_recorded_by_staff_still_shows():
    n = sent_quote(); qid, link = send(n)
    c.post("/enquiries/%s/quotation/%d/answer" % (n, qid), data=dict(what="accepted", note=""))
    with db.Session() as s:
        q = s.get(db.EnqQuote, qid)
        assert q.status == "accepted" and not q.answer_by.startswith("client:") and q.seen_at is not None
    assert "Recorded by Encore" in TestClient(app).get(link).text
