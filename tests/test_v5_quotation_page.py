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
    assert "Deliver:" not in h and "Invoice:" not in h                                # no invoice address from Odoo: left out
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
    s = head()                                                                     # the summary page, its panel open
    assert "Summary</a>" not in s and '<details class="qdetails" open>' in s      # v5 UI trim: no Summary button
    assert '<details class="qdetails">' in head("/products")                       # folded on every other tab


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
    assert r.status_code == 200 and "Make a production set" in r.text               # v5 N23: the Production tab itself
    step("released"); assert now_step(head()) == "Production"
    step("completed"); assert now_step(head()) == "Done"


def test_f_empty_values():
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref=REF).one()
        o.delivery = []
        s.add(db.ClientAddress(client_id=o.client_id, odoo_id=9, kind="invoice", name="Accounts", text="Registered office, Gurugram"))
        s.commit()
    h = head()
    assert "Deliver:" not in h and "Registered office" not in h   # Kushal 8-Dec: no address on top
    from desk import quotepage
    from types import SimpleNamespace
    bare = SimpleNamespace(stage="", lines=[], delivery=None, client_id=None, steps=None)
    got = quotepage.head(bare)
    assert got["step"] == 0 and got["products"] == 0 and got["deliver"] == "" and set(got["locks"]) == {"payments", "production"}


# ---- part 2: Project details and actions ----------------------------------------------------------------------------------

def test_g_project_details_saved_and_logged():
    as_(1)
    r = c.post(A + "/details", data=dict(designer="", needed_by="2026-12-20", brief="Match the Unit-1 workstations", back=A + "/issue"),
               follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == A + "/issue"
    h = head("/files")
    assert 'value="2026-12-20"' in h and "Match the Unit-1 workstations</textarea>" in h
    with db.Session() as s:
        msgs = " ".join(m.text for m in s.query(db.Message).filter_by(order_id=oid()))
    assert "Needed by: 2026-12-20" in msgs and "Brief: Match the Unit-1" in msgs
    # nothing changed: nothing logged
    n = msgs.count("Project details changed")
    c.post(A + "/details", data=dict(designer="", needed_by="2026-12-20", brief="Match the Unit-1 workstations"))
    with db.Session() as s:
        assert " ".join(m.text for m in s.query(db.Message).filter_by(order_id=oid())).count("Project details changed") == n
    # empty values clear; a bad date or a designer not on the list is refused; an outside back address is ignored
    r = c.post(A + "/details", data=dict(designer="", needed_by="", brief="", back="https://evil.example/x"), follow_redirects=False)
    assert r.headers["location"] == A + "/products"
    assert c.post(A + "/details", data=dict(needed_by="20 Dec")).status_code == 400
    assert c.post(A + "/details", data=dict(designer="Somebody Else")).status_code == 400
    # folder number shown, never edited here
    h = head()
    assert "Server folder no." in h and 'name="folder' not in h


def test_h_details_rights_and_old_designer():
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref=REF).one()
        o.designer = "Left Company"; s.commit()                                    # old data: a designer no longer on the list
    h = head()
    assert "<option selected>Left Company</option>" in h
    assert c.post(A + "/details", data=dict(designer="Left Company", needed_by="", brief="")).status_code in (200, 303)
    with db.Session() as s:
        if not s.query(db.User).filter_by(email="prod.q@encoreprimefurniture.com").count():
            s.add(db.User(email="prod.q@encoreprimefurniture.com", name="Prod Q", role="production")); s.commit()
        pid = s.query(db.User).filter_by(email="prod.q@encoreprimefurniture.com").one().id
    as_(pid)
    assert c.post(A + "/details", data=dict(brief="x")).status_code == 403
    as_(designer())
    assert 'href="%s#archive">Archive' % A not in head()                           # Archive: administrators only
    as_(1)
    assert 'href="%s#archive">Archive' % A in head()


# ---- N18 step 1 (desk #202): one Product sub-tab ---------------------------------------------------------------------------

def test_i_product_subtab_opens_the_product_that_needs_work():
    as_(1); c.get(A)
    r = c.get(A + "/product", follow_redirects=False)                              # the sample has questions open: its details
    assert r.status_code == 303 and re.search(r"/orders/%s/specify/\d+$" % REF, r.headers["location"])
    for path in ("/specify/1", "/specify"):                                        # old addresses: same pages, under Product
        h = c.get(A + path).text.split('aria-label="Drawings"', 1)[1].split("</nav>", 1)[0]
        assert 'class="on" href="%s/product" aria-current="page">Product<' % A in h and "Fill in product details" not in h
    with db.Session() as s:                                                        # nothing left to answer: the first product
        for q in s.query(db.Question).join(db.OrderLine).filter(db.OrderLine.order_id == oid()):
            q.answer = q.answer or "x"
        s.commit()
    r = c.get(A + "/product", follow_redirects=False)
    assert r.status_code == 303 and re.search(r"/orders/%s/(view|specify)/[1-3]$" % REF, r.headers["location"])
    assert c.get("/orders/NO-SUCH-REF/product").status_code == 404                  # empty value: unknown quotation


def test_j_details_tab_beside_the_drawing():
    """N18 step 2: Chat | Details beside the drawing; Details is read only and says what the desk read from each line.
    Old data and empty values: a product with no description shows 'No description lines'."""
    from desk import quotepage
    from types import SimpleNamespace
    pd = quotepage.product_details(SimpleNamespace(name="Pedestal", qty=2.0, areas=[], read={}, questions=[], open_count=0))
    assert pd["lines"] == [] and pd["fields"] == [] and pd["areas"] == [] and pd["open"] == 0
    pd = quotepage.product_details(SimpleNamespace())                              # nothing at all: still a page
    assert pd["name"] == "" and pd["qty"] is None
    from desk.app import load
    l = next(x for x in load(REF).lines if x.no == 1)
    pd = quotepage.product_details(l)
    assert pd["name"] == l.name and all(x["status"] in ("Read", "Set aside", "Not understood") for x in pd["lines"])
