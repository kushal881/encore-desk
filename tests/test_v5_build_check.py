"""v5 N20 (hidden build check): every drawing is checked for board size, shelf span, stability and what the engine reported
(clash, true view, joinery). Red must be fixed before sending (only Kushal or Sushil may keep one as it is); amber is
confirmed. An answer holds only for the drawing it was given on. Covers old data (a drawing made before the check), an
approved / issued product, an empty key (refused). Needs ENGINES_DIR for the drawing part."""
import os, sys, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from fastapi.testclient import TestClient
from desk.app import app, load, _why_not_ready
from desk import db, engines, buildcheck

A = "/orders/Q-2026-10-444"
c = TestClient(app)
KUSHAL, ANCHAL = 1, 3


def P(name, box, mat="board"):
    return dict(name=name, box=box, mat=mat)


def test_rules_from_parts():
    parts = [P("side_L", [0, 0, 0, 18, 400, 2000]), P("side_R", [1082, 0, 0, 1100, 400, 2000]),
             P("shelf1", [18, 0, 800, 1082, 380, 818]),                       # 1064 span: red
             P("shelf2", [18, 0, 1200, 968, 380, 1218]),                      # 950: amber
             P("back", [0, 400, 0, 2500, 408, 1900]),                         # 2500 x 1900: bigger than a board
             P("foot", [0, 0, 0, 40, 40, 10], "ms")]
    got = {i["key"]: i for i in buildcheck.from_parts(dict(type="storage"), parts)}
    assert got["span:shelf1"]["level"] == "red" and got["span:shelf2"]["level"] == "amber"
    assert got["board:back"]["level"] == "red" and "2500 x 1900" in got["board:back"]["text"]
    assert got["tall"]["level"] == "amber" and "fix it to the wall" in got["tall"]["text"]
    table = [P("top", [0, 0, 725, 2000, 900, 750]), P("leg_L", [500, 300, 0, 550, 350, 725], "ms"), P("leg_R", [1450, 300, 0, 1500, 350, 725], "ms")]
    t = buildcheck.from_parts(dict(type="manager_table"), table)
    assert t and t[0]["key"] == "overhang:back" and t[0]["level"] == "amber" and "550 mm" in t[0]["text"]
    assert buildcheck.from_parts({}, []) == []                                # empty


def test_engine_report_read():
    files = dict(checks=[dict(key="clash", title="No clash", ok=False, note="'shelf1' and 'side_L' overlap (2 x 400 x 18 mm)")],
                 warnings=["CLASH: 'shelf1' and 'side_L' overlap", "PRODUCTION JOINERY: hinge on 'p1' meets 'p2'"])
    got = buildcheck.from_engine(files)
    assert [i["title"] for i in got] == ["No clash", "Joinery"] and got[0]["parts"] == ["shelf1", "side_L"]
    assert buildcheck.from_engine({}) == [] and buildcheck.from_engine(None) == []     # old data: nothing recorded


def test_on_the_desk():
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    c.post("/login/dev/%d" % KUSHAL); c.get(A)
    for _ in range(4):
        with db.Session() as s:
            qs = [(q.id, (q.options or ["1"])[0]) for q in s.query(db.Question).join(db.OrderLine).join(db.Order)
                  .filter(db.Order.source_ref == "Q-2026-10-444") if not q.answer]
        if not qs:
            break
        for qid, v in qs:
            c.post("%s/answer/%d" % (A, qid), data={"value": v})
    c.post(A + "/draw")
    l = next(x for x in load("Q-2026-10-444").lines if x.drawing is not None and x.drawing.status == "preview")
    assert "warnings" in l.drawing.files                                      # the engine's report is kept with the drawing
    b = buildcheck.items(l)
    assert b["state"] == "checked"
    # a drawing with one red and one amber item
    with db.Session() as s:
        d = s.get(db.Drawing, l.drawing.id)
        d.files = dict(d.files, build_rules=[dict(key="span:shelf1", level="amber", title="Shelf span", text="shelf1 spans 950 mm", parts=["shelf1"]),
                                             dict(key="board:back", level="red", title="Board size", text="back is 2500 x 1900", parts=["back"])])
        s.commit()
    l = next(x for x in load("Q-2026-10-444").lines if x.no == l.no)
    assert "build check found 1 thing to fix" in _why_not_ready(l)
    v = c.get("%s/view/%d" % (A, l.no)).text
    assert "Build check" in v and "1 to fix" in v and "1 to confirm" in v and "Keep as is" in v
    c.post("/logout"); c.post("/login/dev/%d" % ANCHAL)                     # a coordinator: confirms amber, cannot keep red
    assert c.post("%s/view/%d/buildcheck" % (A, l.no), data={"key": "board:back"}).status_code == 403
    assert c.post("%s/view/%d/buildcheck" % (A, l.no), data={"key": ""}).status_code in (400, 422)   # empty
    c.post("%s/view/%d/buildcheck" % (A, l.no), data={"key": "span:shelf1"})
    l = next(x for x in load("Q-2026-10-444").lines if x.no == l.no)
    assert buildcheck.items(l)["amber"] == 0 and buildcheck.items(l)["red"] == 1
    c.post("/logout"); c.post("/login/dev/%d" % KUSHAL)
    c.post("%s/view/%d/buildcheck" % (A, l.no), data={"key": "board:back"})
    l = next(x for x in load("Q-2026-10-444").lines if x.no == l.no)
    assert buildcheck.blocking(l) == ""
    assert "Kept as is" in c.get("%s/view/%d" % (A, l.no)).text
    # a new drawing asks again
    with db.Session() as s:
        d = s.get(db.Drawing, l.drawing.id); d.made_at = db.now(); s.commit()
    l = next(x for x in load("Q-2026-10-444").lines if x.no == l.no)
    assert buildcheck.items(l)["red"] == 1
    # old data: a drawing made before the check, with no parts to read
    with db.Session() as s:
        d = s.get(db.Drawing, l.drawing.id); d.files = {k: v for k, v in d.files.items() if k not in ("build_rules", "warnings")}
        d.spec = dict(d.spec, model=None); s.commit()
    l = next(x for x in load("Q-2026-10-444").lines if x.no == l.no)
    assert buildcheck.items(l)["red"] == 0 and c.get("%s/view/%d" % (A, l.no)).status_code == 200
