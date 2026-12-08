"""v5 N23 (mockup v5): the quotation's Production tab. Pick approved drawings -> production set S1, S2 ...; each set has
Complete BOM, Product BOM, Cutting lists, Labels, Production drawings and Department drawings; a set whose drawing changed
after it is flagged "redo" and can be made again; the Production section lists the sets by quotation.
Covers: old data (production drawings made the old way, no sets), a drawing with an AI change waiting, approved / not approved
drawings (started early), empty values (nothing ticked, unknown product), sales kept out. Needs ENGINES_DIR."""
import os, sys, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
for k in ("BUCKET", "AWS_S3_BUCKET_NAME", "SMTP_PASSWORD"):
    os.environ.pop(k, None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from fastapi.testclient import TestClient
from desk.app import app
from desk import db, engines, storage

c = TestClient(app)
REF = "Q-2026-10-444"
A = "/orders/" + REF
KUSHAL, SUSHIL = 1, 2


def as_(uid):
    c.post("/logout"); c.post("/login/dev/%d" % uid)


def oid():
    with db.Session() as s:
        return s.query(db.Order).filter_by(source_ref=REF).one().id


def test_production_sets(monkeypatch):
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    monkeypatch.setattr(storage, "keep", lambda path, key: key)
    as_(SUSHIL); c.get(A)
    with db.Session() as s:
        qs = {q.key: q.id for q in s.query(db.Question)}
    for key, val in (("note", "Black bracket"), ("size", "L1200 D450 H750"), ("shelves", "1"), ("hinge", "Right")):
        c.post("%s/answer/%d" % (A, qs[key]), data={"value": val})
    c.post(A + "/draw")
    c.post(A + "/issue", data={"folder_no": "5", "back": "issue"})
    # before approval: the tab is locked
    assert "Production opens when" in c.get(A + "/production").text
    with db.Session() as s:
        o = s.get(db.Order, oid()); o.delivery_date = "10 DEC 2026"
        revs = {l.no: l.revisions[-1].id for l in o.lines if l.revisions}
        # Product 1 approved on the portal, the others not yet; an admin started production early
        s.add(db.Approval(order_id=o.id, revision_id=revs[1], outcome="approved", name="Mr Singh", how="portal"))
        s.add(db.Step(order_id=o.id, kind="early_production", note="Urgent, PO coming", by="Kushal Singhal"))
        l3 = next(l for l in o.lines if l.no == 3)
        s.add(db.AiTurn(line_id=l3.id, typed="2 shelves", kind="change", said="Shelves 2", status="trial", values={}, by="Anchal"))   # AI change waiting
        s.commit()
    h = c.get(A + "/production").text
    assert "Make a production set" in h and "Started early by" in h and "Not approved yet" in h and "Approved" in h
    # empty values and unknown product
    assert c.post(A + "/production/sets", data={}).status_code == 400
    assert c.post(A + "/production/sets", data={"no": "99"}).status_code == 400
    # sales kept out
    with db.Session() as s:
        if not s.query(db.User).filter_by(role="sales").first():
            s.add(db.User(email="sales.t@encoreprimefurniture.com", name="Sales T", role="sales")); s.commit()
        sid = s.query(db.User).filter_by(role="sales").first().id
    as_(sid); assert c.post(A + "/production/sets", data={"no": "1"}).status_code == 403; as_(SUSHIL)

    r = c.post(A + "/production/sets", data={"no": ["1", "3"]}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith("?s=1")
    with db.Session() as s:
        b = s.query(db.ProdBatch).one()
        assert set(b.revs) == {"1", "3"} and b.made_by == "Sushil Singhal"
        assert b.files.get("complete_bom") and os.path.exists(b.files["complete_bom"]), b.errors
        assert set((b.files.get("product_bom") or {})) == {"1", "3"}
        ps1 = s.query(db.ProductionSet).join(db.OrderLine).filter(db.OrderLine.no == 1, db.ProductionSet.kind == "PRODUCTION").count()
        ps2 = s.query(db.ProductionSet).join(db.OrderLine).filter(db.OrderLine.no == 2).count()
        assert ps1 == 1 and ps2 == 0                                           # only the ticked products are drawn
        bid = b.id
    for t, want in (("bom", "Download the complete BOM"), ("pbom", "product_bom?no=3"), ("drawings", "Open the production drawing"),
                    ("dept", "copy?dept=panel")):
        assert want in c.get(A + "/production?s=1&t=" + t).text, t
    assert c.get(A + "/production/sets/%d/file/complete_bom" % bid).status_code == 200
    assert c.get(A + "/production/sets/%d/file/product_bom?no=3" % bid).status_code == 200
    assert c.get(A + "/production/sets/%d/file/nothing" % bid).status_code == 404
    # Kushal 8-Dec-2026: every file of the set in one download
    assert "Download all files (one zip)" in c.get(A + "/production?s=1").text
    r = c.get(A + "/production/sets/%d/all.zip" % bid)
    import io, zipfile
    names = zipfile.ZipFile(io.BytesIO(r.content)).namelist()
    assert r.status_code == 200 and any(n.endswith("Complete BOM.xlsx") for n in names) and any("Product 3 BOM" in n for n in names)
    assert any(n.endswith(".pdf") and "Product 1" in n for n in names), names
    assert c.get(A + "/production/sets/999/all.zip").status_code == 404
    # a newer revision of product 3 -> S1 flagged redo; Make it again -> S2 with the same products
    with db.Session() as s:
        l3 = s.query(db.OrderLine).filter_by(order_id=oid(), no=3).one()
        r = l3.revisions[-1]
        s.add(db.Revision(line_id=l3.id, number=r.number, rev="B", spec=r.spec, files=r.files, engine_version=r.engine_version, issued_by="Sushil Singhal"))
        s.commit()
    h = c.get(A + "/production?s=1").text
    assert "Drawing changed after this set" in h and "Product 3 has a newer revision" in h and "Make it again" in h
    c.post(A + "/production/sets", data={"again": str(bid)})
    with db.Session() as s:
        assert [b.no for b in s.query(db.ProdBatch).order_by(db.ProdBatch.no)] == [1, 2]
    # the Production section lists the sets by quotation
    h = c.get("/production").text
    assert "Production sets by quotation" in h and "S1 · Products 1, 3 · redo" in h and "S2 · Products 1, 3" in h


def test_old_data_page_without_sets():
    """An order made before sets (no ProdBatch, maybe old production drawings) still opens the Production section."""
    as_(KUSHAL)
    assert c.get("/production").status_code == 200


def test_sales_sees_no_production_tab():
    """Go-live test round (Kushal 6-Dec-2026): a salesperson's order tabs leave out Production (it would answer 'Not shown for your role')."""
    with db.Session() as s:
        if not s.query(db.User).filter_by(role="sales").first():
            s.add(db.User(email="sales.t2@encoreprimefurniture.com", name="Sales T2", role="sales")); s.commit()
        sid = s.query(db.User).filter_by(role="sales").first().id
    as_(sid)
    h = c.get(A + "/products").text
    assert 'href="%s/production"' % A not in h and 'href="%s/payments"' % A in h
    as_(SUSHIL)
    assert 'href="%s/production"' % A in c.get(A + "/products").text
