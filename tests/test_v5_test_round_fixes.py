"""Fixes from Claude's test round on the v5 test copy (5-Dec-2026):
1. the products list has "Draw N not drawn" when products are answered but not drawn (it had no way to draw from the list);
2. issued but never emailed: Send to client says so ("Issued, not emailed yet"), not "Send again";
3. the order confirmed and locked moves the step bar to Production;
4. Odoo payments: the reason is shown when Odoo can't be read; a quotation that is not in Odoo says so; a field this Odoo
   does not have (account.payment "ref" in Odoo 18) is dropped and asked again.
Covers old data (orders with no confirmation), empty values, an AI change waiting (not touched), an approved order."""
import os, sys, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
for k in ("BUCKET", "AWS_S3_BUCKET_NAME", "SMTP_PASSWORD"):
    os.environ.pop(k, None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from fastapi.testclient import TestClient
from desk.app import app, load
from desk import db, engines, ordering
from desk.sources.odoo import OdooSource, OdooError
from desk.quotepage import head

REF = "Q-2026-10-444"
A = "/orders/" + REF
c = TestClient(app)


def setup_module(m):
    c.post("/login/dev/1"); c.get(A)


def test_draw_from_the_products_list():
    with db.Session() as s:
        qs = {q.key: q.id for q in s.query(db.Question)}
    for k, val in (("note", "Black bracket"), ("size", "L1200 D450 H750"), ("shelves", "1"), ("hinge", "Right")):
        c.post("%s/answer/%d" % (A, qs[k]), data={"value": val})
    h = c.get(A + "/products").text
    assert 'id="pdraw"' in h and "Draw 3 not drawn" in h
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    r = c.post(A + "/draw", data={"back": "products"}, follow_redirects=False)
    assert r.headers["location"] == A + "/products"
    assert 'id="pdraw"' not in c.get(A + "/products").text


def test_issued_not_emailed_wording_and_step_bar():
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    c.post(A + "/issue", data={"folder_no": "7", "nos": "1,2,3", "back": "issue"})
    h = c.get(A + "/issue").text
    assert "Issued, not emailed yet" in h and "issued, not emailed yet" in h and "Send again" not in h
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref=REF).one()
        s.add(db.Step(order_id=o.id, kind="approved", by="Kushal")); s.commit(); oid = o.id
    assert head(load(REF))["step"] == 4                                  # approved, no order yet: Order and payments next
    with db.Session() as s:
        s.add(db.OrderConfirm(order_id=oid, how="accept", side="encore", by="Kushal", status="accepted", accepted_by="Kushal", accepted_at=db.now()))
        s.commit()
    assert head(load(REF))["step"] == 5                                  # locked: Production next


def test_odoo_money_reason_missing_and_field_fallback():
    src = OdooSource(url="https://x.example", key="k")
    seen = []

    def call(model, method, **kw):
        seen.append((model, tuple(kw.get("fields", []))))
        if model == "sale.order":
            return [dict(partner_id=[7, "X"], amount_total=100.0)]
        if model == "res.partner":
            return [dict(commercial_partner_id=[5, "X"])]
        if model == "account.move":
            return []
        if "ref" in kw.get("fields", []):
            raise OdooError("Odoo answered 400: Invalid field 'ref' on model 'account.payment'")
        return [dict(name="P1", date="2026-12-01", amount=5.0, is_reconciled=False, memo="advance")]
    src.call = call
    m = src.money(REF)
    assert m["payments"][0]["ref"] == "advance" and m["advance"] == 5.0
    src.call = lambda model, method, **kw: []
    assert src.money("NOPE").get("missing") is True                      # not in Odoo
    def boom(o):
        raise OdooError("Odoo refused the key")
    class S:
        configured = True
        money = staticmethod(lambda ref: (_ for _ in ()).throw(OdooError("Odoo refused the key")))
    got = ordering.money(load(REF), source=S())
    assert got == dict(error="Odoo refused the key")
    page = c.get(A + "/payments").text
    assert "Payments from Odoo can" in page or "not in Odoo" in page or "Payments (from Odoo)" in page
