"""Layout tool step 5, first part (issues #102 / #103): the checklist, the designer approves then Kushal, a later change voids
the approvals, rooms not site-verified need the "client's sizes" tick, the PDF says DRAFT until both approve, the DXF has the
plan and the furniture on their own layers, the dashboard and Approvals list what is waiting, a sent layout is locked."""
import os, sys, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
for k in ("BUCKET", "AWS_S3_BUCKET_NAME", "SMTP_PASSWORD", "ANTHROPIC_API_KEY"):
    os.environ.pop(k, None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import io
import ezdxf, pymupdf
from fastapi.testclient import TestClient
from desk.app import app
from desk import db, layout, layoutrooms as LR, layoutfurn as LF, layoutapprove as LA
from tests import planfixture

R = "Q-2026-10-444"
A = "/orders/" + R
c = TestClient(app)
TMP = tempfile.mkdtemp()


def as_(uid):
    c.post("/logout"); c.post("/login/dev/%d" % uid)


def lay():
    with db.Session() as s:
        return layout.current(s.query(db.Order).filter_by(source_ref=R).one().id)


def post(path, **data):
    return c.post(A + "/layout" + path, data=data, follow_redirects=False)


def st():
    return LA.state(lay(), LR.rooms(lay()))


def test_approve():
    as_(1); c.get(A)
    # old projects (no layout): nothing on the dashboard, no downloads
    assert 'id="layouts"' not in c.get("/").text
    assert c.get(A + "/layout/out.pdf").status_code == 404
    p = os.path.join(TMP, "plan.dxf"); planfixture.make(p)
    c.post(A + "/layout/plan", files={"file": ("plan.dxf", open(p, "rb").read(), "application/octet-stream")})
    post("/plan-ok")
    rs = {r.name: r for r in LR.rooms(lay())}
    hall, cab = rs["WORK HALL"], rs["MD CABIN"]
    # site sizes missing shows on the dashboard
    assert "Site sizes missing: 2 rooms" in c.get("/").text
    post("/room/%d" % hall.id, site_w="7000", site_l="6000", verified="1")
    post("/rooms-ok")
    post("/room/%d/brief" % hall.id, text="6 linear workstations 1200 x 600")
    post("/room/%d/brief" % cab.id, text="1 director table")
    post("/brief-ok"); post("/suggest")
    assert post("/approve/designer").status_code == 400                   # before the furniture is confirmed
    assert post("/furniture-ok").status_code == 303
    page = c.get(A + "/layout?step=approval").text
    assert "5. Approve and send" in page and "1 room not site-verified" in page
    # the checklist isn't complete: a room not site-verified, not ticked
    r = post("/approve/designer")
    assert r.status_code == 400 and "not site-verified" in r.text
    post("/unverified", ok="1")
    assert st()["ready"]
    # Kushal can't approve before the designer; the designer approves
    assert post("/approve/kushal").status_code == 400
    as_(3)                                                                # a coordinator approves as designer
    assert post("/approve/designer").status_code == 303 and st()["designer"]
    assert post("/approve/kushal").status_code == 403                     # only Kushal
    as_(2)                                                                # Sushil (secondary administrator) isn't Kushal either
    assert post("/approve/kushal").status_code == 403
    as_(1)
    assert "Layout to approve (Kushal)" in c.get("/").text and "Layouts to approve" in c.get("/approvals").text
    # the PDF is a draft until both approve
    pdf = c.get(A + "/layout/out.pdf")
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf"
    txt = pymupdf.open(stream=pdf.content, filetype="pdf")[0].get_text()
    assert "DRAFT" in txt and "FURNITURE SCHEDULE" in txt and "Linear workstation" in txt and R in txt
    assert post("/approve/kushal").status_code == 303 and st()["approved"]
    txt = pymupdf.open(stream=c.get(A + "/layout/out.pdf").content, filetype="pdf")[0].get_text()
    assert "DRAFT" not in txt and "Kushal" in txt
    assert "Layout to approve" not in c.get("/").text
    # the DXF: plan and furniture on their own layers, in mm
    dx = c.get(A + "/layout/out.dxf")
    doc = ezdxf.read(io.StringIO(dx.content.decode()))
    layers = {e.dxf.layer for e in doc.modelspace()}
    assert {"A-WALL", "E-FURN", "A-ANNO"} <= layers and doc.header["$INSUNITS"] == 4
    assert sum(1 for e in doc.modelspace() if e.dxf.layer == "E-FURN") == 7
    # .dwg: off until Kushal switches it on (DWG_OUT): said plainly, no .dwg button
    r = c.get(A + "/layout/out.dwg")
    assert r.status_code == 400 and "send the DXF" in r.text
    assert "/layout/out.dwg" not in c.get(A + "/layout?step=approval").text
    # a change after approval voids both approvals
    it = LF.items(lay())[0]
    c.post(A + "/layout/item/%d/move" % it.id, data={"dx": 0, "dy": 0})   # moved by nothing: still approved
    assert st()["approved"]
    post("/room/%d" % cab.id, site_w="3000", site_l="6000")              # the same size as the plan: nothing changed
    assert st()["approved"]
    post("/room/%d" % cab.id, site_w="3050", site_l="6000")
    s2 = st()
    assert not s2["designer"] and not s2["kushal"] and s2["voided"]
    assert "changed after it was approved" in c.get(A + "/layout?step=approval").text
    # an empty or missing value: an unknown approver or output
    assert post("/approve/someone").status_code == 404
    assert c.get(A + "/layout/out.exe").status_code == 404
    # a sent layout is locked; drawings (and any AI change waiting) untouched
    with db.Session() as s:
        s.get(db.Layout, lay().id).status = "sent"; s.commit()
        before = sorted((x.id, x.status) for x in s.query(db.Revision))
    assert post("/approve/designer").status_code == 400
    assert post("/unverified", ok="").status_code == 400
    with db.Session() as s:
        assert sorted((x.id, x.status) for x in s.query(db.Revision)) == before
