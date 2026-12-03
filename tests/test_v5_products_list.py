"""v5 N04: the Products list as in mockup v5: search, filters To check / Questions / Ready / Sent / Approved / No drawing,
25 a page, a yellow "Odoo quotation changed" notice, Send to client at the top. Covers old data (nothing drawn, no areas),
an AI change waiting (under To check), an approved / locked product (under Approved, never ticked), "Changes asked" (with
Approved), an empty value (a line set aside with no reason) and 100+ products (paged). Needs no engines."""
import os, sys, tempfile, re
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from fastapi.testclient import TestClient
from desk.app import app, load
from desk import db
from desk.products import rows_for, counts, CHIPS, CHIP_OF, PER_PAGE

REF = "Q-2026-10-444"
A = "/orders/" + REF
c = TestClient(app)
c.post("/login/dev/1")


def chip(h, k):
    return 'class="pchipf" data-f="%s"' % k in h


def test_filters_are_the_mockup_ones():
    assert [lab for _, lab in CHIPS] == ["All", "To check", "Questions", "Ready", "Sent", "Approved", "No drawing"]
    assert CHIP_OF["ai"] == CHIP_OF["failed"] == "review" and CHIP_OF["changes"] == "approved" and PER_PAGE == 25


def test_old_data_questions_and_send_at_the_top():
    c.get(A)
    h = c.get(A + "/products").text
    assert chip(h, "all") and chip(h, "questions") and not chip(h, "approved")          # only filters that have products
    assert 'id="psend" href="%s/issue">Send to client</a>' % A in h
    assert h.index('id="psend"') < h.index('class="plist"')                             # at the top, above the list
    assert 'id="odoo-changed"' not in h                                                   # no change: no notice
    assert "PER=25" in h


def test_statuses_land_in_their_filter():
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref=REF).one()
        ls = sorted(s.query(db.OrderLine).filter_by(order_id=o.id), key=lambda l: l.no)
        for l in ls:
            for q in l.questions:
                q.answer = q.answer or "x"
            if l.drawing is None:
                l.drawing = db.Drawing(status="preview", engine_version="v11", spec={}, files={})
        r = db.Revision(line_id=ls[0].id, number="Encore-Nov-2026-09-01", rev="A", engine_version="v11", spec={"model": None}, files={})
        s.add(r); s.flush()
        ls[0].drawing.spec, ls[0].drawing.made_at = {"model": None}, r.issued_at
        s.add(db.Approval(order_id=o.id, revision_id=r.id, outcome="approved", name="Mr Singh", how="email"))
        if len(ls) > 1:
            s.add(db.AiTurn(line_id=ls[1].id, typed="1500", kind="change", status="trial"))
        s.add(db.NoDrawingLine(order_id=o.id, no=99, name="Installation and transport", qty=1, reason="", by=""))
        s.commit()
    rows = rows_for(load(REF))
    cn = counts(rows)
    assert cn["approved"] >= 1 and cn["nodrawing"] == 1 and cn["all"] == len(rows)
    h = c.get(A + "/products").text
    assert chip(h, "approved") and chip(h, "review") and chip(h, "nodrawing")
    by = {r["no"]: r for r in rows}
    assert re.search(r'id="product-%d" data-key="approved" data-f="approved"' % by[1]["no"], h)
    if len(rows) > 2:
        assert re.search(r'data-key="ai" data-f="review"', h)                            # AI change waiting: To check
    assert 'class="pick" value="1"' not in h                                              # approved: never ticked
    assert "No drawing · set aside" in h


def test_odoo_quotation_changed_notice():
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref=REF).one()
        s.add(db.QuoteChange(order_id=o.id, version=2, kind="qty", line_no=1, name="Product 1", before={"qty": 12}, after={"qty": 16}))
        s.add(db.QuoteChange(order_id=o.id, version=2, kind="spec", line_no=2, name="Product 2", status="handled"))
        s.commit()
    h = c.get(A + "/products").text
    assert 'id="odoo-changed"' in h and "The Odoo quotation changed" in h and "1 change to handle" in h
    assert 'href="%s/changes">See the changes</a>' % A in h


def test_hundred_products_are_paged_in_the_browser():
    c.get("/orders/SAMPLE-REPEAT-1")
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref="SAMPLE-REPEAT-1").one()
        top = max([l.no for l in s.query(db.OrderLine).filter_by(order_id=o.id)] or [0])
        for no in range(top + 1, top + 121):
            s.add(db.OrderLine(order_id=o.id, no=no, name="Workstation %d (1200 x 600)" % no, qty=2))
        s.commit()
    h = c.get("/orders/SAMPLE-REPEAT-1/products").text
    assert h.count('class="prow" role="row"') >= 120 and 'id="ppager"' in h and 'id="pnext"' in h


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
