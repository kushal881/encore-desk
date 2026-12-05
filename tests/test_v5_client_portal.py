"""v5 N10 part 2 (desk #191, Kushal 4-Dec-2026): portal access per contact on the client page applies to every quotation of
the client, now and later; emails are never edited on the desk (Odoo stays read only).
Covers: Can approve / View only / No access across all quotations, logged in each quotation's history; No access keeps the
automatic Odoo addition from adding the person back; a quotation opened later picks the setting up; a quotation with an AI
change waiting and an approved (locked) one get the access without their drawings changing; old data (contacts never set keep
their per-quotation access); empty values (no email, empty or unknown choice, unknown contact); production kept out."""
import os, sys, re, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from fastapi.testclient import TestClient
from desk.app import app
from desk import db, issuing

REF, LATER = "Q-2026-10-444", "SAMPLE-REPEAT-1"
c = TestClient(app)


def as_(uid):
    c.post("/logout"); c.post("/login/dev/%d" % uid)


def setup_client():
    """The sample client with two contacts, an old per-quotation access row, a quotation with an AI change waiting (REF) and
    an approved, locked one (Q-LOCKED)."""
    as_(1); c.get("/orders/" + REF)
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref=REF).one()
        cid, oid = o.client_id, o.id
        if not s.query(db.ClientContact).filter_by(client_id=cid).count():
            s.add_all([db.ClientContact(client_id=cid, odoo_id=11, name="Mr Singh", email="Singh@Achievers.in"),
                       db.ClientContact(client_id=cid, odoo_id=12, name="Ms Old", email="old@achievers.in"),
                       db.ClientContact(client_id=cid, odoo_id=13, name="Mr NoMail", email="")])
            s.add(db.PortalAccess(order_id=oid, email="old@achievers.in", name="Ms Old", can_approve=False))   # old data
            l1 = s.query(db.OrderLine).filter_by(order_id=oid, no=1).one()
            s.add(db.AiTurn(line_id=l1.id, typed="2 shelves", kind="change", said="Shelves 2", status="trial", values={}, by="Anchal"))
            lk = db.Order(client_id=cid, source="sample", source_ref="Q-LOCKED", delivery=["Plant 3"])
            s.add(lk); s.flush()
            s.add(db.Step(order_id=lk.id, kind="approved", by="Kushal"))
            s.add(db.Order(client_id=cid, source="sample", source_ref="Q-GONE", archived_at=db.now()))     # archived: left alone
        s.commit()
        ids = {x.name: x.id for x in s.query(db.ClientContact).filter_by(client_id=cid)}
    return cid, ids


def access(ref):
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref=ref).one()
        return {a.email: a.can_approve for a in s.query(db.PortalAccess).filter_by(order_id=o.id)}


def history(ref):
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref=ref).one()
        return " ".join(m.text for m in s.query(db.Message).filter_by(order_id=o.id))


def save(cid, xid, can):
    return c.post("/clients/%d/contacts/%d/portal" % (cid, xid), data=dict(can=can), follow_redirects=False)


def test_all_quotations_and_logged():
    cid, ids = setup_client()
    r = save(cid, ids["Mr Singh"], "approve")
    assert r.status_code == 303 and "tab=Contacts" in r.headers["location"]
    for ref in (REF, "Q-LOCKED"):                       # AI change waiting, and approved/locked: both get it
        assert access(ref).get("singh@achievers.in") is True
        assert "Portal access given for singh@achievers.in (can approve)" in history(ref)
    assert "singh@achievers.in" not in access("Q-GONE")  # archived quotation untouched
    save(cid, ids["Mr Singh"], "view")
    assert access(REF)["singh@achievers.in"] is False
    assert "Portal access changed for singh@achievers.in (view and comment)" in history(REF)
    ct = c.get("/clients/%d?tab=Contacts&saved=View+only+saved" % cid).text
    row = re.search(r"<tr><td>Mr Singh</td>.*?</tr>", ct, re.S).group(0)
    assert '<option value="view" selected' in row and "All quotations" in row and "View only saved" in ct
    # drawings are not touched: the AI change still waits, the locked quotation keeps its approval
    with db.Session() as s:
        assert s.query(db.AiTurn).filter_by(status="trial").count() == 1
    # saving the same again changes nothing and logs nothing
    n = history(REF).count("singh@achievers.in")
    save(cid, ids["Mr Singh"], "view")
    assert history(REF).count("singh@achievers.in") == n


def test_no_access_everywhere_and_odoo_does_not_add_back():
    cid, ids = setup_client()
    save(cid, ids["Mr Singh"], "approve")
    save(cid, ids["Mr Singh"], "none")
    for ref in (REF, "Q-LOCKED"):
        assert "singh@achievers.in" not in access(ref)
        assert "Portal access removed for singh@achievers.in" in history(ref)
    with db.Session() as s:
        oid = s.query(db.Order).filter_by(source_ref=REF).one().id
    assert issuing.from_source(oid, [dict(email="SINGH@achievers.in", name="Mr Singh"), dict(email="new@achievers.in", name="New")]) == ["new@achievers.in"]
    assert "singh@achievers.in" not in access(REF) and access(REF)["new@achievers.in"] is True


def test_quotation_opened_later_gets_it():
    cid, ids = setup_client()
    save(cid, ids["Mr Singh"], "approve")
    save(cid, ids["Ms Old"], "view")
    c.get("/orders/" + LATER)                           # first opened now: same client
    got = access(LATER)
    assert got.get("singh@achievers.in") is True and got.get("old@achievers.in") is False
    assert "as set on the client page" in history(LATER)


def test_old_data_and_empty_values():
    cid, ids = setup_client()
    # old data: Ms Old was never set on the client page: her per-quotation row stays as it is, shown as "some quotations"
    with db.Session() as s:
        s.query(db.ClientContact).filter_by(id=ids["Ms Old"]).update(dict(portal=""))
        s.commit()
    ct = c.get("/clients/%d?tab=Contacts" % cid).text
    row = re.search(r"<tr><td>Ms Old</td>.*?</tr>", ct, re.S).group(0)
    assert "(some quotations)" in row and "View only" in row
    # no email: no choice, told to add it in Odoo, refused if posted anyway
    row = re.search(r"<tr><td>Mr NoMail</td>.*?</tr>", ct, re.S).group(0)
    assert "Add an email in Odoo first" in row and "<select" not in row
    r = save(cid, ids["Mr NoMail"], "approve")
    assert r.status_code == 400 and "Odoo" in r.text
    for bad in ("", "admin", "APPROVE"):
        assert save(cid, ids["Mr Singh"], bad).status_code == 400
    assert save(cid, 99999, "view").status_code == 404
    assert save(99999, ids["Mr Singh"], "view").status_code == 404
    # emails are never edited here
    assert "pencil" not in ct and 'name="email"' not in ct


def test_production_kept_out():
    cid, ids = setup_client()
    with db.Session() as s:
        if not s.query(db.User).filter_by(email="prod.portal@encoreprimefurniture.com").count():
            s.add(db.User(email="prod.portal@encoreprimefurniture.com", name="Prod P", role="production")); s.commit()
        pid = s.query(db.User).filter_by(email="prod.portal@encoreprimefurniture.com").one().id
    as_(pid)
    assert save(cid, ids["Mr Singh"], "approve").status_code == 403
    as_(1)
