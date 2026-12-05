"""v5 N27 (mockup v5): the cutting layout editor of a production set: move pieces, lock, Save (the engine makes the diagrams
and labels from this layout) or re-nest the rest around the locked pieces; a board with a problem is nested again by the engine
and the reason is shown. Covers old data (a set with no layout kept), a drawing with an AI change waiting, empty values (no
piece, unreadable layout, unknown material), sales kept out. Needs ENGINES_DIR on engines with --plan-in (else skipped)."""
import os, sys, tempfile, json
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
for k in ("BUCKET", "AWS_S3_BUCKET_NAME", "SMTP_PASSWORD"):
    os.environ.pop(k, None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from fastapi.testclient import TestClient
from desk.app import app
from desk import db, engines, storage

c = TestClient(app)
REF = "Q-2026-10-444"
A = "/orders/" + REF
SUSHIL = 2


def as_(uid):
    c.post("/logout"); c.post("/login/dev/%d" % uid)


def batch():
    with db.Session() as s:
        return s.query(db.ProdBatch).order_by(db.ProdBatch.id.desc()).first()


def test_cutting_editor(monkeypatch):
    if not engines.ENGINES_DIR or not engines.has_plan_edit():
        pytest.skip("engines without the cutting layout editor")
    monkeypatch.setattr(storage, "keep", lambda path, key: key)
    as_(SUSHIL); c.get(A)
    with db.Session() as s:
        qs = {q.key: q.id for q in s.query(db.Question)}
    for key, val in (("note", "Black bracket"), ("size", "L1200 D450 H750"), ("shelves", "1"), ("hinge", "Right")):
        c.post("%s/answer/%d" % (A, qs[key]), data={"value": val})
    c.post(A + "/draw")
    c.post(A + "/issue", data={"folder_no": "5", "back": "issue"})
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref=REF).one(); o.delivery_date = "10 DEC 2026"
        s.add(db.Step(order_id=o.id, kind="approved", by="Kushal Singhal"))
        l3 = next(l for l in o.lines if l.no == 3)
        s.add(db.AiTurn(line_id=l3.id, typed="2 shelves", kind="change", said="Shelves 2", status="trial", values={}, by="Anchal"))
        s.commit()
    r = c.post(A + "/production/sets", data={"no": ["1", "2", "3"]})
    b = batch()
    assert b is not None, r.text[:600]
    assert b.files.get("plan") and os.path.exists(b.files["plan"]), b.errors
    E = A + "/production/sets/%d/cutting" % b.id
    assert "Change the cutting layout" in c.get(A + "/production?s=1&t=cutting").text
    h = c.get(E).text
    assert "Save this layout" in h and "Keep the locked pieces" in h
    plan = json.load(open(b.files["plan"]))["plan"]
    mat = next(m for m, x in plan.items() if len(x["sheets"][0]) >= 2)
    mi = list(plan).index(mat)
    sheets = [[p + [False] for p in sh] for sh in plan[mat]["sheets"]]
    # empty values
    assert c.post(E, data={"mat": mat, "sheets": "[]", "do": "save"}).status_code == 400
    assert c.post(E, data={"mat": mat, "sheets": "not json", "do": "save"}).status_code == 400
    assert c.post(E, data={"mat": "nothing", "sheets": json.dumps(sheets), "do": "save"}).status_code == 400
    # the same layout saved: no warning, new files
    old_cut = b.files["cutting"]
    r = c.post(E, data={"mat": mat, "m": str(mi), "sheets": json.dumps(sheets), "do": "save"}, follow_redirects=False)
    assert r.status_code == 303
    b = batch(); assert b.files["cutting"] != old_cut and os.path.exists(b.files["cutting"]) and b.files["plan_warnings"] == []
    # a piece dragged onto another: the engine nests that board again and says why
    bad = json.loads(json.dumps(sheets)); bad[0][1][1], bad[0][1][2] = bad[0][0][1], bad[0][0][2]
    c.post(E, data={"mat": mat, "m": str(mi), "sheets": json.dumps(bad), "do": "save"})
    b = batch(); assert any("overlap" in w for w in b.files["plan_warnings"]) and any("nested again" in w for w in b.files["plan_warnings"])
    assert "overlap" in c.get(E + "?m=%d" % mi).text
    # lock one piece, re-nest the rest: the locked piece stays put
    lk = json.loads(json.dumps(sheets)); lk[0][0][6] = True
    c.post(E, data={"mat": mat, "m": str(mi), "sheets": json.dumps(lk), "do": "fill"})
    b = batch(); after = json.load(open(b.files["plan"]))["plan"][mat]["sheets"]
    assert after[0][0][:3] == sheets[0][0][:3] and sum(len(x) for x in after) == sum(len(x) for x in sheets)
    # sales kept out
    with db.Session() as s:
        s.add(db.User(email="sales.c@encoreprimefurniture.com", name="Sales C", role="sales")); s.commit()
        sid = s.query(db.User).filter_by(role="sales").first().id
    as_(sid); assert c.post(E, data={"mat": mat, "sheets": json.dumps(sheets)}).status_code == 403; as_(SUSHIL)
    # old data: a set with no layout kept
    with db.Session() as s:
        x = s.get(db.ProdBatch, b.id); f = dict(x.files); f.pop("plan"); x.files = f; s.commit()
    assert "no cutting layout to change" in c.get(E).text
    assert c.post(E, data={"mat": mat, "sheets": json.dumps(sheets)}).status_code == 400
