"""Layout tool step 5, second part (issues #102 / #103): send the approved layout to the client on the portal; the client
approves it with an email code, or asks for changes with marks; a change after sending is a new revision and the sent one
stays as it was; the portal shows the layout first in the order; a viewer can't approve; a wrong code approves nothing;
someone not on the list sees nothing; drawings are untouched."""
import os, sys, tempfile, re, json
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
for k in ("BUCKET", "AWS_S3_BUCKET_NAME", "SMTP_PASSWORD", "ANTHROPIC_API_KEY"):
    os.environ.pop(k, None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from fastapi.testclient import TestClient
from desk.app import app
from desk import db, issuing, layout, layoutrooms as LR, layoutfurn as LF, layoutapprove as LA, layoutportal as LP
from tests import planfixture

R = "Q-2026-10-444"
A, P = "/orders/" + R, "/portal/orders/" + R
SINGH, VIEW = "singh@achievers.in", "office@achievers.in"
staff, c, v = TestClient(app), TestClient(app), TestClient(app)
MAIL = []
issuing.send = lambda to, cc, subject, body, att=None, name=None: MAIL.append(dict(to=to, subject=subject, body=body, att=att))
TMP = tempfile.mkdtemp()


def as_(uid):
    staff.post("/logout"); staff.post("/login/dev/%d" % uid)


def code_for(email):
    m = next(m for m in reversed(MAIL) if m["to"] == [email] and m["subject"].startswith("Your Encore code"))
    return re.search(r"(\d{6})", m["subject"]).group(1)


def signin(cl, email):
    cl.post("/portal/code", data={"email": email})
    cl.post("/portal/signin", data={"email": email, "code": code_for(email), "keep": "1"})


def lay():
    with db.Session() as s:
        return layout.current(s.query(db.Order).filter_by(source_ref=R).one().id)


def post(path, **data):
    return staff.post(A + "/layout" + path, data=data, follow_redirects=False)


def ready_to_send():
    """A layout through the furniture, approved by the designer and Kushal."""
    for path in ("/unverified",):
        post(path, ok="1")
    as_(3); post("/approve/designer")
    as_(1); post("/approve/kushal")
    assert LA.state(lay(), LR.rooms(lay()))["approved"]


def test_send_approve_and_revision():
    as_(1); staff.get(A)
    staff.post(A + "/access", data={"email": SINGH, "name": "Mr Singh", "can": "approve"})
    p = os.path.join(TMP, "plan.dxf"); planfixture.make(p)
    staff.post(A + "/layout/plan", files={"file": ("plan.dxf", open(p, "rb").read(), "application/octet-stream")})
    post("/plan-ok"); post("/rooms-ok")
    rs = {r.name: r for r in LR.rooms(lay())}
    post("/room/%d/brief" % rs["WORK HALL"].id, text="6 linear workstations 1200 x 600")
    post("/brief-ok"); post("/suggest"); post("/furniture-ok")
    # not approved inside yet: can't be sent; the portal shows no layout
    assert post("/send").status_code == 400
    signin(c, SINGH)
    assert "Furniture layout" not in c.get(P).text and c.get(P + "/layout").status_code == 404
    ready_to_send()
    with db.Session() as s:
        before = sorted((x.id, x.status) for x in s.query(db.Revision))
    n = len(MAIL)
    assert post("/send").status_code == 303
    x = lay()
    assert x.status == "sent" and x.sent_at and os.path.exists(x.sent_pdf)
    sent = [m for m in MAIL[n:] if m["to"] == [SINGH]]
    assert sent and "/portal/link/" in sent[0]["body"] and "Layout Rev A" in sent[0]["body"]
    # locked on the desk: no change, no second send
    assert post("/suggest").status_code == 400 and post("/send").status_code == 400
    # the portal: the layout first in the order, its page, the picture, the PDF
    page = c.get(P).text
    assert "Furniture layout" in page and "Waiting for you" in page
    page = c.get(P + "/layout").text
    assert "Approve Rev A" in page and "Send change request" in page
    assert c.get(P + "/layout/sheet.png").headers["content-type"] == "image/png"
    assert c.get(P + "/layout.pdf").headers["content-type"] == "application/pdf"
    # someone not on the list sees nothing; a viewer can't approve
    other = TestClient(app)                                               # not signed in (a stranger can't get a code)
    assert other.get(P + "/layout", follow_redirects=False).status_code in (302, 303, 401, 404)
    assert other.get(P + "/layout.pdf", follow_redirects=False).status_code in (302, 303, 401, 404)
    as_(1); staff.post(A + "/access", data={"email": VIEW, "name": "Office", "can": "view"}); signin(v, VIEW)
    assert "can view and comment" in v.get(P + "/layout").text
    assert "can view and comment" in v.post(P + "/layout/approve", data={"name": "Office", "agree": "1", "do": "approve"}).text
    # a change request: empty refused; with marks -> "changes", the desk sees it, the dashboard says so
    assert "Say what you would like changed" in c.post(P + "/layout/changes", data={"marks": "[]", "note": ""}).text
    r = c.post(P + "/layout/changes", data={"marks": json.dumps([{"x": 30, "y": 40, "text": "Move these desks to the window"}]), "note": "Add a printer"},
               follow_redirects=False)
    assert r.status_code == 303 and lay().status == "changes"
    assert any(m["to"] == [SINGH] and m["subject"].startswith("We have your changes") for m in MAIL)
    assert "Move these desks to the window" in staff.get(A + "/layout?step=approval").text
    assert "Layout changes asked by the client" in staff.get("/").text
    assert "Change asked" in c.get(P).text
    # a new revision: Rev B at the furniture step, Rev A kept as sent
    assert post("/revision").status_code == 303
    b = lay()
    assert b.rev == "B" and b.status == "furniture" and not b.sent_at and len(LF.items(b)) == 6
    assert LP.sent_layout(b.order_id).rev == "A"                          # the client still sees Rev A until Rev B is sent
    assert post("/revision").status_code == 400                           # Rev B isn't with the client: change it as it is
    post("/furniture-ok"); ready_to_send()
    assert post("/send").status_code == 303
    assert "Rev B" in c.get(P).text and "Approve Rev B" in c.get(P + "/layout").text
    # approve: a wrong code approves nothing; the right one approves and confirms by email with the PDF
    c.post(P + "/layout/approve", data={"name": "Mr Singh", "designation": "Director", "agree": "1", "do": "code"})
    assert "not right" in c.post(P + "/layout/approve", data={"name": "Mr Singh", "agree": "1", "code": "000000", "do": "approve"}).text
    assert lay().status == "sent"
    c.post(P + "/layout/approve", data={"name": "Mr Singh", "designation": "Director", "agree": "1", "do": "code"})
    r = c.post(P + "/layout/approve", data={"name": "Mr Singh", "designation": "Director", "agree": "1", "code": code_for(SINGH), "do": "approve"},
               follow_redirects=False)
    assert r.status_code == 303 and lay().status == "approved" and "Mr Singh (Director)" == lay().client_ok
    conf = [m for m in MAIL if m["to"] == [SINGH] and m["subject"].startswith("Layout approved")]
    assert conf and conf[-1]["att"] and os.path.exists(conf[-1]["att"])
    assert "Approved by Mr Singh" in c.get(P + "/layout").text and "Send change request" not in c.get(P + "/layout").text
    assert "approved by Mr Singh" in staff.get(A + "/layout?step=approval").text
    # an approved layout: no change request from the portal, and the desk changes only by a new revision
    assert "is approved" in c.post(P + "/layout/changes", data={"note": "one more thing"}).text
    assert post("/room/%d" % LR.rooms(lay())[0].id, site_w="7100", site_l="6000").status_code == 400
    # drawings (and any AI change waiting) untouched
    with db.Session() as s:
        assert sorted((x.id, x.status) for x in s.query(db.Revision)) == before
