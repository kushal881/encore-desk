"""v6 N9 (#265): costing rules and the sample ZEE workstation calculator."""
import os, sys, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from fastapi.testclient import TestClient
from desk.app import app
from desk import db, costing, rates

c = TestClient(app)


def test_quoted_rule():
    r = dict(margin_pct=30, discount_pct=20)
    q = costing.quoted(100000, 3500, 4200, r)
    # Kushal 10-Dec-2026: x 1.3 margin, then x 1.2 negotiation buffer on the price; lowest = quoted / 1.2
    assert q == dict(factory=100000, margin=30000, discount=26000, site=7700, total=163700, lowest=137700)


def test_boards_for_the_whole_order():
    one = costing.sheets(1200 * 600, "plpb25")
    assert one == 1 and costing.sheets(1200 * 600 * 12, "plpb25") < 12 * one          # nested together, not per product
    assert costing.sheets(0, "plpb25") == 0


def test_workstation_calculator_uses_rates():
    a = costing.workstation(8)
    assert a["total"] > a["factory"] > 0 and a["per_seat"] * 8 >= a["total"] - 8
    assert costing.workstation(8, screen="none")["factory"] < a["factory"]
    assert costing.workstation(8, pedestal=False)["factory"] < a["factory"]
    with db.Session() as s:
        r = s.query(db.Rate).filter_by(key="plpb25").one(); r.rate *= 2; s.commit()
    assert costing.workstation(8)["factory"] > a["factory"]                             # rate change flows into the costing
    assert costing.workstation(0)["seats"] == 1                                       # empty or zero seats: one seat


def test_page():
    c.post("/login/dev/1")
    p = c.get("/costing/workstation?seats=24&width=1050&layout=linear&screen=glass").text
    assert "ZEE workstation calculator" in p and "Per seat" in p and "placeholder rates in use" in p and "boards for the whole order" in p
    assert c.get("/costing/workstation?seats=-5").status_code == 200
    assert "/costing/workstation" in c.get("/settings/rates").text
