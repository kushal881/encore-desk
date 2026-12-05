"""Client .dwg read by the desk (issue #102): a .dwg upload is converted to .dxf on the server (LibreDWG dwg2dxf) and read
into rooms; without the converter the desk says plainly "DWG can't be read here, upload a DXF or PDF"; a file that is not a
.dwg, or that fails to convert, is said plainly with its AutoCAD version; a .dwg made for a client is checked to be
the same drawing, and stays off until Kushal switches it on (DWG_OUT). Plus the four standing cases: old data, an AI change waiting, a sent (locked) layout, an empty file.
The test .dwg is made here from a made-up plan (tests/planfixture.py), never a client file. The conversion tests are skipped
(with the reason) where LibreDWG is not installed; the Railway image and the GitHub test run both install it."""
import os, shutil, subprocess, sys, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
for k in ("BUCKET", "AWS_S3_BUCKET_NAME", "SMTP_PASSWORD", "ANTHROPIC_API_KEY"):
    os.environ.pop(k, None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
import ezdxf
from fastapi.testclient import TestClient
from desk.app import app
from desk import db, layout, plan as planmod
from tests import planfixture

R = "Q-2026-10-444"
A = "/orders/" + R
c = TestClient(app)
TMP = tempfile.mkdtemp()
HAVE = bool(shutil.which("dwg2dxf") and shutil.which("dxf2dwg"))
needs_converter = pytest.mark.skipif(not HAVE, reason="LibreDWG (dwg2dxf / dxf2dwg) is not installed here: "
                                                      "run scripts/install_libredwg.sh to test the conversion")
MSG = "DWG can't be read here, upload a DXF or PDF"


def as_(uid):
    c.post("/logout"); c.post("/login/dev/%d" % uid)


def up(name, data):
    return c.post(A + "/layout/plan", files={"file": (name, data, "application/octet-stream")}, follow_redirects=False)


def oid():
    with db.Session() as s:
        return s.query(db.Order).filter_by(source_ref=R).one().id


def make_dwg(**kw):
    """A made-up plan as an AutoCAD 2000 .dwg (made with LibreDWG from the test .dxf)."""
    n = len(os.listdir(TMP))
    dxf = planfixture.make(os.path.join(TMP, "p%d.dxf" % n), **kw)
    doc = ezdxf.readfile(dxf); doc.dxfversion = "AC1015"; doc.saveas(dxf)
    out = os.path.join(TMP, "p%d.dwg" % n)
    subprocess.run(["dxf2dwg", "-y", "-o", out, dxf], capture_output=True, timeout=120)
    return open(out, "rb").read()


def no_converter(monkeypatch):
    real = shutil.which
    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: None if name in ("dwg2dxf", "dxf2dwg") else real(name, *a, **k))


# ---- without the converter (always tested) ---------------------------------------------------------------------------

def test_old_project_first():
    """Old data: a project made before the layout tool has no Layout tab and still opens."""
    as_(1)
    page = c.get(A)
    assert page.status_code == 200 and ">Layout</a>" in page.text            # v5 N29: the Layout tab is always there


def test_no_converter_is_said_plainly(monkeypatch):
    as_(1); c.get(A)
    no_converter(monkeypatch)
    assert planmod.converter() is None
    with pytest.raises(RuntimeError) as e:
        planmod.dwg_to_dxf(os.path.join(TMP, "x.dwg"), TMP)
    assert MSG in str(e.value)
    assert up("client plan.dwg", b"AC1015" + b"\0" * 200).status_code == 303
    lay = layout.current(oid())
    assert lay.source_kind == "dwg" and MSG in lay.error and not (lay.plan or {}).get("rooms")
    page = c.get(A + "/layout").text
    assert MSG.replace("'", "&#39;") in page or MSG in page                 # under the upload box and as the plan's message
    assert c.post(A + "/layout/plan-ok", follow_redirects=False).status_code == 400   # nothing goes on without a plan
    # the file is still kept as a client reference, so it can be converted by hand
    with db.Session() as s:
        assert s.get(db.Reference, lay.reference_id).name == "client plan.dwg"


def test_converter_vanishes_while_running(monkeypatch):
    """The program is found but cannot be started: the same plain message, no crash."""
    monkeypatch.setattr(planmod, "converter", lambda: os.path.join(TMP, "gone", "dwg2dxf"))
    p = os.path.join(TMP, "v.dwg"); open(p, "wb").write(b"AC1015" + b"\0" * 200)
    with pytest.raises(RuntimeError) as e:
        planmod.dwg_to_dxf(p, TMP)
    assert MSG in str(e.value)


def test_not_a_dwg_and_failed_conversion(monkeypatch):
    monkeypatch.setattr(planmod, "converter", lambda: shutil.which("true") or "/bin/true")   # writes nothing
    p = os.path.join(TMP, "renamed.dwg"); open(p, "wb").write(b"%PDF-1.4 not a drawing")
    with pytest.raises(RuntimeError) as e:
        planmod.dwg_to_dxf(p, TMP)
    assert "not a .dwg drawing" in str(e.value) and "Upload a DXF or PDF" in str(e.value)
    p = os.path.join(TMP, "new.dwg"); open(p, "wb").write(b"AC1032" + b"\0" * 200)
    with pytest.raises(RuntimeError) as e:
        planmod.dwg_to_dxf(p, TMP)
    assert "AutoCAD 2018" in str(e.value) and "could not be converted" in str(e.value) and "Upload a DXF or PDF" in str(e.value)
    assert planmod.dwg_version(p) == "AutoCAD 2018" and planmod.dwg_version(os.path.join(TMP, "missing.dwg")) == ""


def test_empty_dwg(monkeypatch):
    """Empty or missing value: a 0-byte .dwg is said plainly, nothing is guessed."""
    as_(1)
    monkeypatch.setattr(planmod, "converter", lambda: shutil.which("true") or "/bin/true")
    before = layout.current(oid()).id
    r = up("empty.dwg", b"")
    assert r.status_code == 400 and "empty" in r.text.lower(), r.text      # refused before it is kept or converted
    assert layout.current(oid()).id == before
    p = os.path.join(TMP, "empty.dwg"); open(p, "wb").close()
    with pytest.raises(RuntimeError) as e:
        planmod.dwg_to_dxf(p, TMP)
    assert "not a .dwg drawing" in str(e.value)


def test_dwg_out_without_converter(monkeypatch):
    no_converter(monkeypatch)
    with pytest.raises(RuntimeError) as e:
        planmod.dxf_to_dwg(planfixture.make(os.path.join(TMP, "o.dxf")), TMP)
    assert "send the DXF" in str(e.value)


def test_old_layout_rows_still_open():
    """Old data: a layout saved by an earlier desk version (old converter message, .dxf named after the .dwg) still opens,
    and a new plan can be uploaded over it."""
    as_(1)
    old_dxf = planfixture.make(os.path.join(TMP, "Lab plan.dxf"))
    with db.Session() as s:
        ref = s.query(db.Reference).filter_by(order_id=oid()).first()
        s.add(db.Layout(order_id=oid(), reference_id=ref.id, source_kind="dwg", by="Kushal", plan={}, questions=[],
                        error="The .dwg converter is not installed on this server yet. Upload the plan as a .dxf instead."))
        s.add(db.Layout(order_id=oid(), reference_id=ref.id, source_kind="dwg", by="Kushal", dxf_path=old_dxf,
                        plan=planmod.read_dxf(old_dxf)[0], questions=[]))
        s.commit()
    page = c.get(A + "/layout")
    assert page.status_code == 200 and "WORK HALL" in page.text
    assert c.get(A + "/layout/plan.svg").text.startswith("<svg")


# ---- with the converter (skipped where LibreDWG is not installed) ------------------------------------------------------

@needs_converter
def test_dwg_upload_is_converted_and_read():
    as_(1)
    data = make_dwg()
    assert data[:6] == b"AC1015"
    assert up("Client plan.dwg", data).status_code == 303
    lay = layout.current(oid())
    assert lay.source_kind == "dwg" and not lay.error, lay.error
    assert lay.dxf_path.endswith("plan-%d.dxf" % lay.reference_id) and os.path.exists(lay.dxf_path)
    rooms = sorted((r["name"], r["w"], r["l"]) for r in lay.plan["rooms"])
    assert rooms == [("MD CABIN", 3000, 6000), ("WORK HALL", 7000, 6000)], rooms
    assert lay.plan["doors"] and len(lay.plan["columns"]) == 1
    assert {"A-WALL", "A-PARTITION", "A-DOOR", "A-ANNO"} <= set(lay.plan["layers"])
    page = c.get(A + "/layout").text
    assert "converted on the server" in page and "WORK HALL" in page and MSG not in page
    # the same file name uploaded again: its own .dxf, never the earlier one
    data2 = make_dwg(wall_layer="XYZ-1")
    assert up("Client plan.dwg", data2).status_code == 303
    lay2 = layout.current(oid())
    assert lay2.id != lay.id and lay2.dxf_path != lay.dxf_path
    assert "wall_layers" in [q["key"] for q in lay2.questions]           # an unknown wall layer is asked, as for a .dxf


@needs_converter
def test_dwg_without_plan_says_so():
    """Empty value: a .dwg that converts but holds no walls says so, nothing is guessed."""
    as_(1)
    dxf = os.path.join(TMP, "blank.dxf")
    doc = ezdxf.new("R2000"); doc.modelspace().add_text("NOTES ONLY", dxfattribs={"insert": (0, 0)}); doc.saveas(dxf)
    out = os.path.join(TMP, "blank.dwg")
    subprocess.run(["dxf2dwg", "-y", "-o", out, dxf], capture_output=True, timeout=120)
    assert up("notes.dwg", open(out, "rb").read()).status_code == 303
    lay = layout.current(oid())
    assert lay.error and not (lay.plan or {}).get("rooms") and "Traceback" not in lay.error


def test_dwg_out_off_by_default(monkeypatch):
    """A .dwg for the client stays off until Kushal sets DWG_OUT=on (LibreDWG's writer failed our same-drawing check)."""
    monkeypatch.delenv("DWG_OUT", raising=False)
    assert planmod.dwg_out_ready() is False
    monkeypatch.setenv("DWG_OUT", "on")
    assert planmod.dwg_out_ready() is HAVE


@needs_converter
def test_dwg_for_the_client_refused_when_not_the_same():
    """Every .dwg made is read back and compared with the DXF, layer by layer; when it is not the same (LibreDWG copies
    block contents into the plan, or writes a .dwg it can't read again) it is refused plainly and no file is left."""
    src = planfixture.make(os.path.join(TMP, "withblock.dxf"))             # has a door block
    with pytest.raises(RuntimeError) as e:
        planmod.dxf_to_dwg(src, os.path.join(TMP, "withblock"))
    assert "send the DXF" in str(e.value)
    assert not os.path.exists(os.path.join(TMP, "withblock", "withblock.dwg"))


# ---- locked layout and a waiting AI change (always tested) ---------------------------------------------------------------

def test_sent_layout_refuses_dwg_and_ai_change_untouched(monkeypatch):
    as_(1)
    calls = []
    monkeypatch.setattr(planmod, "dwg_to_dxf", lambda *a, **k: calls.append(a) or "")
    with db.Session() as s:
        line = s.query(db.OrderLine).filter_by(order_id=oid()).first()
        s.add(db.Change(line_id=line.id, typed="make it 1500 wide", understood="width 1500", values={"width": 1500}, status="asked"))
        x = s.get(db.Layout, layout.current(oid()).id); x.status = "sent"
        s.commit()
        before = sorted((x.id, x.status, str(x.values)) for x in s.query(db.Change))
        revs = sorted(x.id for x in s.query(db.Revision))
    r = up("plan.dwg", b"AC1015" + b"\0" * 200)
    assert r.status_code == 400 and "new revision" in r.text
    assert calls == []                                                      # the converter is not even run
    with db.Session() as s:                                                 # the waiting AI change and drawings untouched
        assert sorted((x.id, x.status, str(x.values)) for x in s.query(db.Change)) == before
        assert sorted(x.id for x in s.query(db.Revision)) == revs
