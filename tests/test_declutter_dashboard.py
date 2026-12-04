"""Issue #132, screen 1: the dashboard with very few words, one-verb buttons and help behind a small "?".
Covers the four standing cases: old data, an AI change waiting, an approved (locked) drawing and empty values. Needs ENGINES_DIR."""
import os, sys, re, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from fastapi.testclient import TestClient
from desk.app import app
from desk import db, engines

c = TestClient(app)
A = "/orders/Q-2026-10-444"
OLD = ("Waiting for client approval", "Approved, not yet released", "Engine requests waiting", "Open an order below to start",
       "Sample orders for practice", "New project or remake", "Close this list", "Nothing here right now", "What to do next",
       "No open quotations are waiting", "The Staff Guide walks through", "Read the guide", "and tells you here when there is one")


def words_ok(h):
    for w in OLD:
        assert w not in h, w


def test_dashboard_labels_empty():
    c.post("/login/dev/3")                                                        # a coordinator, nothing on the desk yet
    h = c.get("/").text
    words_ok(h)
    for t in ("In design", "With client", "Waiting order", "In production", "No active projects.", "Start a new project", "Samples:"):   # v5 N09 tiles
        assert t in h, t
    assert '<a class="btn" href="/new" style="padding:8px 16px;font-weight:600">Start</a>' in h
    assert 'class="qhelp"' in h and 'aria-label="About new projects"' in h          # the explanation sits behind "?"
    assert "New here?" in h and ">Open</a>" in h
    assert 'aria-label="About engines"' not in h                                   # engine help is for the administrator
    assert c.get("/?focus=nonsense").status_code == 200 and c.get("/?show=").status_code == 200   # empty / unknown values


def test_dashboard_cases():
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    c.post("/login/dev/1")                                                        # the administrator
    h = c.get("/").text
    assert 'aria-label="About engines"' in h and "checks for a newer approved version every hour" in h and "Engine proposals" in h
    assert '<div class="sub">Drawing improvements</div>' in h
    c.get(A)
    with db.Session() as d:
        qs = {q.key: q.id for q in d.query(db.Question)}
    for key, val in (("note", "Black bracket"), ("size", "L1200 D450 H750"), ("shelves", "1"), ("hinge", "Right")):
        c.post("%s/answer/%d" % (A, qs[key]), data={"value": val})
    c.post(A + "/draw")
    # empty values and old data: no salesperson or job order, a preview from an earlier engine with no version recorded
    with db.Session() as d:
        o = d.query(db.Order).one(); o.salesperson = ""; o.job_order = ""
        dr = d.query(db.Drawing).first(); was = dr.engine_version; dr.engine_version = ""
        d.commit()
    h = c.get("/").text
    words_ok(h)
    assert "<th>Next</th>" in h and "<th>Issued</th>" in h and "Q-2026-10-444" in h
    f = c.get("/?focus=pending").text
    assert "Drawings pending (3)" in f and ">Close</a>" in f
    with db.Session() as d:
        d.query(db.Drawing).first().engine_version = was; d.commit()
    # an AI change waiting (Accept / Undo not pressed)
    with db.Session() as d:
        l1 = d.query(db.OrderLine).filter_by(no=1).one()
        d.add(db.AiTurn(line_id=l1.id, typed="1500", kind="change", status="trial")); d.commit()
        tid = d.query(db.AiTurn).one().id
    h = c.get("/").text
    assert "Accept or Undo the change first" in h
    c.post("%s/view/1/ai/%d/undo" % (A, tid))
    # issued and approved by the client: locked
    for no in (1, 2, 3):
        v = c.get("%s/view/%d" % (A, no)).text
        key = re.search(r'name="shown" value="(d\d+)"', v)
        c.post("%s/view/%d/ready" % (A, no), data={"shown": key.group(1) if key else ""})
    c.post(A + "/access", data={"email": "singh@achievers.in", "name": "Mr Singh", "can": "approve"})
    c.post(A + "/issue", data={"folder_no": "5", "back": "issue"})
    f = c.get("/?focus=with_client").text
    assert "Drawings with client (3)" in f
    c.post(A + "/step/sent", data={"note": "email"})
    c.post(A + "/step/approved", data={"note": "Mr Singh, by email"})
    f = c.get("/?focus=approved").text
    assert "Drawings approved (3)" in f and "Rev A" in f
    words_ok(f)
