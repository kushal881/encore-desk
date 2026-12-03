"""v5 N01 part 2 (mockup v5, hard rule 2): no engine or bridge words on the screens staff use.
"AI waiting" and "Bridge" filter chips are gone: their products count under "To check". A bridge drawing (old data from
before v5) shows "AI drew parts", never "BRIDGE". Covers old data, an AI change still waiting, an approved / locked
product, and empty values (no drawing, no area)."""
import os, sys, tempfile, re
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from fastapi.testclient import TestClient
from desk.app import app, load
from desk import db
from desk.products import rows_for, counts, CHIPS, status_of

REF = "Q-2026-10-444"
A = "/orders/" + REF
c = TestClient(app)
c.post("/login/dev/1")
BANNED = re.compile(r">[^<]*\b(BRIDGE|Bridge|AI waiting)\b[^<]*<")


def _setup():
    """Every product drawn; Product 1 approved (locked), Product 2 an old bridge drawing, the rest previews."""
    c.get(A)
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref=REF).one()
        ls = sorted(s.query(db.OrderLine).filter_by(order_id=o.id), key=lambda l: l.no)
        for l in ls:
            if l.drawing is None:
                l.drawing = db.Drawing(status="preview", engine_version="v11", spec={}, files={})
        l1 = ls[0]
        if not s.query(db.Revision).filter_by(line_id=l1.id).count():
            r = db.Revision(line_id=l1.id, number="Encore-Nov-2026-09-01", rev="A", engine_version="v11", spec={"model": None}, files={})
            s.add(r); s.flush()
            l1.drawing.spec, l1.drawing.made_at = {"model": None}, r.issued_at
            s.add(db.Approval(order_id=o.id, revision_id=r.id, outcome="approved", name="Mr Singh", how="email"))
        if len(ls) > 1:                                         # old data: a bridge drawing uploaded by an earlier desk
            ls[1].drawing.engine_version = "BRIDGE"
            ls[1].drawing.spec = {"bridge": {"upload": 1, "request": 0}}
        s.commit()
    return load(REF)


def test_chips_have_no_ai_or_bridge_words():
    assert "ai" not in [k for k, _ in CHIPS] and "bridge" not in [k for k, _ in CHIPS]
    assert all(lab not in ("AI waiting", "Bridge") for _, lab in CHIPS)


def test_ai_change_waiting_counts_under_to_check():
    o = _setup()
    if len(o.lines) < 3:
        pytest.skip("sample order too small")
    o.lines[2].ai_waiting = True
    rows = rows_for(o)
    by = {r["no"]: r for r in rows}
    assert by[o.lines[2].no]["key"] == "ai"
    cn = counts(rows)
    assert cn["review"] == sum(1 for r in rows if r["key"] in ("review", "ai", "failed"))
    assert "ai" not in cn and "bridge" not in cn


def test_approved_product_stays_approved():
    o = _setup()
    by = {r["no"]: r for r in rows_for(o)}
    assert by[o.lines[0].no]["key"] == "approved" and by[o.lines[0].no]["text"] == "Approved" and not by[o.lines[0].no]["pick"]


def test_old_bridge_drawing_shows_plain_words():
    o = _setup()
    if len(o.lines) < 2:
        pytest.skip("sample order too small")
    rows = {r["no"]: r for r in rows_for(o)}
    assert rows[o.lines[1].no]["by"] in ("AI", "Desk")
    for url in (A + "/products", "/projects", "/"):
        h = c.get(url).text
        assert not BANNED.search(h), (url, BANNED.search(h).group(0))
    h = c.get(A + "/products").text
    assert "Drawn by" in h and ">Engine<" not in h and ">Bridge<" not in h


def test_empty_values_no_drawing_and_no_area():
    o = _setup()
    with db.Session() as s:
        od = s.query(db.Order).filter_by(source_ref=REF).one()
        if not s.query(db.NoDrawingLine).filter_by(order_id=od.id, no=99).count():
            s.add(db.NoDrawingLine(order_id=od.id, no=99, name="Installation and transport", qty=1, reason="", by=""))
            s.commit()
    rows = rows_for(load(REF))
    nd = [r for r in rows if r["key"] == "nodrawing"]
    assert nd and nd[0]["text"] == "No drawing · set aside" and counts(rows)["nodrawing"] == len(nd)
    h = c.get(A + "/products").text
    assert "No drawing · set aside" in h and not BANNED.search(h)


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
