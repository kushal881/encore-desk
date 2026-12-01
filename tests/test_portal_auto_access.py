"""Issue #131: portal access is automatic. The client's emails come from the Odoo quotation by themselves, and every email
drawings are sent to is put on the order's access list, so nobody is left unable to sign in. If Odoo has no email, the
Issue drawings tab shows one plain line and one field. Mail is replaced by a stand-in. No engines are needed: issued and
approved drawings are written straight into the database."""
import os, sys, tempfile, re, copy
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
for k in ("BUCKET", "AWS_S3_BUCKET_NAME", "SMTP_PASSWORD"):
    os.environ.pop(k, None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
import desk.app as appmod
from desk.app import app
from desk import db, issuing, portal, quotes
from desk.sources.sample import SampleSource
from desk.sources.odoo import contact_emails

staff = TestClient(app)
staff.post("/login/dev/2")
MAIL = []
ODOO = {}                       # ref -> the client emails the stand-in Odoo gives for that quotation


@pytest.fixture(autouse=True)
def stand_ins(monkeypatch):
    monkeypatch.setattr(issuing, "send", lambda to, cc, subject, body, att=None, name=None: MAIL.append(dict(to=to, cc=cc, subject=subject, body=body)))
    real = SampleSource().get_order

    def get_order(ref):
        if ref not in ODOO:
            raise KeyError(ref)
        src = copy.deepcopy(real("Q-2026-10-444"))
        src.ref, src.client_emails = ref, list(ODOO[ref])
        return src
    monkeypatch.setattr(appmod.SOURCE, "get_order", get_order)


def order(ref):
    with db.Session() as s:
        return s.scalar(select(db.Order).where(db.Order.source_ref == ref))


def access(ref):
    with db.Session() as s:
        o = s.scalar(select(db.Order).where(db.Order.source_ref == ref))
        return {a.email: a.can_approve for a in s.scalars(select(db.PortalAccess).where(db.PortalAccess.order_id == o.id))}


def issue(ref, approved=False):
    """Writes an issued revision for Product 1 (and the client's approval of it, when asked), as the Issue step would."""
    with db.Session() as s:
        o = s.scalar(select(db.Order).where(db.Order.source_ref == ref))
        l = s.scalar(select(db.OrderLine).where(db.OrderLine.order_id == o.id, db.OrderLine.no == 1))
        r = db.Revision(line_id=l.id, number="Encore-Dec-2026-06-%02d" % o.id, rev="A", engine_version="v1", spec={"model": "x"}, files={})
        s.add(r); s.add(db.Step(order_id=o.id, kind="issued", by="test")); s.commit()
        if approved:
            s.add(db.Approval(order_id=o.id, revision_id=r.id, outcome="approved", name="Mr Singh", email="old@client.in", how="email", by="test"))
            s.commit()
        return r.id


def send(ref, to, cc="", can_approve=True, form=True):
    data = dict(kind="first", to=to, cc=cc, subject="Drawings", body="Please see the drawings.")
    if form:
        data["can_set"] = "1"
        if can_approve:
            data["can_approve"] = "1"
    return staff.post("/orders/%s/email" % ref, data=data, follow_redirects=False)


def code_sent_to(email):
    MAIL.clear()
    TestClient(app).post("/portal/code", data={"email": email})
    return any(m["to"] == [email] and m["subject"].startswith("Your Encore code") for m in MAIL)


def test_odoo_email_is_on_the_list_without_any_click():
    ODOO["Q-131-01"] = [dict(email="rao@bluesky.in", name="Ms Rao")]
    assert staff.get("/orders/Q-131-01").status_code == 200          # the order is read from Odoo: nothing else is clicked
    assert access("Q-131-01") == {"rao@bluesky.in": True}               # can approve, view and comment
    assert order("Q-131-01").client_emails == [dict(email="rao@bluesky.in", name="Ms Rao")]
    assert code_sent_to("rao@bluesky.in")                               # the client can sign in
    page = staff.get("/orders/Q-131-01/issue").text
    assert "No client email in Odoo" not in page and "rao@bluesky.in" in page


def test_two_contacts_both_listed():
    ODOO["Q-131-02"] = contact_emails([("Ms Rao", "Rao@BlueSky.in"), ("Blue Sky Ltd", "accounts@bluesky.in; RAO@bluesky.in"), ("Billing", "Bills <bills@bluesky.in>")])
    staff.get("/orders/Q-131-02")
    assert access("Q-131-02") == {"rao@bluesky.in": True, "accounts@bluesky.in": True, "bills@bluesky.in": True}
    assert code_sent_to("accounts@bluesky.in") and code_sent_to("bills@bluesky.in")


def test_no_email_in_odoo_one_line_and_one_field():
    ODOO["Q-131-03"] = []
    page = staff.get("/orders/Q-131-03/issue").text
    assert page.count("No client email in Odoo") == 1 and 'id="no-email"' in page
    assert not code_sent_to("typed@client.in")                          # not listed yet: no code
    staff.post("/orders/Q-131-03/access", data={"email": "Typed@Client.in", "can": "approve"})
    assert access("Q-131-03") == {"typed@client.in": True}
    assert "No client email in Odoo" not in staff.get("/orders/Q-131-03/issue").text
    assert code_sent_to("typed@client.in")


def test_sending_to_a_new_email_adds_it():
    ODOO["Q-131-04"] = [dict(email="rao@bluesky.in", name="Ms Rao")]
    staff.get("/orders/Q-131-04")
    issue("Q-131-04")
    staff.post("/orders/Q-131-04/access", data={"email": "rao@bluesky.in", "can": "view"})     # changed by hand to view only
    MAIL.clear()
    r = send("Q-131-04", "rao@bluesky.in, New.Person@client.in", cc="boss@client.in")
    assert r.status_code == 303
    got = access("Q-131-04")
    assert got["new.person@client.in"] is True                          # added, can approve (the tick, on by default)
    assert got["rao@bluesky.in"] is False                               # already listed: left exactly as it was
    assert "boss@client.in" not in got                                  # CC never signs in
    personal = [m for m in MAIL if m["to"] == ["new.person@client.in"]]
    assert personal and "/portal/link/" in personal[0]["body"]          # the new person got their own sign-in link
    assert code_sent_to("new.person@client.in")
    # the tick taken off: view and comment
    send("Q-131-04", "viewer@client.in", can_approve=False)
    assert access("Q-131-04")["viewer@client.in"] is False
    # an older form without the tick: can approve, as Kushal decided
    send("Q-131-04", "older@client.in", form=False)
    assert access("Q-131-04")["older@client.in"] is True
    with db.Session() as s:
        texts = [m.text for m in s.scalars(select(db.Message).where(db.Message.order_id == order("Q-131-04").id))]
    assert any("Portal access given for new.person@client.in" in t and "automatically" in t for t in texts)


def test_archived_order_gives_no_access():
    ODOO["Q-131-05"] = [dict(email="gone@client.in", name="")]
    staff.get("/orders/Q-131-05")
    issue("Q-131-05")
    with db.Session() as s:
        o = s.scalar(select(db.Order).where(db.Order.source_ref == "Q-131-05"))
        o.archived_at = db.now(); s.commit()
    send("Q-131-05", "late@client.in")
    assert set(access("Q-131-05")) == {"gone@client.in", "late@client.in"}    # kept on the list (Reopen gives it back) ...
    assert portal.listed("gone@client.in") == [] and portal.listed("late@client.in") == []   # ... but counts for nothing
    assert not code_sent_to("gone@client.in") and not code_sent_to("late@client.in")


def test_old_order_issued_before_this_change():
    ODOO["Q-131-06"] = []
    staff.get("/orders/Q-131-06")
    rid = issue("Q-131-06")
    with db.Session() as s:                                            # as an earlier desk left it: emails never read, one typed by hand
        o = s.scalar(select(db.Order).where(db.Order.source_ref == "Q-131-06"))
        o.client_emails = None
        for a in s.scalars(select(db.PortalAccess).where(db.PortalAccess.order_id == o.id)):
            s.delete(a)
        s.add(db.PortalAccess(order_id=o.id, email="handtyped@client.in", can_approve=False, added_by="Suraj"))
        s.commit()
    ODOO["Q-131-06"] = [dict(email="contact@client.in", name="Mr Singh"), dict(email="handtyped@client.in", name="")]
    page = staff.get("/orders/Q-131-06/issue").text                    # opening the tab reads Odoo once
    assert access("Q-131-06") == {"handtyped@client.in": False, "contact@client.in": True}   # hand-typed row untouched
    assert "contact@client.in" in page and order("Q-131-06").client_emails is not None
    with db.Session() as s:
        r = s.get(db.Revision, rid)
        assert (r.rev, r.number) == ("A", "Encore-Dec-2026-06-%02d" % order("Q-131-06").id)    # the issued drawing is unchanged
    # Odoo not reachable for an old order: the tab still opens, and it is tried again next time
    with db.Session() as s:
        o = s.scalar(select(db.Order).where(db.Order.source_ref == "Q-131-06")); o.client_emails = None; s.commit()
    del ODOO["Q-131-06"]
    assert staff.get("/orders/Q-131-06/issue").status_code == 200 and order("Q-131-06").client_emails is None


def test_removed_by_hand_is_not_added_back_but_a_new_odoo_contact_is():
    ODOO["Q-131-07"] = [dict(email="rao@bluesky.in", name="Ms Rao")]
    staff.get("/orders/Q-131-07")
    with db.Session() as s:
        aid = s.scalar(select(db.PortalAccess.id).where(db.PortalAccess.email == "rao@bluesky.in", db.PortalAccess.order_id == order("Q-131-07").id))
    staff.post("/orders/Q-131-07/access/%d/remove" % aid)
    ODOO["Q-131-07"] = [dict(email="rao@bluesky.in", name="Ms Rao"), dict(email="second@bluesky.in", name="Mr Das")]
    quotes.check("Q-131-07")                                            # the quotation read again (Check now / Odoo webhook)
    assert access("Q-131-07") == {"second@bluesky.in": True}


def test_approved_or_locked_drawing_unchanged():
    ODOO["Q-131-08"] = [dict(email="rao@bluesky.in", name="Ms Rao")]
    staff.get("/orders/Q-131-08")
    rid = issue("Q-131-08", approved=True)
    page = staff.get("/orders/Q-131-08/issue").text
    assert "issued and approved" in page                                # locked, as before
    send("Q-131-08", "site@bluesky.in")
    assert access("Q-131-08") == {"rao@bluesky.in": True, "site@bluesky.in": True}
    with db.Session() as s:
        aps = list(s.scalars(select(db.Approval).where(db.Approval.revision_id == rid)))
        assert [(a.outcome, a.name, a.email) for a in aps] == [("approved", "Mr Singh", "old@client.in")]   # the approval record is untouched
        assert [r.rev for r in s.scalars(select(db.Revision).where(db.Revision.id == rid))] == ["A"]
    assert "issued and approved" in staff.get("/orders/Q-131-08/issue").text


def test_drawing_with_an_ai_change_waiting():
    ODOO["Q-131-09"] = [dict(email="rao@bluesky.in", name="Ms Rao")]
    staff.get("/orders/Q-131-09")
    issue("Q-131-09")
    with db.Session() as s:
        l = s.scalar(select(db.OrderLine).where(db.OrderLine.order_id == order("Q-131-09").id, db.OrderLine.no == 1))
        s.add(db.AiTurn(line_id=l.id, typed="make it 1500 wide", kind="change", said="width 1500", values={"width": 1500}, status="trial")); s.commit()
        tid = s.scalar(select(db.AiTurn.id).where(db.AiTurn.line_id == l.id))
    page = staff.get("/orders/Q-131-09/issue").text
    assert "Accept or Undo the change first" in page                    # still blocks a new issue of that product
    send("Q-131-09", "new@bluesky.in")
    assert access("Q-131-09") == {"rao@bluesky.in": True, "new@bluesky.in": True}
    with db.Session() as s:
        assert s.get(db.AiTurn, tid).status == "trial"                  # the waiting change is not accepted or undone by this


def test_empty_or_invalid_email_is_never_added():
    ODOO["Q-131-10"] = [dict(email="", name="No one"), dict(email="   ", name=""), dict(email=None, name="")]
    staff.get("/orders/Q-131-10")
    assert access("Q-131-10") == {} and order("Q-131-10").client_emails == []
    assert "No client email in Odoo" in staff.get("/orders/Q-131-10/issue").text
    oid = order("Q-131-10").id
    assert issuing.ensure_access(oid, ["", None, "not-an-email", " ", dict(email="", name="x")], "test") == []
    assert access("Q-131-10") == {}
    assert contact_emails([("A", False), ("B", ""), ("C", None), ("D", "no address here")]) == []
    r = staff.post("/orders/Q-131-10/access", data={"email": "   ", "can": "approve"}, follow_redirects=False)
    assert r.status_code in (303, 422) and access("Q-131-10") == {}
    assert send("Q-131-10", "").status_code == 303 and access("Q-131-10") == {}       # an empty To sends nothing and adds nobody
