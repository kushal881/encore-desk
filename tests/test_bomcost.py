"""v6 N9 part 3 (#299): automatic costing of drawn products from the engine BOM x Kushal's rates (rules, no AI).
ZEE, Vertex, Zenith and Axis through the real approved engine; typed costs kept; opens stop approval; old lines."""
import os, sys, tempfile, json, io, glob
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
os.environ["DESK_USERS"] = ("kushal@encoreprimefurniture.com|Kushal Singhal|admin;sushil@encoreprimefurniture.com|Sushil Singhal|admin2;"
                            "sales@encoreprimefurniture.com|Sales One|sales;production@encoreprimefurniture.com|Prod One|production")
# made-up test rates: Encore's real rates are never in the repository (they come from the private DESK_RATES setting)
os.environ["DESK_RATES"] = ('{"board_sqft": 36, "storage_board_sqft": 48, "part_board_factor": 2, "making_sqft": 10, "eb2_m": 5, "eb08_m": 2,'
                            ' "metal_kg": 100, "screen_pinup_sqft": 100, "screen_glass_sqft": 150, "screen_al_sqft": 160, "screen_magglass_sqft": 200,'
                            ' "bracket_set": 40, "raceway_300": 50, "grommet": 20, "hinge_pair": 60, "lock_pc": 70, "handle_pc": 20, "channel_pair": 80,'
                            ' "leveller_pc": 5, "minifix_pc": 1, "dowel_pc": 1, "lpatti_pc": 3, "screw_pc": 1, "shoe_buffer_pc": 1, "shelf_pin_pc": 1}')
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
import openpyxl
from fastapi.testclient import TestClient
from desk.app import app
from desk import db, costing, bomcost, rates, engines

c = TestClient(app)
KUSHAL, SUSHIL, SALES, PROD = 1, 2, 3, 4


def login(u):
    c.post("/logout"); c.post("/login/dev/%d" % u)


def tpl(name):
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    f = glob.glob(os.path.join(engines.ENGINES_DIR, "templates", name + ".json"))
    if not f:
        pytest.skip("template %s not in this engine version" % name)
    return json.load(open(f[0], encoding="utf-8"))


def bom_of(name, n=1, qty=1):
    t = tpl(name)
    t["item"]["qty"] = qty
    p = engines.bom({"Encore-Dec-2026-901-%02d" % n: t}, "t/%s.xlsx" % name, client="Test")
    return bomcost.read(p)


# ---- rules ------------------------------------------------------------------------------------------------------------
def test_rates_and_rules():
    r = rates.table()
    assert r["board_sqft"] == 36 and rates.board_rate(25, r) == 50 and rates.board_rate(9, r) == 18             # pro rata to thickness
    assert r["making_sqft"] == 10 and r["metal_kg"] == 100
    assert bomcost.strip_sqft(1200, 600) == 8 and bomcost.strip_sqft(1500, 750) == 24       # 1500 x 750 -> 2400 x 900 = 8 x 3
    assert bomcost.strip_sqft(1350, 600) == 16 and bomcost.half_ft(0) == 0
    assert round(bomcost.pipe_kg_per_m(50, 25), 3) == 1.368 and round(bomcost.pipe_kg_per_m(25, 25), 3) == 0.897
    q = costing.quoted(1000, 0, 0, dict(margin_pct=10, discount_pct=50))
    assert q["total"] == 1650 and q["lowest"] == 1100                                          # margin, then the buffer on the price
    # the old placeholders are hidden, never deleted; estimates are marked
    with db.Session() as s:
        old = s.query(db.Rate).filter_by(key="plpb18").one()
        assert old.active is False
        assert s.query(db.Rate).filter_by(key="screw_pc").one().placeholder is True             # an estimate until confirmed
        assert s.query(db.Rate).filter_by(key="board_sqft").one().placeholder is False


def test_kushal_rate_set_is_never_overwritten():
    login(KUSHAL)
    with db.Session() as s:
        rid = s.query(db.Rate).filter_by(key="board_sqft").one().id
    c.post("/settings/rates/%d" % rid, data=dict(rate="40", group="Boards"))
    rates.seed()
    assert rates.table()["board_sqft"] == 40                                                   # the private list never overwrites it
    c.post("/settings/rates/%d" % rid, data=dict(rate="36", group="Boards"))


def test_rate_not_set_is_open():
    r = dict(rates.table()); r["metal_kg"] = 0
    x = bomcost.cost(bom_of("item_workstation_loop_leg", 5), 1, r)
    assert any(o.startswith("Rate not set: Metal frame") for o in x["opens"])


def test_zee_workstation():
    b = bom_of("item_workstation_loop_leg")
    x = bomcost.cost(b, 1)
    items = {l["item"]: l for l in x["lines"]}
    assert not x["opens"], x["opens"]
    top = next(l for l in x["lines"] if l["group"] == "Boards")
    assert round(top["amount"]) == 400 and "8 sq ft" in top["how"]                            # 25 mm top, 8 sq ft x 50
    assert items["Manufacturing, panel line"]["amount"] == 80
    assert any(l["group"] == "Metal" and 860 < l["amount"] < 900 for l in x["lines"])         # 8.8 kg of pipe
    assert any(l["group"] == "Screens" and l["amount"] == 300 for l in x["lines"])            # pin-up 900 x 300 = 3 sq ft
    assert all("powder" not in l["item"].lower() for l in x["lines"])                         # inside the rate per kg
    assert 1800 < x["each"] < 1900


def test_vertex_storage_whole_boards_over_quantity():
    one = bomcost.cost(bom_of("item_vertex_table_side_unit", 2), 1)
    ten = bomcost.cost(bom_of("item_vertex_table_side_unit", 2), 10)
    assert not one["opens"], one["opens"]
    carc = next(l for l in one["lines"] if l["item"].endswith("storage carcass"))
    assert "1 whole board" in carc["how"]
    assert ten["each"] < one["each"]                                                          # whole boards shared over 10 pieces
    assert any("part boards" in l["item"] for l in one["lines"])                              # drawer box and 8 mm bottom x 1.5


def test_zenith():
    x = bomcost.cost(bom_of("item_zenith_table_integrated_side_unit_50x25_leg", 3), 1)
    assert not x["opens"], x["opens"]
    assert x["each"] > 5000 and "shelf_pin_pc" in x["estimates"]


def test_axis_lists_what_is_open():
    x = bomcost.cost(bom_of("item_director_table_axis", 4), 1)
    assert any("choose veneer or laminate" in o for o in x["opens"])
    assert any("Cone" in o and "built-up" in o for o in x["opens"])


def test_unknown_items_are_open_not_skipped():
    b = dict(qty=1, shelves="Adjustable", cut=[dict(part="Top", made="HDHMR 18 mm - WHITE", L=600, W=600, n=1, b2=0, b08=0)],
             buy=[dict(item="Peak leg, complete (bought from vendor)", sold="by the piece", need=2, unit="per piece"),
                  dict(item="Shutter lock", sold="by the piece", need="=SUM(A1)", unit="per piece")])
    x = bomcost.cost(b, 1)
    assert x["each"] == 0 and len(x["opens"]) == 3
    assert bomcost.cost(dict(qty=1, cut=[], buy=[]), 1)["each"] == 0                          # empty BOM


# ---- the costing page -------------------------------------------------------------------------------------------------
def enquiry_with_drawing(template, typed=None, n=11):
    login(KUSHAL)
    wb = openpyxl.Workbook(); ws = wb.active
    ws.append(["S.No", "Description", "Unit", "Qty"]); ws.append(["1", "Workstation 1200 x 600", "Nos", 4]); ws.append(["2", "Cable tray", "m", 10])
    bio = io.BytesIO(); wb.save(bio)
    loc = c.post("/enquiries/new", data=dict(client="Auto cost client", kind="office"),
                 files=[("files", ("BOQ.xlsx", bio.getvalue(), "application/octet-stream"))], follow_redirects=False).headers["location"]
    c.post(loc + "/read")
    num = loc.rsplit("/", 1)[1]
    with db.Session() as s:
        e = s.query(db.Enquiry).filter_by(number=num).one()
        l1 = s.query(db.ReqLine).filter_by(enquiry_id=e.id, serial="1").one().id
        l2 = s.query(db.ReqLine).filter_by(enquiry_id=e.id, serial="2").one().id
    c.post("/enquiries/lines/%d/save" % l1, data=dict(tag="custom", qty="4"))
    c.post("/enquiries/lines/%d/save" % l2, data=dict(tag="trading", qty="10"))
    c.post("/enquiries/%s/confirm" % num)
    if typed is not None:
        c.post("/enquiries/lines/%d/cost" % l1, data=dict(cost=str(typed)))
    c.post("/enquiries/lines/%d/cost" % l2, data=dict(cost="500"))
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref=num).one()                                  # the project made on confirming
        ol = next((x for x in o.lines if x.source_line == "boq-%d" % l1), None)
        if ol is None:
            ol = db.OrderLine(order_id=o.id, no=9, name="Workstation", qty=4, source_line="boq-%d" % l1); s.add(ol); s.flush()
        sp = tpl(template)
        s.add(db.Revision(line_id=ol.id, number="Encore-Dec-2026-901-%02d" % n, rev="A", spec=sp, engine_version="test"))
        s.commit()
    return num, l1, l2


def test_cost_from_drawings_fills_and_keeps_typed():
    num, l1, l2 = enquiry_with_drawing("item_workstation_loop_leg", typed=3000)
    login(SALES)
    r = c.post("/enquiries/%s/costing/auto" % num, follow_redirects=False)
    assert "Typed%20costs%20kept" in r.headers["location"]
    with db.Session() as s:
        l = s.get(db.ReqLine, l1)
        assert l.cost == 3000 and l.cost_detail is None                                       # a typed cost stays
    c.post("/enquiries/%s/costing/auto" % num, data=dict(force="1"))
    with db.Session() as s:
        l = s.get(db.ReqLine, l1)
        assert l.cost_how.startswith("From drawing Encore-Dec-2026-901-11 Rev A") and l.cost_detail["lines"] and 1800 < l.cost < 1900
        assert s.get(db.ReqLine, l2).cost == 500                                             # a bought-out line is not touched
    page = c.get("/enquiries/%s/costing" % num).text
    assert "How it was counted" in page and "Lowest you can go" in page and "uses estimated rates" in page
    sh = costing.sheet(num)
    assert not sh["opens"]
    # typing a cost over an automatic one: the breakdown goes
    c.post("/enquiries/lines/%d/cost" % l1, data=dict(cost="4000"))
    with db.Session() as s:
        assert s.get(db.ReqLine, l1).cost_detail is None
    login(PROD)
    assert c.post("/enquiries/%s/costing/auto" % num, follow_redirects=False).status_code == 403


def test_open_items_stop_approval_and_approved_costing_kept():
    num, l1, l2 = enquiry_with_drawing("item_director_table_axis", n=12)
    c.post("/enquiries/%s/costing/auto" % num)
    sh = costing.sheet(num)
    assert any("choose veneer or laminate" in o for o in sh["opens"])
    r = c.post("/enquiries/%s/costing/approve" % num, follow_redirects=False)
    assert "Still%20open" in r.headers["location"]
    # a typed cost (Kushal decides the veneer) clears the drawing's opens; the approved costing keeps its numbers
    c.post("/enquiries/lines/%d/cost" % l1, data=dict(cost="30000"))
    assert "Costing%20approved" in c.post("/enquiries/%s/costing/approve" % num, follow_redirects=False).headers["location"]
    with db.Session() as s:
        e = s.query(db.Enquiry).filter_by(number=num).one()
        co = s.query(db.Costing).filter_by(enquiry_id=e.id).one()
        assert co.totals["factory"] == 30000 * 4 + 5000
    c.post("/enquiries/%s/costing/auto" % num)                                                # typed: kept, approval stands
    with db.Session() as s:
        assert s.get(db.ReqLine, l1).cost == 30000


def test_no_drawing_yet():
    login(KUSHAL)
    wb = openpyxl.Workbook(); ws = wb.active
    ws.append(["S.No", "Description", "Unit", "Qty"]); ws.append(["1", "Workstation", "Nos", 2])
    bio = io.BytesIO(); wb.save(bio)
    loc = c.post("/enquiries/new", data=dict(client="No drawing client", kind="office"),
                 files=[("files", ("BOQ.xlsx", bio.getvalue(), "application/octet-stream"))], follow_redirects=False).headers["location"]
    num = loc.rsplit("/", 1)[1]
    r = c.post("/enquiries/%s/costing/auto" % num, follow_redirects=False)
    assert "No%20drawn%20products" in r.headers["location"]
