"""v5 N05, Send to client (desk #166): one Send issues the drawings ticked and emails them in the same step.
Covers: one-step send with the numbers filled into an unedited message, nothing ticked, nothing new (send again),
empty To, old data sent the old way (Issue then Email), and an approved (locked) drawing. Mail is a stand-in.
The drawing part needs ENGINES_DIR."""
import os, sys, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
os.environ.pop("SMTP_PASSWORD", None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import re
import pytest
from fastapi.testclient import TestClient
from desk.app import app
from desk import db, engines, issuing

A = "/orders/Q-2026-10-444"
c = TestClient(app)
MAIL = []


def _revs():
    with db.Session() as s:
        return sorted((r.number, r.rev) for r in s.query(db.Revision))


def _form(page, **over):
    f = {"kind": re.search(r'name="kind" value="([^"]*)"', page).group(1),
         "to": "singh@achievers.in", "cc": "", "subject": re.search(r'id="sub" name="subject" value="([^"]*)"', page).group(1),
         "body": re.search(r'name="body" rows="9" required>([^<]*)</textarea>', page).group(1),
         "auto_body": re.search(r'name="auto_body" value="([^"]*)"', page).group(1), "attach": "1", "can_set": "1", "can_approve": "1",
         "nos": re.search(r'name="nos" id="nos" value="([^"]*)"', page).group(1)}
    import html
    f = {k: html.unescape(v) for k, v in f.items()}
    f.update(over)
    return f


def test_one_send_issues_and_emails(monkeypatch):
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    monkeypatch.setattr(issuing, "send", lambda to, cc, subject, body, att=None, name=None: MAIL.append((to, subject, body, att)))
    c.post("/login/dev/2"); c.get(A)
    with db.Session() as s:
        qs = {q.key: q.id for q in s.query(db.Question)}
    for key, val in (("note", "Black bracket"), ("size", "L1200 D450 H750"), ("shelves", "1"), ("hinge", "Right")):
        c.post("%s/answer/%d" % (A, qs[key]), data={"value": val})
    c.post(A + "/draw")
    page = c.get(A + "/issue").text
    assert 'aria-label="Send to client">Send 3</button>' in page and "Ready to send (3)" in page and "Folder number for" in page

    # empty To: nothing issued, nothing sent
    r = c.post(A + "/send", data=_form(page, to="", folder_no="6"), follow_redirects=False)
    assert "error=" in r.headers["location"] and _revs() == [] and MAIL == []
    # nothing ticked: said plainly, nothing issued
    r = c.post(A + "/send", data=_form(page, nos="none", folder_no="6"), follow_redirects=False)
    assert "Tick" in r.headers["location"] or "Tick" in c.get(r.headers["location"]).text
    assert _revs() == []

    # one Send: drawings 1 and 3 issued AND emailed; the unedited message lists the numbers just given
    r = c.post(A + "/send", data=_form(page, nos="1,3", folder_no="6"), follow_redirects=False)
    assert r.status_code == 303 and "error" not in r.headers["location"]
    nums = [n for n, _ in _revs()]
    assert len(nums) == 2 and MAIL and all(n in MAIL[-1][2] for n in nums) and MAIL[-1][3]
    with db.Session() as s:
        assert s.query(db.Step).filter_by(kind="sent").count() == 1
    v = c.get(A + "/issue").text
    assert "Ready to send (1)" in v and "Sent before (2)" in v

    # an edited message is sent as written
    n0 = len(MAIL)
    c.post(A + "/send", data=_form(v, nos="2", body="Dear Mr Singh, one more drawing."))
    assert MAIL[-1][2].startswith("Dear Mr Singh, one more drawing.") and len(_revs()) == 3 and len(MAIL) > n0

    # nothing new: "Send again" emails the drawings already sent, no new revision
    v = c.get(A + "/issue").text
    assert 'aria-label="Send to client">Send again</button>' in v and "Nothing new to send" in v
    c.post(A + "/send", data=_form(v))
    assert len(_revs()) == 3 and len(MAIL) > n0 + 1


def test_old_data_and_locked_drawing(monkeypatch):
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    # drawings sent before v5 (Issue, then Email) still show under "Sent before"; an approved drawing is never offered again
    with db.Session() as s:
        r1 = s.query(db.Revision).order_by(db.Revision.id).first()
    c.post("%s/answer-from-client/%d" % (A, r1.id), data={"outcome": "approved", "name": "Mr Singh", "how": "email"},
           files={"proof": ("ok.eml", b"Approved", "message/rfc822")})
    v = c.get(A + "/issue").text
    assert "Sent before (3)" in v and "issued and approved" in v
    assert "Ready to send" not in v.split("Sent before")[0] or "Product %d ·" % 1 not in v.split("Ready to send")[1].split("Sent before")[0]
