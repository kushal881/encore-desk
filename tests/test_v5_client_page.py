"""v5 N10 part 1 (desk #191): one page per client, opened from Clients: Quotations (search, stage chips, 25 a page), Details,
Contacts (with the portal access they have today), Addresses. Read only; nothing is written to Odoo.
Covers: old data (the sample order's client, made on the desk before any Odoo sync); a quotation with an AI change waiting
(In design) and an approved one (Waiting order); contacts with Can approve / View only / No access from existing quotations,
removed contacts hidden; empty values (no GSTIN, no contacts, no addresses, unknown tab or chip, pages out of range);
production staff kept out; an unknown client."""
import os, sys, re, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from fastapi.testclient import TestClient
from desk.app import app
from desk import db

REF = "Q-2026-10-444"
c = TestClient(app)


def as_(uid):
    c.post("/logout"); c.post("/login/dev/%d" % uid)


def setup():
    as_(1); c.get("/orders/" + REF)
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref=REF).one()
        return o.client_id, o.id


def test_old_data_and_empty_values():
    cid, _ = setup()
    v = c.get("/clients/%d" % cid).text
    assert REF in v and "made on the desk from a quotation" in v and "In design" in v      # old data: never synced
    d = c.get("/clients/%d?tab=Details" % cid).text
    assert "Read from Odoo" in d and "Not yet" in d and ">—<" in d                         # no GSTIN, phone, email
    assert "No contacts from Odoo yet." in c.get("/clients/%d?tab=Contacts" % cid).text
    assert "No addresses from Odoo yet." in c.get("/clients/%d?tab=Addresses" % cid).text
    for bad in ("?tab=Nope", "?f=nope", "?page=-3", "?page=99", "?q="):
        assert c.get("/clients/%d%s" % (cid, bad)).status_code == 200
    assert c.get("/clients/99999").status_code == 404
    assert 'href="/clients/%d"' % cid in c.get("/clients").text                            # opened from Clients


def test_quotations_contacts_addresses():
    cid, oid = setup()
    with db.Session() as s:
        cl = s.get(db.Client, cid)
        cl.odoo_id, cl.gst, cl.synced_at = 77, "06AAACA1234B1Z9", db.now()
        s.add_all([db.ClientContact(client_id=cid, odoo_id=1, name="Mr Singh", job="Purchase manager", email="singh@achievers.in", mobile="+91 98100 11111"),
                   db.ClientContact(client_id=cid, odoo_id=2, name="Ms View", job="Admin", email="view@achievers.in", phone="0124 400"),
                   db.ClientContact(client_id=cid, odoo_id=3, name="Mr None", email=""),
                   db.ClientContact(client_id=cid, odoo_id=4, name="Mr Gone", email="gone@achievers.in", removed_at=db.now()),
                   db.ClientAddress(client_id=cid, odoo_id=5, kind="delivery", name="Plant 2", text="Plot 69-70, Sector 15, IMT Bawal"),
                   db.ClientAddress(client_id=cid, odoo_id=6, kind="invoice", name="Accounts", text="Registered office, Gurugram"),
                   db.PortalAccess(order_id=oid, email="Singh@Achievers.in", name="Mr Singh", can_approve=True),
                   db.PortalAccess(order_id=oid, email="view@achievers.in", name="Ms View", can_approve=False)])
        # an AI change waiting: still In design
        l1 = s.query(db.OrderLine).filter_by(order_id=oid, no=1).one()
        s.add(db.AiTurn(line_id=l1.id, typed="2 shelves", kind="change", said="Shelves 2", status="trial", values={}, by="Anchal"))
        # more quotations for paging: 30, two of them approved
        for i in range(30):
            o = db.Order(client_id=cid, source="sample", source_ref="Q-TEST-%03d" % i, delivery=["Site %d, IMT Manesar" % i])
            s.add(o); s.flush()
            if i < 2:
                s.add(db.Step(order_id=o.id, kind="approved", by="Kushal"))
        s.commit()
    v = c.get("/clients/%d" % cid).text
    assert "GSTIN 06AAACA1234B1Z9" in v and "kept in step with Odoo" in v and "31 quotations" in v
    assert "Page 1 of 2" in v and "Waiting order 2" in v and "In design 29" in v
    w = c.get("/clients/%d?f=waiting" % cid).text
    assert "Q-TEST-000" in w and "Q-TEST-001" in w and "Q-TEST-005" not in w and REF not in w
    assert "Q-TEST-007" in c.get("/clients/%d?q=site 7," % cid).text
    ct = c.get("/clients/%d?tab=Contacts" % cid).text
    row = lambda name: re.search(r"<tr><td>%s</td>.*?</tr>" % name, ct, re.S).group(0)
    assert "Can approve" in row("Mr Singh") and REF in row("Mr Singh") and "+91 98100 11111" in row("Mr Singh")
    assert "View only" in row("Ms View") and "No access" in row("Mr None")
    assert "Mr Gone" not in ct                                                             # removed in Odoo: hidden
    ad = c.get("/clients/%d?tab=Addresses" % cid).text
    assert "Plant 2" in ad and "Delivery" in ad and "Invoice" in ad
    assert 'method="post"' not in v.split('<div class="page">', 1)[1]                    # read only


def test_production_kept_out():
    cid, _ = setup()
    with db.Session() as s:
        if not s.query(db.User).filter_by(email="prod.client@encoreprimefurniture.com").count():
            s.add(db.User(email="prod.client@encoreprimefurniture.com", name="Prod C", role="production")); s.commit()
        pid = s.query(db.User).filter_by(email="prod.client@encoreprimefurniture.com").one().id
    as_(pid)
    assert c.get("/clients/%d" % cid, follow_redirects=False).status_code in (303, 403)
    as_(1)
