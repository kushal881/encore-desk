"""Fewer steps, client side (Kushal 8-Dec-2026): an old sign-in link opens the sign-in with the email filled in (or goes straight
in when this device is kept signed in); Approve remembers the name and designation and emails the code when opened. Covers old
data (no earlier approval: empty), an empty or broken link. Needs ENGINES_DIR."""
import os, sys, re, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from urllib.parse import unquote
from fastapi.testclient import TestClient
from desk.app import app
from desk import db, engines, issuing, portal

REF = "Q-2026-10-444"
A, P = "/orders/" + REF, "/portal/orders/" + REF
SINGH = "singh@achievers.in"
MAIL = []
staff, cl = TestClient(app), TestClient(app)


def test_links_and_approve(monkeypatch):
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    monkeypatch.setenv("SMTP_PASSWORD", "x")
    monkeypatch.setattr(issuing, "send", lambda to, cc, subject, body, att=None, name=None: MAIL.append(dict(to=to, subject=subject)))
    staff.post("/login/dev/1"); staff.get(A)
    with db.Session() as s:
        qs = {q.key: q.id for q in s.query(db.Question)}
    for key, val in (("note", "Black bracket"), ("size", "L1200 D450 H750"), ("shelves", "1"), ("hinge", "Right")):
        staff.post("%s/answer/%d" % (A, qs[key]), data={"value": val})
    staff.post(A + "/draw")
    staff.post(A + "/issue", data={"folder_no": "5", "back": "issue"})
    staff.post(A + "/access", data={"email": SINGH, "name": "", "can": "approve"})
    with db.Session() as s:
        oid = s.query(db.Order).filter_by(source_ref=REF).one().id
        r1 = s.query(db.Revision).join(db.OrderLine).filter(db.OrderLine.no == 1).one().id
    tok = portal.link_for(SINGH, oid, "http://x").rsplit("/", 1)[1]
    # a fresh link signs in (no code)
    r = cl.get("/portal/link/" + tok, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == P
    # old link: signed in on this device -> straight in; signed out -> sign-in with the email filled in, one press for the code
    monkeypatch.setattr(portal, "LINK_DAYS", -1)
    assert cl.get("/portal/link/" + tok, follow_redirects=False).headers["location"] == "/portal/orders"
    other = TestClient(app)
    loc = other.get("/portal/link/" + tok, follow_redirects=False).headers["location"]
    assert "error=old" in loc and SINGH in unquote(loc)
    h = other.get(loc).text
    assert 'value="%s"' % SINGH in h and "older than" in h
    assert "error=link" in other.get("/portal/link/broken", follow_redirects=False).headers["location"]   # broken: plain sign-in
    monkeypatch.setattr(portal, "LINK_DAYS", 14)
    # Approve: no earlier approval -> empty name; the code is emailed when Approve is opened
    v = cl.get("%s/d/%d" % (P, r1)).text
    assert 'name="designation" value=""' in v and "approve-code" in v
    n0 = len(MAIL)
    j = cl.post(P + "/approve-code").json()
    assert j["ok"] and SINGH in j["msg"] and len(MAIL) == n0 + 1 and MAIL[-1]["subject"].startswith("Your Encore code")
    code = re.search(r"(\d{6})", MAIL[-1]["subject"]).group(1)
    r = cl.post(P + "/approve", data={"rid": str(r1), "name": "Mr Singh", "designation": "Director", "code": code, "agree": "1", "do": "approve"}, follow_redirects=False)
    assert r.status_code == 303
    # the next drawing: name and designation remembered
    with db.Session() as s:
        r2 = s.query(db.Revision).join(db.OrderLine).filter(db.OrderLine.no == 2).one().id
    v = cl.get("%s/d/%d" % (P, r2)).text
    assert 'value="Mr Singh"' in v and 'value="Director"' in v
    # Summary: one press to the full set, a message, add or remove a product
    h = cl.get("/portal").text
    assert "/set.pdf" in h and "messages#general" in h and "#requests" in h
    # the last approval leads straight to confirming the order
    j = cl.post(P + "/approve-code").json()
    code = re.search(r"(\d{6})", MAIL[-1]["subject"]).group(1)
    r = cl.post(P + "/approve", data={"name": "Mr Singh", "designation": "Director", "code": code, "agree": "1", "do": "approve"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith(P + "/order?msg="), r.headers["location"]
    assert "You can confirm the order now" in cl.get(r.headers["location"]).text
    # the client confirms: the desk bell says so and opens the page with Accept
    cl.post(P + "/order", data={"how": "accept", "agree": "1"})
    staff.get("/")
    with db.Session() as s:
        n = s.query(db.Notification).filter(db.Notification.source.like("orderconfirm:%")).first()
    assert n is not None and n.url == A + "/payments" and "accept it" in n.title


def test_top_bar_search():
    """Desk: the search in the top bar opens a single match; several or none: the list."""
    staff.post("/login/dev/1")
    h = staff.get("/").text
    assert 'aria-label="Find a quotation or client"' in h
    r = staff.get("/projects?go=1&show=All&q=Q-2026-10-444", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == A
    assert staff.get("/projects?go=1&show=All&q=zzzz-none").status_code == 200
    assert staff.get("/projects?go=1&show=All&q=").status_code == 200                # empty: the list


def test_send_to_client_lists_odoo_contacts():
    """Send to client: the client's Odoo contacts not on the list yet, one press each; removed ones and ones without email left out."""
    staff.post("/login/dev/1")
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref=REF).one()
        s.add_all([db.ClientContact(client_id=o.client_id, odoo_id=901, name="Ms Rao", email="Rao@Achievers.in"),
                   db.ClientContact(client_id=o.client_id, odoo_id=902, name="Mr Gone", email="gone@achievers.in", removed_at=db.now()),
                   db.ClientContact(client_id=o.client_id, odoo_id=903, name="No Mail", email="")])
        s.commit()
    h = staff.get(A + "/issue").text
    assert 'data-addto="rao@achievers.in"' in h and "gone@achievers.in" not in h and "No Mail" not in h
    assert 'data-addto="%s"' % SINGH not in h                                          # already on the list
