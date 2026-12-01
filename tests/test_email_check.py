"""Client sign-in code not arriving (issue #128, Kushal 1-Dec-2026). Covers:
- a listed email gets its code, and the send is recorded (the code itself is never stored);
- an unlisted email gets nothing, the client's page looks the same, and the staff view says why;
- an SMTP error is recorded with its reason and shown to staff (Settings, the access list, the test button), never to the client;
- the access list shows "Can sign in" for each email, with a test button for Kushal and Sushil only;
- an archived order's access; old data without the send-record table; an AI change still waiting; an approved (locked)
  drawing; empty values; email not set up.
Mail is stopped at the SMTP step (issuing._deliver), so the desk's own recording runs. Needs no engines."""
import os, sys, tempfile, re
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
for k in ("BUCKET", "AWS_S3_BUCKET_NAME"):
    os.environ.pop(k, None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from desk.app import app
from desk import db, issuing, portal

A, B = "/orders/Q-2026-10-444", "/orders/SAMPLE-REPEAT-1"
CLIENT, OTHER, NOBODY = "singh@achievers.in", "buyer@achievers.in", "stranger@example.com"
KUSHAL, SUSHIL, ANCHAL = 1, 2, 3
SENT = []
FAIL = {"why": ""}


@pytest.fixture(autouse=True)
def smtp(monkeypatch):
    """The SMTP step only: issuing.send still checks SMTP_PASSWORD and records every result."""
    monkeypatch.setenv("SMTP_PASSWORD", "test-app-password")
    FAIL["why"] = ""

    def deliver(to, cc, subject, body, attachment=None, attachment_name=None):
        if not issuing.configured():
            raise RuntimeError("Email is not set up yet: add SMTP_PASSWORD in Railway.")
        if FAIL["why"]:
            raise RuntimeError(FAIL["why"])
        SENT.append(dict(to=to, subject=subject, body=body))
    monkeypatch.setattr(issuing, "_deliver", deliver)
    with db.Session() as s:                                    # a fresh hour for the five-codes limit in each test
        s.query(db.PortalCode).delete(); s.commit()


def staff(uid=KUSHAL):
    c = TestClient(app)
    c.post("/login/dev/%d" % uid)
    return c


def give(c, path, email):
    c.get(path)
    c.post(path + "/access", data={"email": email, "name": "", "can": "approve"})
    with db.Session() as s:
        o = s.query(db.Order).filter(db.Order.source_ref == path.split("/")[-1]).one()
        return s.query(db.PortalAccess).filter_by(order_id=o.id, email=email).one().id


def sends(to):
    with db.Session() as s:
        return s.query(db.MailSend).filter(db.MailSend.to == to).order_by(db.MailSend.id).all()


def access_block(page, email):
    """The part of the Issue tab's access list for one email."""
    i = page.index(email, page.index('id="access"'))
    return page[i:page.index("</div></div>", i)]


def test_listed_email_gets_code_and_it_is_recorded():
    c = staff()
    give(c, A, CLIENT)
    n = len(SENT)
    page = TestClient(app).post("/portal/code", data={"email": CLIENT}).text
    assert len(SENT) == n + 1 and SENT[-1]["to"] == [CLIENT]
    code = re.search(r"Your Encore code: (\d{6})", SENT[-1]["subject"]).group(1)
    assert "We sent a 6-digit code" in page and "Check spam, or ask your Encore contact to check you are on the list" in page
    last = sends(CLIENT)[-1]
    assert last.ok and last.kind == "sign-in code" and last.error == ""
    assert code not in last.subject and "••••••" in last.subject                    # the code itself is never stored
    v = c.get(A + "/issue").text
    assert "Can sign in: " in access_block(v, CLIENT) and '<span class="tag ok">yes</span>' in access_block(v, CLIENT)
    assert "Last sign-in code" in access_block(v, CLIENT) and ": sent" in access_block(v, CLIENT)
    s = c.get("/settings").text
    assert CLIENT in s and "sign-in code" in s and code not in s


def test_unlisted_email_gets_nothing_and_staff_see_why():
    n = len(SENT)
    unlisted = TestClient(app).post("/portal/code", data={"email": NOBODY}).text
    assert len(SENT) == n and sends(NOBODY) == []                                       # nothing sent, nothing recorded
    staff_c = staff()
    give(staff_c, A, CLIENT)
    listed_page = TestClient(app).post("/portal/code", data={"email": CLIENT}).text
    # the client's page is the same either way: it never says who is listed
    assert unlisted.replace(NOBODY, "X") == listed_page.replace(CLIENT, "X")
    assert "Check spam, or ask your Encore contact to check you are on the list" in unlisted
    # the staff view says why
    assert portal.signin_status(NOBODY, None) == (False, "not on the list of any active order")
    aid = give(staff_c, A, NOBODY)
    staff_c.post("%s/access/%d/remove" % (A, aid))
    r = staff_c.post("%s/access/%d/test-code" % (A, aid), follow_redirects=True).text
    assert "Test sign-in code not sent: that email is not on this order&#39;s portal access list." in r and "Only you see this" in r


def test_smtp_error_recorded_and_shown_to_staff_only():
    c = staff()
    aid = give(c, A, CLIENT)
    FAIL["why"] = "Google refused the email password. Check SMTP_PASSWORD (an app password of info@encoreprimefurniture.com) in Railway."
    page = TestClient(app).post("/portal/code", data={"email": CLIENT}).text
    assert portal.NOT_SENT in page and "Google refused" not in page                   # the client gets the plain message
    last = sends(CLIENT)[-1]
    assert not last.ok and last.error.startswith("Google refused the email password")
    assert "not sent" in c.get("/settings").text and "Google refused the email password" in c.get("/settings").text
    assert "not sent, Google refused the email password" in access_block(c.get(A + "/issue").text, CLIENT)
    r = c.post("%s/access/%d/test-code" % (A, aid), follow_redirects=True).text      # the test button shows the real reason
    assert "Test sign-in code to %s not sent: Google refused the email password" % CLIENT in r
    # Settings test email: the same real reason
    r = c.post("/settings/test-email", data={"to": "kushal@encoreprimefurniture.com"}, follow_redirects=True).text
    assert "Test email to kushal@encoreprimefurniture.com not sent: Google refused" in r
    FAIL["why"] = ""
    r = c.post("/settings/test-email", data={"to": "kushal@encoreprimefurniture.com"}, follow_redirects=True).text
    assert "Test email sent to kushal@encoreprimefurniture.com" in r and SENT[-1]["subject"] == issuing.TEST_SUBJECT
    assert sends("kushal@encoreprimefurniture.com")[-1].kind == "test"


def test_test_button_sends_a_real_code_and_too_many():
    c = staff(SUSHIL)                                                                   # Sushil may too
    aid = give(c, A, CLIENT)
    n = len(SENT)
    r = c.post("%s/access/%d/test-code" % (A, aid), follow_redirects=True).text
    assert "Test sign-in code sent to %s" % CLIENT in r and len(SENT) == n + 1 and SENT[-1]["to"] == [CLIENT]
    code = re.search(r"(\d{6})", SENT[-1]["subject"]).group(1)
    assert portal.check_code(CLIENT, "signin", code) == ""                             # it is a working code
    for _ in range(portal.CODES_PER_HOUR):
        c.post("%s/access/%d/test-code" % (A, aid))
    assert access_block(c.get(A + "/issue").text, CLIENT).count("too many codes were asked in the last hour") == 1
    r = c.post("%s/access/%d/test-code" % (A, aid), follow_redirects=True).text
    assert "not sent: 5 codes were already asked for this email in the last hour" in r
    with db.Session() as s:                                    # the test is not written in the project history (the client may see it)
        assert not s.query(db.Message).filter(db.Message.text.like("%test sign-in%")).count()


def test_only_administrators():
    c = staff(ANCHAL)
    aid = give(staff(), A, CLIENT)
    assert c.get("/settings").status_code == 403
    assert c.post("/settings/test-email", data={"to": "a@b.in"}).status_code == 403
    n = len(SENT)
    assert c.post("%s/access/%d/test-code" % (A, aid)).status_code == 403 and len(SENT) == n
    v = c.get(A + "/issue").text
    assert "Send a test sign-in code" not in v and 'href="/settings"' not in v
    assert "Can sign in: " in access_block(v, CLIENT)                                  # everyone sees the status
    for uid in (KUSHAL, SUSHIL):
        k = staff(uid)
        assert k.get("/settings").status_code == 200 and 'href="/settings"' in k.get(A + "/issue").text
        assert "Send a test sign-in code" in k.get(A + "/issue").text


def test_archived_order_access():
    c = staff()
    aid = give(c, A, OTHER)
    give(c, B, OTHER)                                          # OTHER is also on an active order
    only = give(c, A, "only@achievers.in")
    with db.Session() as s:
        o = s.query(db.Order).filter(db.Order.source_ref == A.split("/")[-1]).one()
        o.archived_at = db.now(); s.commit()
    try:
        v = c.get(A + "/issue").text
        assert "yes</span> (through another order only (this order is archived))" in access_block(v, OTHER)
        assert "no</span> (this order is archived and the email is on no other active order)" in access_block(v, "only@achievers.in")
        n = len(SENT)
        r = c.post("%s/access/%d/test-code" % (A, only), follow_redirects=True).text
        assert "not sent: not on the list of any active order (this order is archived" in r and len(SENT) == n
        assert "Test sign-in code sent to %s" % OTHER in c.post("%s/access/%d/test-code" % (A, aid), follow_redirects=True).text
        TestClient(app).post("/portal/code", data={"email": "only@achievers.in"})
        assert len(SENT) == n + 1                                                       # the client gets nothing
    finally:
        with db.Session() as s:
            o = s.query(db.Order).filter(db.Order.source_ref == A.split("/")[-1]).one()
            o.archived_at = None; s.commit()


def test_ai_change_waiting_and_approved_drawing():
    """The status and the test button work on an order with an AI change still waiting and an approved (locked) drawing,
    and change neither of them."""
    c = staff()
    aid = give(c, A, CLIENT)
    with db.Session() as s:
        o = s.query(db.Order).filter(db.Order.source_ref == A.split("/")[-1]).one()
        lines = s.query(db.OrderLine).filter_by(order_id=o.id).order_by(db.OrderLine.no).all()
        s.add(db.AiTurn(line_id=lines[1].id, typed="make it 1500 long", kind="change", said="Length 1200 -> 1500", status="trial"))
        r = db.Revision(line_id=lines[0].id, number="Encore-Dec-2026-01-01", rev="A", spec={}, files={})
        s.add(r); s.flush()
        s.add(db.Approval(order_id=o.id, revision_id=r.id, outcome="approved", name="Mr Singh", how="portal", email=CLIENT))
        s.commit()
        rid = r.id
    v = c.get(A + "/issue")
    assert v.status_code == 200 and '<span class="tag ok">yes</span>' in access_block(v.text, CLIENT)
    assert "Test sign-in code sent" in c.post("%s/access/%d/test-code" % (A, aid), follow_redirects=True).text
    with db.Session() as s:
        assert s.query(db.AiTurn).one().status == "trial"                                # still waiting for Accept / Undo
        assert s.get(db.Revision, rid).rev == "A" and s.query(db.Approval).filter_by(revision_id=rid).one().outcome == "approved"


def test_empty_values_and_email_not_set_up(monkeypatch):
    c = staff()
    give(c, A, CLIENT)
    assert "Enter your work email address." in TestClient(app).post("/portal/code", data={"email": ""}).text
    assert portal.signin_status("", None) == (False, "no email address")
    assert portal.signin_status(None, None) == (False, "no email address")
    assert portal.last_code("") is None
    r = c.post("/settings/test-email", data={"to": ""}, follow_redirects=True).text
    assert "Not sent: type one email address." in r
    r = c.post("/settings/test-email", data={"to": "not-an-email"}, follow_redirects=True).text
    assert "Not sent: not-an-email is not an email address." in r
    r = c.post("/settings/test-email", data={"to": "a@b.in, c@d.in"}, follow_redirects=True).text
    assert "Not sent: type one email address." in r
    monkeypatch.delenv("SMTP_PASSWORD")
    s = c.get("/settings").text
    assert 'id="smtp-state">not set' in s and "test-app-password" not in s
    assert "email is not set up (SMTP_PASSWORD is missing in Railway)" in access_block(c.get(A + "/issue").text, CLIENT)
    TestClient(app).post("/portal/code", data={"email": CLIENT})
    assert sends(CLIENT)[-1].error.startswith("Email is not set up yet")              # recorded with its reason
    monkeypatch.setenv("SMTP_PASSWORD", "test-app-password")
    assert 'id="smtp-state">set' in c.get("/settings").text and "test-app-password" not in c.get("/settings").text


def test_old_data_without_send_table():
    """A database made by an earlier desk version has no mail_send table: codes still go out, pages still open."""
    c = staff()
    give(c, A, CLIENT)
    with db.engine.begin() as con:
        con.execute(text("DROP TABLE mail_send"))
    try:
        n = len(SENT)
        page = TestClient(app).post("/portal/code", data={"email": CLIENT}).text
        assert len(SENT) == n + 1 and "We sent a 6-digit code" in page
        assert issuing.recent(10) == [] and portal.last_code(CLIENT) is None
        assert "No emails recorded yet." in c.get("/settings").text
        v = c.get(A + "/issue")
        assert v.status_code == 200 and "Can sign in: " in access_block(v.text, CLIENT)
    finally:
        db.init()                                              # the next start makes the table again
    TestClient(app).post("/portal/code", data={"email": CLIENT})
    assert sends(CLIENT)[-1].ok
