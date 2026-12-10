"""v6 N6 (#262): a confirmed BOQ makes the project's products; a later revision goes through the change matrix; the
layout brief comes from the BOQ; trading jobs make no project; Odoo and sample orders still load."""
import os, sys, tempfile, io
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import openpyxl
from fastapi.testclient import TestClient
from desk.app import app, SOURCE
from desk import db, reqlist
from desk.sources.enquiry import lines_from

c = TestClient(app)


def boq():
    wb = openpyxl.Workbook(); ws = wb.active
    ws.append(["S.No", "Description", "Unit", "Qty"])
    ws.append([None, "Open office", None, None])
    ws.append(["1", "Workstation linear 1200 x 600", "Nos", 12])
    ws.append(["2", "Workstation chair, mesh back", "Nos", 12])
    ws.append(["3", "Wall panelling in laminate", "Sqft", 200])
    ws.append([None, "Cabin 1", None, None])
    ws.append(["4", "Manager table 1650 x 750", "Nos", 1])
    b = io.BytesIO(); wb.save(b); return b.getvalue()


def confirmed(kind="office"):
    c.post("/login/dev/1")
    loc = c.post("/enquiries/new", data=dict(client="Project Client %s" % kind, kind=kind),
                 files=[("files", ("BOQ.xlsx", boq(), "application/octet-stream"))], follow_redirects=False).headers["location"]
    c.post(loc + "/read")
    n = loc.rsplit("/", 1)[1]
    with db.Session() as s:
        e = s.query(db.Enquiry).filter_by(number=n).one()
        ls = {l.serial: l.id for l in s.query(db.ReqLine).filter_by(enquiry_id=e.id)}
    c.post("/enquiries/lines/%d/save" % ls["1"], data=dict(tag="encore", model="ZEE linear 1200 x 600", qty="12"))
    c.post("/enquiries/lines/%d/save" % ls["2"], data=dict(tag="bought", model="Evolve EEC 589", qty="12"))
    c.post("/enquiries/lines/%d/save" % ls["4"], data=dict(tag="custom", qty="1"))
    c.post("/enquiries/%s/confirm" % n)
    return n, ls


def test_rev1_makes_the_project():
    n, ls = confirmed()
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref=n).one()
        names = [l.name for l in o.lines]
        assert o.source == "enquiry" and o.needs_layout
        assert names == ["ZEE linear 1200 x 600", "Manager table 1650 x 750"]                 # drawn: Encore model and custom
        assert [x.name for x in o.not_drawn] == ["Evolve EEC 589"]                            # bought-out: listed, no drawing
        assert not any("panelling" in x.name.lower() for x in o.not_drawn)                    # not our scope: left out
        assert o.lines[0].source_line == "boq-%d" % ls["1"]
    page = c.get("/enquiries/%s" % n).text
    assert "Open the project" in page and "/orders/%s" % n in page
    assert c.get("/orders/%s" % n).status_code == 200


def test_rev2_goes_through_the_change_matrix():
    n, ls = confirmed()
    c.post("/enquiries/lines/%d/save" % ls["1"], data=dict(tag="encore", model="ZEE linear 1200 x 600", qty="16"))
    c.post("/enquiries/%s/confirm" % n)
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref=n).one()
        ch = s.query(db.QuoteChange).filter_by(order_id=o.id).all()
        assert [(x.kind, x.name) for x in ch] == [("qty", "ZEE linear 1200 x 600")]
        assert s.query(db.Order).filter_by(source_ref=n).count() == 1                          # never a second project


def test_brief_from_boq():
    n, ls = confirmed()
    b = reqlist.brief_lines(n)
    assert b["open office"] == ["12 ZEE linear 1200 x 600", "12 Evolve EEC 589"] and b["cabin 1"] == ["1 Manager table 1650 x 750"]
    from desk.layoutrooms import fill_from_boq
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref=n).one()
        lay = db.Layout(order_id=o.id); s.add(lay); s.flush()
        s.add(db.LayoutRoom(layout_id=lay.id, name="Open Office", brief=[])); s.add(db.LayoutRoom(layout_id=lay.id, name="Pantry", brief=[]))
        s.flush()
        assert fill_from_boq(s, o, lay) == 1
        assert fill_from_boq(s, o, lay) == 0                                                   # never added twice
        r = s.query(db.LayoutRoom).filter_by(layout_id=lay.id, name="Open Office").one()
        assert r.brief[0]["qty"] == 12 and not r.brief[0]["ask"]


def test_trading_makes_no_project():
    n, ls = confirmed("trading")
    with db.Session() as s:
        assert s.query(db.Order).filter_by(source_ref=n).count() == 0


def test_unconfirmed_and_other_sources():
    try:
        SOURCE.get_order("ENQ-2026-9999"); assert False
    except KeyError:
        pass
    assert SOURCE.get_order("Q-2026-10-444").source in ("sample", "odoo")                     # old data: sample / Odoo orders still read
    assert lines_from([dict(kind="term", text="x"), dict(kind="item", tag="scope", text="Stone")]) == []
    l = lines_from([dict(id=5, kind="item", tag="encore", model="", text="Desk", qty=None)])[0]
    assert l.qty == 0 and l.name == "Desk" and l.line_ref == "boq-5"                          # empty values
