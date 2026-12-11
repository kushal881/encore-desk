"""v6 N8 (#264) Rates master and N11 (#267) job types and their steps."""
import os, sys, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
os.environ["DESK_USERS"] = "kushal@encoreprimefurniture.com|Kushal Singhal|admin;sales@encoreprimefurniture.com|Sales One|sales"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from fastapi.testclient import TestClient
from desk.app import app
from desk import db, rates, enquiry

c = TestClient(app)


def test_rates_seed_change_history():
    c.post("/login/dev/1")
    page = c.get("/settings/rates").text
    assert "Prelaminated particle board 18 mm" in page and "PLPB 18 mm, 2440" not in page   # #299: old placeholders hidden
    t = rates.table()
    assert t["margin_pct"] == 30 and t["discount_pct"] == 20
    rates.seed()                                                            # seeding again never doubles or changes
    with db.Session() as s:
        n = s.query(db.Rate).count()
        r = s.query(db.Rate).filter_by(key="margin_pct").one()
        rid = r.id
    assert n == len(rates.DEFAULTS) + len(rates.KUSHAL)
    c.post("/settings/rates/%d" % rid, data=dict(rate="3,5", group="Margin"))
    with db.Session() as s:
        r = s.get(db.Rate, rid)
        assert r.rate == 35 and not r.placeholder and r.changed_by == "Kushal Singhal"
        assert s.query(db.RateChange).filter_by(rate_id=rid).one().old == 30
    assert "30 → 35" in c.get("/settings/rates?group=Margin&hist=%d" % rid).text
    r = c.post("/settings/rates/%d" % rid, data=dict(rate="abc", group="Boards"), follow_redirects=False)
    assert "number" in r.headers["location"]
    with db.Session() as s:
        m = s.query(db.Rate).filter_by(key="margin_pct").one().id
    r = c.post("/settings/rates/%d" % m, data=dict(rate="130", group="Margin"), follow_redirects=False)
    assert "above%20100" in r.headers["location"]
    assert c.get("/settings").text.count("/settings/rates") == 1


def test_only_admin_changes_rates():
    c.post("/logout"); c.post("/login/dev/2")
    page = c.get("/settings/rates").text
    assert "Prelaminated particle board 18 mm" in page and 'name="rate"' not in page
    with db.Session() as s:
        rid = s.query(db.Rate).first().id
    assert c.post("/settings/rates/%d" % rid, data=dict(rate="1")).status_code == 403


def test_job_type_steps():
    E = lambda kind, status: db.Enquiry(kind=kind, status=status, number="x", client_name="x")
    names = lambda e, f=True: [n for n, _ in enquiry.steps(e, f)]
    now = lambda e: [n for n, st in enquiry.steps(e) if st == "now"][0]
    assert names(E("office", "new")) == ["Files", "BOQ", "Layout", "Drawings", "Costing", "Quotation", "Sent"]
    assert "Layout" not in names(E("boq", "new")) and "Drawings" not in names(E("trading", "new"))
    assert now(E("office", "confirmed")) == "Layout" and now(E("boq", "confirmed")) == "Drawings"
    assert now(E("trading", "confirmed")) == "Costing" and now(E("oem", "list")) == "BOQ"
    assert now(E("office", "quoted")) == "Sent" and now(E("custom", "costed")) == "Quotation"
    assert now(E("office", "unknown-old-status")) == "Files"                 # old data: an unknown status starts at Files


def test_change_type_until_confirmed():
    c.post("/logout"); c.post("/login/dev/1")
    loc = c.post("/enquiries/new", data=dict(client="Type client", kind="office"), follow_redirects=False).headers["location"]
    n = loc.rsplit("/", 1)[1]
    c.post(loc + "/kind", data=dict(kind="trading"))
    page = c.get(loc).text
    assert "Drawings" not in page.split('aria-label="Steps"')[1].split("</ol>")[0]
    with db.Session() as s:
        e = s.query(db.Enquiry).filter_by(number=n).one(); e.status = "confirmed"; s.commit()
    c.post(loc + "/kind", data=dict(kind="office"))
    with db.Session() as s:
        assert s.query(db.Enquiry).filter_by(number=n).one().kind == "trading"   # locked after the BOQ is confirmed
