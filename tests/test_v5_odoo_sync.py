"""v5 N08 (desk #182): Odoo clients, contacts and addresses copied to the desk, read only.
Against a stand-in Odoo (both interfaces): first sync; an old desk client (made from a quotation, by name) matched and kept;
a change in Odoo picked up; a contact archived and an address deleted in Odoo marked removed, never deleted; empty values
(no GST, no email, a company without an address, an Odoo without the mobile field); Odoo unreachable (plain message, nothing
changed); Sync now on Settings (administrators only); nothing written to Odoo; a quotation with an AI change waiting and an
approved drawing are untouched."""
import os, sys, json, copy, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
for k in ("ODOO_URL", "ODOO_KEY"):
    os.environ.pop(k, None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import httpx, pytest
from fastapi.testclient import TestClient
from desk.app import app
from desk import db, odoosync
from desk.sources.odoo import OdooSource

c = TestClient(app)
WRITES = []
BASE = {
    "sale.order": [dict(id=1, name="Q-2026-12-700", partner_id=[11, "Blue Sky Ltd, Ms Rao"], state="sale"),
                   dict(id=2, name="Q-2026-12-701", partner_id=[20, "Kayens Industries"], state="draft"),
                   dict(id=3, name="Q-2026-12-702", partner_id=[30, "Gone Ltd"], state="cancel")],
    "res.partner": [
        dict(id=10, name="Blue Sky Ltd", type="contact", is_company=True, vat="06ABCDE1234F1Z5", phone="+91 124 400 0000", email="info@bluesky.in",
             street="Plot 9, Sector 18", street2="", city="Gurugram", zip="122015", state_id=[12, "Haryana (IN)"], active=True, parent_id=False, commercial_partner_id=[10, "Blue Sky Ltd"]),
        dict(id=11, name="Ms Rao", type="contact", function="Purchase manager", email="rao@bluesky.in", phone=False, mobile="+91 98100 00000",
             active=True, parent_id=[10, "x"], commercial_partner_id=[10, "x"]),
        dict(id=12, name="Mr Das", type="contact", function="Admin", email=False, phone=False, mobile=False, active=True, parent_id=[10, "x"], commercial_partner_id=[10, "x"]),
        dict(id=13, name="Unit-2", type="delivery", street="Plot 69-70, Sector 15", city="IMT Bawal", zip="123501", state_id=[12, "Haryana (IN)"],
             active=True, parent_id=[10, "x"], commercial_partner_id=[10, "x"]),
        dict(id=14, name="Accounts", type="invoice", street="Registered office", city="Gurugram", active=True, parent_id=[10, "x"], commercial_partner_id=[10, "x"]),
        # empty values: no GST, no phone, no email, no address on the company
        dict(id=20, name="Kayens Industries", type="contact", is_company=True, vat=False, phone=False, email=False, street=False, city=False,
             active=True, parent_id=False, commercial_partner_id=[20, "Kayens Industries"]),
        dict(id=30, name="Gone Ltd", type="contact", is_company=True, active=True, parent_id=False, commercial_partner_id=[30, "Gone Ltd"]),
    ],
}
DATA = copy.deepcopy(BASE)
STATE = {"down": False, "mobile": True}


def _val(v):
    return v[0] if isinstance(v, (list, tuple)) and v and isinstance(v[0], int) else v


def run(model, method, kw):
    if method not in ("search_read", "read", "search_count"):
        WRITES.append((model, method)); return True
    rows = DATA[model]
    if method == "search_count":
        return len(rows)
    if method == "read":
        return [{k: r.get(k, False) for k in ["id"] + kw["fields"]} for r in rows if r["id"] in kw["ids"]]
    if "mobile" in kw.get("fields", []) and not STATE["mobile"]:
        raise ValueError("Invalid field 'mobile' on model 'res.partner'")
    out = []
    for r in rows:
        ok = True
        for f, op, v in kw.get("domain") or []:
            x = _val(r.get(f, True if f == "active" else False))
            ok = ok and (x == v if op == "=" else x != v if op == "!=" else x in v)
        if ok:
            out.append({k: r.get(k, False) for k in ["id"] + kw["fields"]})
    return out


def stand_in(json2):
    def h(req):
        if STATE["down"]:
            raise httpx.ConnectError("no route to host")
        body = json.loads(req.content or b"{}")
        if req.url.path.startswith("/json/2/"):
            if not json2:
                return httpx.Response(404)
            _, _, _, model, method = req.url.path.split("/")
            try:
                return httpx.Response(200, json=run(model, method, body))
            except ValueError as e:
                return httpx.Response(422, text=str(e))
        p = body["params"]
        if p["service"] == "common":
            return httpx.Response(200, json={"result": 9})
        _, _, _, model, method, args, kw = p["args"]
        if args:
            kw = dict(kw, ids=args[0])
        try:
            return httpx.Response(200, json={"result": run(model, method, kw)})
        except ValueError as e:
            return httpx.Response(200, json={"error": {"message": str(e)}})
    return httpx.Client(transport=httpx.MockTransport(h))


def contacts(cid, live=True):
    with db.Session() as s:
        q = s.query(db.ClientContact).filter_by(client_id=cid)
        return sorted((x.name, x.job, x.email, x.mobile, x.removed_at is None) for x in q if not live or x.removed_at is None)


def addresses(cid):
    with db.Session() as s:
        return sorted((x.kind, x.name, x.text, x.removed_at is None) for x in s.query(db.ClientAddress).filter_by(client_id=cid))


@pytest.mark.parametrize("json2", [True, False])
def test_sync(json2):
    global DATA
    DATA = copy.deepcopy(BASE); STATE.update(down=False, mobile=True); WRITES.clear()
    for t in (db.ClientContact, db.ClientAddress, db.SyncRun):
        with db.Session() as s:
            s.query(t).delete(); s.commit()
    with db.Session() as s:
        for x in s.query(db.Client):
            x.odoo_id = None
        # old data: a desk client made earlier from a quotation, by name, with its folder number
        old = s.query(db.Client).filter_by(name="Blue Sky Ltd").first() or db.Client(name="Blue Sky Ltd", contact="Ms Rao", folder_no="7")
        s.add(old); s.commit(); old_id = old.id
    src = OdooSource("encore.odoo.com", "encore", "kushal@example.com", "good", client=stand_in(json2))

    r = odoosync.sync(src, by="Kushal")
    assert r.ok and r.text.startswith("2 clients, 2 contacts, 3 addresses read from Odoo"), r.text
    assert (json2 is False) or "1 new on the desk" in r.text           # second run: Kayens is already on the desk, matched by name
    with db.Session() as s:
        blue = s.get(db.Client, old_id)
        assert (blue.odoo_id, blue.folder_no, blue.contact, blue.gst, blue.email) == (10, "7", "Ms Rao", "06ABCDE1234F1Z5", "info@bluesky.in")
        ach = s.query(db.Client).filter_by(odoo_id=20).one()
        assert (ach.name, ach.gst, ach.phone, ach.email) == ("Kayens Industries", "", "", "")       # empty values stay empty
        assert s.query(db.Client).filter_by(odoo_id=30).count() == 0                             # only a cancelled quotation
        ach_id = ach.id
    assert contacts(old_id) == [("Mr Das", "Admin", "", "", True), ("Ms Rao", "Purchase manager", "rao@bluesky.in", "+91 98100 00000", True)]
    assert addresses(old_id) == [("delivery", "Unit-2", "Plot 69-70, Sector 15, IMT Bawal, 123501, Haryana", True),
                                 ("invoice", "Accounts", "Registered office, Gurugram", True),
                                 ("main", "Blue Sky Ltd", "Plot 9, Sector 18, Gurugram, 122015, Haryana", True)]
    assert contacts(ach_id) == [] and addresses(ach_id) == []                                    # no address entered: none made

    # the same again: nothing changes
    assert "no changes" in odoosync.sync(src).text

    # changes in Odoo: a new job title, Mr Das archived, the invoice address deleted, a new contact
    p = {x["id"]: x for x in DATA["res.partner"]}
    p[11]["function"] = "Head of purchase"; p[12]["active"] = False
    DATA["res.partner"].remove(p[14])
    DATA["res.partner"].append(dict(id=15, name="Ms Iyer", type="contact", function="Architect", email="iyer@studio.in", active=True, parent_id=[10, "x"], commercial_partner_id=[10, "x"]))
    r = odoosync.sync(src)
    assert r.ok and "removed in Odoo" in r.text
    assert contacts(old_id) == [("Ms Iyer", "Architect", "iyer@studio.in", "", True), ("Ms Rao", "Head of purchase", "rao@bluesky.in", "+91 98100 00000", True)]
    assert ("Mr Das", "Admin", "", "", False) in contacts(old_id, live=False)                  # kept, marked removed
    assert ("invoice", "Accounts", "Registered office, Gurugram", False) in addresses(old_id)

    # restored in Odoo: back on the list
    p[12]["active"] = True
    odoosync.sync(src)
    assert ("Mr Das", "Admin", "", "", True) in contacts(old_id, live=False)

    # an Odoo without the mobile field still syncs
    STATE["mobile"] = False
    assert odoosync.sync(src).ok
    STATE["mobile"] = True

    # Odoo unreachable: said plainly, nothing changed
    before = contacts(old_id), addresses(old_id)
    STATE["down"] = True
    r = odoosync.sync(src)
    assert not r.ok and "Odoo could not be read" in r.text and "Nothing on the desk was changed" in r.text
    assert (contacts(old_id), addresses(old_id)) == before
    STATE["down"] = False

    assert WRITES == []                                                                        # never writes to Odoo


def test_settings_sync_now_and_ai_waiting_and_approved_untouched(monkeypatch):
    c.post("/login/dev/1"); c.get("/orders/Q-2026-10-444")
    with db.Session() as s:                                                 # an AI change waiting + an approved drawing
        o = s.query(db.Order).filter_by(source_ref="Q-2026-10-444").one()
        ls = {l.no: l for l in s.query(db.OrderLine).filter_by(order_id=o.id)}
        t = db.AiTurn(line_id=ls[2].id, shown="", typed="2 shelves", kind="change", said="Shelves 2", status="trial", values={"model.shelves": 2}, by="Anchal")
        r = db.Revision(line_id=ls[1].id, number="Encore-Dec-2026-98-01", rev="A", engine_version="v64", spec={}, files={}, issued_by="Kushal")
        s.add_all([t, r]); s.flush()
        s.add(db.Approval(order_id=o.id, revision_id=r.id, outcome="approved", name="Mr Singh", how="email", by="Kushal")); s.commit()
        tid, client_id = t.id, o.client_id
    page = c.get("/settings").text
    assert "Clients, contacts and addresses" in page and "Sync now" in page
    # this server has no Odoo set up: Sync now says so plainly
    assert c.post("/settings/odoo-sync", follow_redirects=False).status_code == 303
    assert "Odoo is not set up on this server" in c.get("/settings").text
    # with Odoo: the result shows
    global DATA
    DATA = copy.deepcopy(BASE); STATE.update(down=False, mobile=True)
    src = OdooSource("encore.odoo.com", "encore", "kushal@example.com", "good", client=stand_in(True))
    monkeypatch.setattr(odoosync, "ODOO", src)
    c.post("/settings/odoo-sync")
    v = c.get("/settings").text
    assert "by Dev" in v or "clients," in v
    assert "read from Odoo" in v
    with db.Session() as s:
        assert s.get(db.AiTurn, tid).status == "trial"
        assert s.query(db.Revision).filter_by(number="Encore-Dec-2026-98-01").one().spec == {}
        assert s.get(db.Order, s.query(db.Order).filter_by(source_ref="Q-2026-10-444").one().id).client_id == client_id
    # not for designers
    with db.Session() as s:
        if not s.query(db.User).filter_by(email="designer.sync@encoreprimefurniture.com").count():
            s.add(db.User(email="designer.sync@encoreprimefurniture.com", name="Des", role="drawing")); s.commit()
        did = s.query(db.User).filter_by(email="designer.sync@encoreprimefurniture.com").one().id
    c.post("/logout"); c.post("/login/dev/%d" % did)
    assert c.post("/settings/odoo-sync", follow_redirects=False).status_code == 403
