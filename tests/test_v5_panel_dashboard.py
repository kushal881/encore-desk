"""v5 N09 (desk #187): side panel and dashboard as in mockup v5.
Covers: the side panel per role (administrator, Secondary administrator, designer, production); Users, Standards, Approvals,
Drawing improvements reachable from Settings; New project and Past orders / Remake on Design; dashboard tiles counting
quotations by stage (In design, With client, Waiting order, In production) with the Design count matching In design; a tile
lists its drawings; old tile links (/?focus=pending ...) still work; "Your next steps" as a paged table; the Clients list
(search, empty, read only, a desk-only client from old data); an AI change waiting shows in next steps; an approved quotation
counts as Waiting order; empty desk."""
import os, sys, re, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from fastapi.testclient import TestClient
from desk.app import app, design_count
from desk import db, clientlist

A = "/orders/Q-2026-10-444"
c = TestClient(app)


def as_(uid):
    c.post("/logout"); c.post("/login/dev/%d" % uid)


def panel(h):
    nav = re.search(r'<nav class="sidenav".*?</nav>', h, re.S).group(0)
    return re.findall(r'class="item[^"]*">([A-Z][a-zA-Z /]+)', nav)


def user(email, name, role):
    with db.Session() as s:
        u = s.query(db.User).filter_by(email=email).first()
        if u is None:
            u = db.User(email=email, name=name, role=role); s.add(u); s.commit()
        return u.id


def tile(h, label):
    m = re.search(r'<div class="n">(\d+)</div><div class="sub">%s</div>' % label, h)
    return int(m.group(1)) if m else None


def test_empty_desk():
    as_(1)
    h = c.get("/").text
    assert [tile(h, t) for t in ("In design", "With client", "Waiting order", "In production")] == [0, 0, 0, 0]
    assert "Your next steps" not in h and design_count() == 0
    v = c.get("/clients").text
    assert "No clients yet. They come from Odoo." in v and "Not synced with Odoo yet" in v


def test_side_panel_per_role():
    as_(1)                                                                       # administrator
    assert panel(c.get("/").text) == ["Dashboard", "Clients", "Design", "Product library", "Production", "Purchase", "Settings"]
    s = c.get("/settings").text
    assert all('href="%s"' % u in s for u in ("/users", "/standards", "/engine-requests", "/approvals", "/guide"))
    p = c.get("/projects").text
    assert 'href="/new#remake"' in p and 'href="/new"' in p                      # New project and Remake from Design
    su = user("sushil.test@encoreprimefurniture.com", "Sushil Test", "admin2")
    as_(su)
    assert panel(c.get("/").text)[-2:] == ["Settings", "My requests"]           # Secondary administrator keeps My requests
    des = user("designer.test@encoreprimefurniture.com", "Des Test", "drawing")
    as_(des)
    pd = panel(c.get("/").text)
    assert pd[:3] == ["Dashboard", "Clients", "Design"] and "Settings" not in pd and "Guide" in pd and "My requests" in pd
    pr = user("prod.test@encoreprimefurniture.com", "Prod Test", "production")
    as_(pr)
    assert panel(c.get("/production").text) == ["Production", "Guide"]
    assert c.get("/clients", follow_redirects=False).status_code in (303, 403)   # production keeps its own section
    as_(1)


def test_tiles_next_steps_and_old_links():
    as_(1); c.get(A)
    h = c.get("/").text
    assert tile(h, "In design") == 1 == design_count()
    assert re.search(r'Design<span class="count"[^>]*>1</span>', h)              # the panel count = In design
    assert "Your next steps" in h and "<th>Quotation</th>" in h and A in h
    f = c.get("/?focus=design").text
    assert "Drawings of quotations in design" in f
    for old in ("pending", "with_client", "approved", "production", "active"):   # old bookmarks keep working
        assert c.get("/?focus=" + old).status_code == 200
    assert c.get("/?np=-4").status_code == 200 and c.get("/?np=99").status_code == 200 and c.get("/?focus=").status_code == 200
    # an AI change waiting: still in design, the next step is shown
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref="Q-2026-10-444").one()
        l1 = s.query(db.OrderLine).filter_by(order_id=o.id, no=1).one()
        s.add(db.AiTurn(line_id=l1.id, typed="2 shelves", kind="change", said="Shelves 2", status="trial", values={}, by="Anchal")); s.commit()
        oid = o.id
    h = c.get("/").text
    assert tile(h, "In design") == 1 and "Your next steps" in h
    # sent, then approved: With client, then Waiting order
    with db.Session() as s:
        s.add(db.Step(order_id=oid, kind="sent", by="Kushal")); s.commit()
    h = c.get("/").text
    assert (tile(h, "In design"), tile(h, "With client")) == (0, 1) and design_count() == 0
    with db.Session() as s:
        s.add(db.Step(order_id=oid, kind="approved", by="Kushal")); s.commit()
    h = c.get("/").text
    assert (tile(h, "With client"), tile(h, "Waiting order")) == (0, 1)
    assert "Drawings of quotations waiting for the order" in c.get("/?focus=waiting").text


def test_clients_list():
    as_(1); c.get(A)
    with db.Session() as s:
        s.add(db.Client(name="Blue Sky Ltd", odoo_id=10, gst="06ABCDE1234F1Z5", email="info@bluesky.in")); s.flush()
        bid = s.query(db.Client).filter_by(name="Blue Sky Ltd").one().id
        s.add(db.ClientContact(client_id=bid, odoo_id=11, name="Ms Rao", email="rao@bluesky.in"))
        s.add(db.ClientContact(client_id=bid, odoo_id=12, name="Mr Gone", email="gone@bluesky.in", removed_at=db.now()))
        for i in range(30):
            s.add(db.Client(name="Zeta Client %02d" % i, odoo_id=100 + i))
        s.commit()
    v = c.get("/clients").text
    assert "Blue Sky Ltd" in v and "06ABCDE1234F1Z5" in v and "Page 1 of 2" in v and "1–25 of" in v
    assert ">desk only</span>" in v                                               # old data: the sample order's client, not from Odoo
    rows = {r["name"]: r for r in clientlist.client_rows()}
    assert rows["Blue Sky Ltd"]["contacts"] == 1                                 # removed in Odoo: not counted
    assert "Blue Sky Ltd" in c.get("/clients?q=rao@bluesky").text                # search by contact email
    assert "Zeta" not in c.get("/clients?q=06abcde").text
    assert 'No clients match "nobody".' in c.get("/clients?q=nobody").text
    assert c.get("/clients?page=-1").status_code == 200 and "Page 2 of 2" in c.get("/clients?page=50").text
    assert 'href="/projects?show=All&amp;q=Blue%20Sky%20Ltd"' in v or 'href="/projects?show=All&q=Blue%20Sky%20Ltd"' in v
    assert 'method="post"' not in v.split('<div class="page">', 1)[1]                # read only: nothing to change here
