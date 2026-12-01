"""Issue #132, screen 2: the Order summary with very few words, one-verb buttons and help behind a small "?".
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
OLD = ("WHAT TO DO NEXT", "Everything that is waiting", "Nothing else is waiting on the drawings", "Add a product that is not in the quotation",
       "View, mark and ask for a change", "Specify product", ">Add to drawings<", "Remove from drawings",
       "Furniture layout for the client", "Start a layout", "Show all steps", "Answer the questions", "Draw previews", "Check and issue",
       "After issue: client approval and release", "Mark as sent to client", "Record client approval", "Mark project completed",
       "Reopen project", "Urgent order: release to production before approval", "Archive project</button>", "Delete permanently</button>")


def words_ok(h):
    for w in OLD:
        assert w not in h, w


def test_order_summary_cases():
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    c.post("/login/dev/1")                                                        # the administrator sees every box
    h = c.get(A).text
    words_ok(h)
    assert ">NEXT</div>" in h and 'aria-label="About this step"' in h and 'class="qhelp"' in h    # the step's explanation sits behind "?"
    assert "<summary>+ Add product</summary>" in h and "<summary>Remove</summary>" in h and ">Fill in</a>" in h
    assert ">Waiting</div>" in h and "All steps" in h and 'aria-label="About Check Odoo again"' in h
    assert ">Delete</button>" in h and ">Archive</button>" in h and "Furniture layout" in h
    with db.Session() as d:
        qs = {q.key: q.id for q in d.query(db.Question)}
    for key, val in (("note", "Black bracket"), ("size", "L1200 D450 H750"), ("shelves", "1"), ("hinge", "Right")):
        c.post("%s/answer/%d" % (A, qs[key]), data={"value": val})
    c.post(A + "/draw")
    h = c.get(A).text
    assert "<b>Open</b></a>" in h and '<button class="primary big">Draw</button>' not in h
    # empty values and old data: no salesperson, job order or delivery; a preview from an earlier engine with no version recorded
    with db.Session() as d:
        o = d.query(db.Order).one(); o.salesperson = ""; o.job_order = ""; o.delivery = []
        dr = d.query(db.Drawing).first(); was = dr.engine_version; dr.engine_version = ""
        d.commit()
    h = c.get(A).text
    assert "Salesperson not given" in h and "Job order not given" in h and "Delivery:" not in h
    words_ok(h)
    with db.Session() as d:
        d.query(db.Drawing).first().engine_version = was; d.commit()
    # an AI change waiting (Accept / Undo not pressed)
    with db.Session() as d:
        l1 = d.query(db.OrderLine).filter_by(no=1).one()
        d.add(db.AiTurn(line_id=l1.id, typed="1500", kind="change", status="trial")); d.commit()
        tid = d.query(db.AiTurn).one().id
    h = c.get(A).text
    assert "Accept or Undo the change first" in h
    words_ok(h)
    c.post("%s/view/1/ai/%d/undo" % (A, tid))
    # issued, sent and approved by the client: locked; no Remove on issued products
    for no in (1, 2, 3):
        v = c.get("%s/view/%d" % (A, no)).text
        key = re.search(r'name="shown" value="(d\d+)"', v)
        c.post("%s/view/%d/ready" % (A, no), data={"shown": key.group(1) if key else ""})
    c.post(A + "/access", data={"email": "singh@achievers.in", "name": "Mr Singh", "can": "approve"})
    c.post(A + "/issue", data={"folder_no": "5", "back": "issue"})
    h = c.get(A).text
    assert ">Client approval</div>" in h and "<b>Send to client</b>" in h and ">Mark sent</button>" in h and "Already approved?" in h
    assert ">Record approval</button>" in h and "Urgent: release before approval" in h and "<summary>Remove</summary>" not in h
    words_ok(h)
    c.post(A + "/step/sent", data={"note": "email"})
    c.post(A + "/step/approved", data={"note": "Mr Singh, by email"})
    h = c.get(A).text
    assert "<b>Client approved</b>" in h and ">Release</button>" in h and ">Complete</button>" in h and "Issued Rev A" in h
    words_ok(h)
    c.post(A + "/step/released")
    h = c.get(A).text
    assert "Panel-saw cutting" in h and 'aria-label="About panel-saw cutting"' in h and "Joinery sheet and drilling list" in h
    words_ok(h)


def test_archived_banner_short():
    c.post("/login/dev/1")
    B = "/orders/SAMPLE-REPEAT-1"
    c.get(B)
    c.post(B + "/archive", data={"reason": "test project"})
    h = c.get(B).text
    assert "Archived</b>" in h and "test project" in h and ">Reopen</button>" in h and "It is not on the active lists" not in h
