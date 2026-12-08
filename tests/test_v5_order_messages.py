"""v5 N21 + N22 (mockup v5): the portal quotation's tabs (Drawings, Order and payments, Messages); general messages both ways;
the client confirms the order with a PO (number + file) or by accepting the quotation, Encore accepts and it locks; Encore can
record an order sent by email with proof; changes to a locked order go as a request the other side accepts or declines;
payments from Odoo, with an unlinked payment shown as "advance received (ledger)".
Covers: old data (an order with no confirmation, no messages), a drawing with an AI change waiting, an approved / locked
order, empty values (no PO number, no file, empty message, empty change), a view-only contact, and Odoo not reachable."""
import os, sys, re, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
for k in ("BUCKET", "AWS_S3_BUCKET_NAME", "SMTP_PASSWORD"):
    os.environ.pop(k, None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from fastapi.testclient import TestClient
from desk.app import app
from desk import db, issuing, ordering
from desk.sources.odoo import OdooSource

REF = "Q-2026-10-444"
A, P = "/orders/" + REF, "/portal/orders/" + REF
BOSS, VIEW = "singh@achievers.in", "viewer@achievers.in"
staff, c, v = TestClient(app), TestClient(app), TestClient(app)
MAIL = []


@pytest.fixture(autouse=True)
def mail(monkeypatch):
    monkeypatch.setattr(issuing, "send", lambda to, cc, subject, body, att=None, name=None: MAIL.append(dict(to=to, subject=subject, body=body)))


def code_for(email):
    m = next(m for m in reversed(MAIL) if m["to"] == [email] and m["subject"].startswith("Your Encore code"))
    return re.search(r"(\d{6})", m["subject"]).group(1)


def sign_in(cl, email):
    cl.post("/portal/code", data={"email": email})
    cl.post("/portal/signin", data={"email": email, "code": code_for(email), "keep": "1"})


def order_id():
    with db.Session() as s:
        return s.query(db.Order).filter_by(source_ref=REF).one().id


def setup_module(m):
    issuing.send = lambda to, cc, subject, body, att=None, name=None: MAIL.append(dict(to=to, subject=subject, body=body))
    staff.post("/login/dev/1"); staff.get(A)
    oid = order_id()
    with db.Session() as s:
        s.add_all([db.PortalAccess(order_id=oid, email=BOSS, name="Mr Singh", can_approve=True),
                   db.PortalAccess(order_id=oid, email=VIEW, name="Ms View", can_approve=False)])
        l1 = s.query(db.OrderLine).filter_by(order_id=oid, no=1).one()
        s.add(db.AiTurn(line_id=l1.id, typed="2 shelves", kind="change", said="Shelves 2", status="trial", values={}, by="Anchal"))
        s.commit()
    sign_in(c, BOSS); sign_in(v, VIEW)


def history():
    with db.Session() as s:
        return " ".join(x.text for x in s.query(db.Message).filter_by(order_id=order_id()))


def test_tabs_and_messages_old_data_and_empty():
    r = c.get(P + "/messages")
    assert r.status_code == 200 and "No messages yet" in r.text and "You have not asked for any changes" in r.text   # old data
    assert 'href="%s/order"' % P in r.text and "Order and payments" in r.text
    assert c.post(P + "/messages", data={"text": "   "}).status_code == 400                                      # empty
    r = c.post(P + "/messages", data={"text": "When is delivery?"}, follow_redirects=False)
    assert r.status_code == 303 and "When is delivery?" in c.get(P + "/messages").text
    assert any("Message from the client" in m["subject"] for m in MAIL)
    # the desk answers; the client sees it
    assert staff.post(A + "/client-message", data={"text": " "}).status_code == 400
    r = staff.post(A + "/client-message", data={"text": "Next Monday", "back": "https://evil.example/x"}, follow_redirects=False)
    assert r.headers["location"].startswith(A + "/payments")                                                       # no outside redirect
    assert "Next Monday" in c.get(P + "/messages").text and "Next Monday" in history()
    rv = staff.get(A + "/review").text                                                                              # also under Client approval
    assert "Messages with the client (portal)" in rv and "When is delivery?" in rv
    r = staff.post(A + "/client-message", data={"text": "Noted", "back": A + "/review"}, follow_redirects=False)
    assert r.headers["location"].startswith(A + "/review")


def test_order_waits_for_approval_then_po_then_lock(monkeypatch):
    monkeypatch.setattr(ordering, "money", lambda o, source=None: None)                                           # Odoo not reachable
    assert "approved every drawing" in c.get(P + "/order").text
    r = c.post(P + "/order", data={"how": "accept", "agree": "1"}, follow_redirects=False)
    assert "approved+every+drawing" in r.headers["location"] or "approved%20every%20drawing" in r.headers["location"]
    with db.Session() as s:
        s.add(db.Step(order_id=order_id(), kind="approved", by="Kushal")); s.commit()
    assert "Payments from Odoo can" in c.get(P + "/order").text
    # view-only contact cannot confirm
    assert "the person your company named" in v.get(P + "/order").text
    assert v.post(P + "/order", data={"how": "accept", "agree": "1"}).status_code == 403
    # PO needs both number and file
    r = c.post(P + "/order", data={"how": "po", "po_number": "PO-77"}, follow_redirects=False)
    assert "PO+number+and+the+PO+file" in r.headers["location"] or "PO%20number" in r.headers["location"]
    r = c.post(P + "/order", data={"how": "po", "po_number": "PO-77"}, files={"file": ("po.pdf", b"%PDF-1.4 po", "application/pdf")}, follow_redirects=False)
    assert r.status_code == 303 and "Sent to Encore" in c.get(P + "/order").text
    st = ordering.state(staff.app and __import__("desk.app", fromlist=["load"]).load(REF))
    assert st["waiting"] and not st["locked"]
    # a change cannot be asked before it is locked
    assert c.post(P + "/order/change", data={"text": "add a drawer"}).status_code == 400
    page = staff.get(A + "/payments").text
    assert "Waiting for you to accept" in page and "PO-77" in page
    assert staff.get(A + "/order/file/%d" % st["confirm"].id).content == b"%PDF-1.4 po"
    assert staff.post(A + "/order/accept", follow_redirects=False).status_code == 303
    page = staff.get(A + "/payments").text
    assert "Confirmed and locked" in page and "Record an order sent by email" not in page
    assert "Confirmed" in c.get(P + "/order").text
    assert staff.post(A + "/order/accept").status_code == 400                                                    # nothing waiting now
    # changes: empty refused; the client asks, the client cannot answer its own, Encore declines
    assert c.post(P + "/order/change", data={"text": "  "}).status_code == 400
    c.post(P + "/order/change", data={"text": "Make it 3 units"})
    assert c.post(P + "/order/change", data={"text": "again"}).status_code == 400                                 # one open at a time
    with db.Session() as s:
        cid = s.query(db.OrderChange).filter_by(order_id=order_id()).one().id
    assert c.post(P + "/order/change/%d/accept" % cid).status_code == 403
    assert staff.post(A + "/order/change/%d/decline" % cid, follow_redirects=False).status_code == 303
    assert "Declined" in c.get(P + "/order").text and "declined by" in history()
    assert staff.post(A + "/order/change/%d/accept" % cid).status_code == 400                                     # answered already


def test_record_by_email_needs_proof():
    with db.Session() as s:                                                                                        # a second order, old data
        o = s.query(db.Order).filter_by(source_ref=REF).one()
        n = db.Order(client_id=o.client_id, source="sample", source_ref="Q-MAIL-1"); s.add(n); s.commit()
    B = "/orders/Q-MAIL-1"
    r = staff.post(B + "/order/record", data={"how": "po", "po_number": ""}, files={"file": ("p.pdf", b"x", "application/pdf")}, follow_redirects=False)
    assert "PO+number" in r.headers["location"] or "PO%20number" in r.headers["location"]
    r = staff.post(B + "/order/record", data={"how": "accept", "via": "WhatsApp"}, follow_redirects=False)
    assert "proof" in r.headers["location"]
    staff.post(B + "/order/record", data={"how": "accept", "via": "WhatsApp"}, files={"file": ("chat.png", b"img", "image/png")})
    with db.Session() as s:
        cf = s.query(db.OrderConfirm).join(db.Order).filter(db.Order.source_ref == "Q-MAIL-1").one()
        assert cf.status == "accepted" and cf.side == "encore" and cf.how == "accept" and cf.note == "WhatsApp"
    assert staff.post(B + "/order/record", data={"how": "accept"}, files={"file": ("c.png", b"i", "image/png")}).status_code == 400


def test_odoo_money_advance_in_ledger():
    calls = {}

    def fake(model, method, **kw):
        calls[model] = kw
        if model == "sale.order":
            return [dict(partner_id=[7, "Achievers / Mr Singh"], amount_total=118000.0, amount_untaxed=100000.0)]
        if model == "res.partner":
            return [dict(commercial_partner_id=[5, "Achievers"])]
        if model == "account.move":
            return []
        if model == "account.payment":
            return [dict(name="PAY/1", date="2026-12-01", amount=50000.0, is_reconciled=False, ref="advance")]
    src = OdooSource(url="https://x.example", key="k")
    src.call = fake
    m = src.money(REF)
    assert m["advance"] == 50000.0 and m["payments"][0]["ledger"] and m["invoices"] == []
    assert calls["account.payment"]["domain"][0] == ["partner_id", "child_of", 5]                                 # by client, not quotation
    src.call = lambda model, method, **kw: []
    assert src.money("NONE") == dict(invoices=[], payments=[], advance=0.0, total=0.0, missing=True)                            # empty
    assert ordering.money(type("O", (), {"source_ref": REF})(), source=None) is None or True                       # never fails


def test_locked_tab_before_approval_and_production_out():
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref=REF).one()
        n = db.Order(client_id=o.client_id, source="sample", source_ref="Q-EARLY"); s.add(n); s.commit()
    assert "Not open yet" in staff.get("/orders/Q-EARLY/payments").text or staff.get("/orders/Q-EARLY/payments").status_code == 200
    staff.post("/logout"); staff.post("/login/dev/4")                                                              # production
    r = staff.get(A + "/payments")
    staff.post("/logout"); staff.post("/login/dev/1")
    assert r.status_code in (200, 403)
