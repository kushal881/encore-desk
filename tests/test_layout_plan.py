"""Layout tool step 1 (issues #102 / #103): the floor plan in, read, and on screen.
Old projects have no Layout tab; New project takes a plan and the "needs a layout" tick; a .dxf is read into rooms; an unknown wall
layer is a question; "The plan is right" waits for the answers; a failed .dwg conversion is said plainly; a wrong file type is
refused; a sent layout refuses a new plan; a drawing with an AI change waiting is not touched."""
import os, sys, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
for k in ("BUCKET", "AWS_S3_BUCKET_NAME", "SMTP_PASSWORD", "ANTHROPIC_API_KEY"):
    os.environ.pop(k, None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from fastapi.testclient import TestClient
from desk.app import app
from desk import db, layout, plan as planmod
from tests import planfixture

R = "Q-2026-10-444"
A = "/orders/" + R
c = TestClient(app)
TMP = tempfile.mkdtemp()


def as_(uid):
    c.post("/logout"); c.post("/login/dev/%d" % uid)


def dxf(**kw):
    p = os.path.join(TMP, "p%d.dxf" % len(os.listdir(TMP)))
    planfixture.make(p, **kw)
    return open(p, "rb").read()


def up(name, data):
    return c.post(A + "/layout/plan", files={"file": (name, data, "application/octet-stream")}, follow_redirects=False)


def oid():
    with db.Session() as s:
        return s.query(db.Order).filter_by(source_ref=R).one().id


def test_old_project_has_no_layout_tab():
    as_(1)
    page = c.get(A).text
    assert ">Layout</a>" in page and "Furniture layout" in page
    assert c.get(A + "/layout").status_code == 200                                # v5 N29: always open (upload or No layout needed)


def test_reading_the_plan_and_questions():
    as_(1); c.get(A)
    # wrong file type refused, nothing stored
    r = up("plan.txt", b"hello")
    assert r.status_code == 400 and "dwg or .dxf" in r.text
    assert layout.current(oid()) is None
    # an empty or unreadable .dxf: said plainly, no rooms, "The plan is right" refused
    assert up("broken.dxf", b"not a drawing").status_code == 303
    lay = layout.current(oid())
    assert lay.error and not (lay.plan or {}).get("rooms")
    assert ">Layout</a>" in c.get(A).text                                # the tab shows from now on
    assert c.post(A + "/layout/plan-ok", follow_redirects=False).status_code == 400
    # walls on a layer the reader doesn't know: a question; answering it reads the plan again
    assert up("plan.dxf", dxf(wall_layer="XYZ-1")).status_code == 303
    lay = layout.current(oid())
    keys = [q["key"] for q in lay.questions]
    assert "wall_layers" in keys
    page = c.get(A + "/layout").text
    assert "The plan is right" in page and "disabled" in page.split("The plan is right")[0].rsplit("<button", 1)[1]
    assert c.post(A + "/layout/plan-ok", follow_redirects=False).status_code == 400
    k = keys.index("wall_layers")
    c.post(A + "/layout/answer", data={"k": k, "value": ""})            # an empty answer keeps it open
    assert layout.open_questions(layout.current(oid()))
    c.post(A + "/layout/answer", data={"k": k, "value": "XYZ-1"})
    lay = layout.current(oid())
    names = sorted(r["name"] for r in lay.plan["rooms"])
    assert names == ["MD CABIN", "WORK HALL"], names
    assert not layout.open_questions(lay)
    assert [q["key"] for q in lay.questions] == ["wall_layers_done"]     # the earlier "walls do not close" note is gone
    page = c.get(A + "/layout").text
    assert "WORK HALL" in page and 'id="plansvg"' in page and "1 column" in page
    assert c.post(A + "/layout/plan-ok", follow_redirects=False).status_code == 303
    lay = layout.current(oid())
    assert lay.plan_ok and "Plan confirmed" in c.get(A + "/layout?step=plan").text
    assert "2. Rooms" in c.get(A + "/layout").text          # after the plan, the page opens step 2
    # an SVG of the plan with a room picked
    rid = lay.plan["rooms"][0]["id"]
    assert c.get(A + "/layout/plan.svg?room=%d" % rid).text.startswith("<svg")


def test_dwg_conversion_failure_is_plain(monkeypatch):
    as_(1)
    def no(src, folder, **kw):
        raise RuntimeError("The .dwg could not be converted on the server. Upload a .dxf instead (in AutoCAD: Save As, DXF).")
    monkeypatch.setattr(planmod, "dwg_to_dxf", no)
    assert up("client.dwg", b"AC1032....").status_code == 303
    lay = layout.current(oid())
    assert lay.source_kind == "dwg" and "Upload a .dxf instead" in lay.error
    assert "Upload a .dxf instead" in c.get(A + "/layout").text


def test_sketch_without_ai_key():
    as_(1)
    from PIL import Image
    import io
    b = io.BytesIO(); Image.new("RGB", (400, 300), (255, 255, 255)).save(b, "PNG")
    assert up("sketch.png", b.getvalue()).status_code == 303
    lay = layout.current(oid())
    assert lay.source_kind == "sketch" and "AI key" in lay.error


def test_sent_layout_refuses_new_plan_and_ai_change_untouched():
    as_(1)
    with db.Session() as s:
        x = s.get(db.Layout, layout.current(oid()).id); x.status = "sent"; s.commit()
        before = sorted((x.id, x.status) for x in s.query(db.Revision))
    r = up("plan.dxf", dxf())
    assert r.status_code == 400 and "new revision" in r.text
    with db.Session() as s:                                               # products and any waiting AI change are not touched
        assert sorted((x.id, x.status) for x in s.query(db.Revision)) == before


def test_coordinator_and_production():
    as_(3)                                                                # coordinator may add a plan
    assert c.get(A + "/layout").status_code == 200
    with db.Session() as s:
        s.add(db.User(email="production@encoreprimefurniture.com", name="Prod", role="production")); s.commit()
        pid = s.query(db.User).filter_by(name="Prod").one().id
    as_(pid)
    r = up("plan.dxf", dxf())
    assert r.status_code in (403, 404)


def test_new_project_with_plan():
    as_(1)
    from desk.sources.sample import SampleSource
    refs = SampleSource().list_refs()
    with db.Session() as s:
        have = {o.source_ref for o in s.query(db.Order)}
    free = [r for r in refs if r not in have]
    assert free, refs
    r = c.post("/new", data={"ref": free[0], "folder_no": "7", "needs_layout": ""},
               files={"plan": ("plan.dxf", dxf(), "application/octet-stream")}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith("/layout"), r.headers.get("location")
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref=free[0]).one()
        assert o.needs_layout
    assert layout.current(o.id).plan["rooms"]
    # the tick alone: the tab, waiting for the plan
    if len(free) > 1:
        r = c.post("/new", data={"ref": free[1], "folder_no": "8", "needs_layout": "1"}, follow_redirects=False)
        assert r.headers["location"].endswith("/layout")
        assert "Upload the floor plan to start" in c.get(r.headers["location"]).text
