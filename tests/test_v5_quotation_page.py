"""v5 N11 (desk #194, mockup v5 "Quotation"): the quotation header on every quotation screen.
Covers: the 7-step bar per stage (old data with no steps, issued, sent, approved, in production, completed, no products);
Order and payments / Production locked until their step with the reason; Start early by an administrator only, with a
reason that is kept; every old address still opens under its new tab; a drawing with an AI change waiting (stays on Draw);
an approved / locked quotation; empty values (no delivery address, no invoice address, empty reason, unknown step)."""
import os, sys, re, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from fastapi.testclient import TestClient
from desk.app import app
from desk import db

REF = "Q-2026-10-444"
A = "/orders/" + REF
c = TestClient(app)


def as_(uid):
    c.post("/logout"); c.post("/login/dev/%d" % uid)


def head(path=""):
    h = c.get(A + path).text
    return h.split('aria-label="This order"', 1)[1].split("<style>", 1)[0]


def now_step(h):
    m = re.search(r'aria-current="step"><span class="dot">\d+</span>([^<]+)</li>', h)
    return m.group(1) if m else ""


def oid():
    with db.Session() as s:
        return s.query(db.Order).filter_by(source_ref=REF).one().id


def step(kind, note="test"):
    with db.Session() as s:
        s.add(db.Step(order_id=oid(), kind=kind, note=note, by="test")); s.commit()


def designer():
    with db.Session() as s:
        if not s.query(db.User).filter_by(email="design.q@encoreprimefurniture.com").count():
            s.add(db.User(email="design.q@encoreprimefurniture.com", name="Des Q", role="drawing")); s.commit()
        return s.query(db.User).filter_by(email="design.q@encoreprimefurniture.com").one().id


def test_a_old_data_draw_step_and_locks():
    as_(1); c.get(A)
    h = head()
    assert now_step(h) == "Draw"                                                   # old data: no steps -> Draw
    assert 'href="/clients">Clients</a>' in h and re.search(r'href="/clients/\d+"', h)  # Clients › client › quotation
    assert "Deliver:" in h and "Invoice:" not in h                                 # no invoice address from Odoo: left out
    for k in ("payments", "production"):
        assert re.search(r'class="tab\s+lock" href="%s/%s"' % (A, k), h), k
    p = c.get(A + "/payments").text
    assert "Not open yet" in p and "when the client approves every drawing" in p and "Start early (admin)" in p
    assert "Production opens when" in c.get(A + "/production").text


def test_b_every_old_address_opens_under_its_tab():
    for path, tab in (("/files", "Files"), ("/products", "Drawings"), ("/specify", "Drawings"), ("/issue", "Drawings"),
                      ("/changes", "Drawings"), ("/work", "Client approval")):
        r = c.get(A + path)
        assert r.status_code == 200, path
        h = r.text.split('aria-label="This order"', 1)[1].split("<style>", 1)[0]
        assert re.search(r'class="tab on\s*"[^>]*aria-current="page">%s' % tab, h), (path, tab)
    d = head("/issue")
    assert 'class="on" href="%s/issue" aria-current="page">Send to client<' % A in d
    s = head()                                                                     # the summary = Project details and actions
    assert 'class="btn sm primary" href="%s" aria-current="page">Project details and actions' % A in s


def test_c_ai_change_waiting_stays_on_draw():
    with db.Session() as s:
        l = s.query(db.OrderLine).filter_by(order_id=oid()).order_by(db.OrderLine.no).first()
        s.add(db.AiTurn(line_id=l.id, typed="two shelves", kind="change", said="Two shelves", values={"model.shelves": 2}, status="trial"))
        s.commit()
    assert now_step(head()) == "Draw"


def test_d_start_early_admin_only_with_reason():
    as_(designer())
    p = c.get(A + "/payments").text
    assert "Not open yet" in p and "Start early (admin)" not in p
    assert c.post(A + "/start-early", data=dict(which="payments", reason="PO later")).status_code == 403
    as_(1)
    assert c.post(A + "/start-early", data=dict(which="payments", reason="  ")).status_code == 400
    assert c.post(A + "/start-early", data=dict(which="nope", reason="x")).status_code == 400
    r = c.post(A + "/start-early", data=dict(which="payments", reason="Client asked to start before the PO"), follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith("/payments")
    p = c.get(A + "/payments").text
    assert "Not open yet" not in p and "Started early by" in p and "Client asked to start before the PO" in p
    assert re.search(r'class="tab\s+" href="%s/payments"' % A, head())            # no longer locked
    assert "Production opens when" in c.get(A + "/production").text                # the other one stays locked
    with db.Session() as s:
        assert any("started early" in m.text and "before the PO" in m.text for m in s.query(db.Message).filter_by(order_id=oid()))
    from desk.app import load
    assert load(REF).stage == "drawing"                                            # the stage itself does not move


def test_e_steps_per_stage_and_approved_locked():
    step("issued"); assert now_step(head()) == "Send to client"
    step("sent"); assert now_step(head()) == "Client approval"
    step("approved"); h = head()
    assert now_step(h) == "Order and payments" and "(locked)" not in h             # approved: both open
    r = c.get(A + "/production", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == A + "#sets"           # today's production sets until N23
    step("released"); assert now_step(head()) == "Production"
    step("completed"); assert now_step(head()) == "Done"


def test_f_empty_values():
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref=REF).one()
        o.delivery = []
        s.add(db.ClientAddress(client_id=o.client_id, odoo_id=9, kind="invoice", name="Accounts", text="Registered office, Gurugram"))
        s.commit()
    h = head()
    assert "Deliver:</span> —" in h and "Invoice:</span> Registered office, Gurugram" in h
    from desk import quotepage
    from types import SimpleNamespace
    bare = SimpleNamespace(stage="", lines=[], delivery=None, client_id=None, steps=None)
    got = quotepage.head(bare)
    assert got["step"] == 0 and got["products"] == 0 and got["deliver"] == "" and set(got["locks"]) == {"payments", "production"}
