"""Portal fixes (Kushal 8-Dec-2026, after checking the live portal):
1. the old "No change made." answer (Make Rev B with nothing accepted) is never shown to the client;
2. a change request Encore answered without a new revision is the client's again: Waiting for you, with a line saying so;
3. Messages lists a request sent without a marker, and the new decisions (Partly, Reject, Recommend) in the client's words;
4. "Handleless" in a description is a note, not the area;
5. Summary lists the number of drawings sent, not the address.
Covers old data (the old answer, an old marked request), an answer still to come, empty values. Needs ENGINES_DIR."""
import os, sys, re, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from fastapi.testclient import TestClient
from desk.app import app
from desk import db, engines, issuing, reading

REF = "Q-2026-10-444"
A, P = "/orders/" + REF, "/portal/orders/" + REF
SINGH = "singh@achievers.in"
MAIL = []
staff, cl = TestClient(app), TestClient(app)


def rev(no):
    with db.Session() as s:
        return s.query(db.Revision).join(db.OrderLine).filter(db.OrderLine.no == no).order_by(db.Revision.id.desc()).first()


def test_handleless_is_not_the_area():
    r = reading.read_line("Planter with Storage ESP 02", "Handleless\nGround floor reception")
    assert r["area"] == "Ground floor reception" and any(x["text"] == "Handleless" and x["status"] == "read" for x in r["lines"])
    assert reading.read_line("Storage", "Handleless")["area"] == ""                    # empty: no area rather than a wrong one


def test_portal_fixes(monkeypatch):
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    monkeypatch.setenv("SMTP_PASSWORD", "x")
    monkeypatch.setattr(issuing, "send", lambda to, cc, subject, body, att=None, name=None: MAIL.append(dict(to=to, subject=subject)))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    staff.post("/login/dev/1"); staff.get(A)
    with db.Session() as s:
        qs = {q.key: q.id for q in s.query(db.Question)}
    for key, val in (("note", "Black bracket"), ("size", "L1200 D450 H750"), ("shelves", "1"), ("hinge", "Right")):
        staff.post("%s/answer/%d" % (A, qs[key]), data={"value": val})
    staff.post(A + "/draw")
    staff.post(A + "/issue", data={"folder_no": "5", "back": "issue"})
    staff.post(A + "/access", data={"email": SINGH, "name": "Mr Singh", "can": "approve"})
    cl.post("/portal/code", data={"email": SINGH})
    code = re.search(r"(\d{6})", next(m for m in reversed(MAIL) if "code" in m["subject"].lower())["subject"]).group(1)
    cl.post("/portal/signin", data={"email": SINGH, "code": code, "keep": "1"})
    assert "3 drawings sent" in cl.get("/portal").text                                 # 5: no address in the Summary list
    r1, r2, r3 = rev(1), rev(2), rev(3)
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref=REF).one()
        # old data: a request answered by the old Make Rev B with nothing accepted ("No change made.", sent twice)
        a1 = db.Approval(order_id=o.id, revision_id=r1.id, outcome="changes", name="Mr Singh", email=SINGH, how="portal", note="add 3 shelves")
        # a request without a marker, not answered yet
        a2 = db.Approval(order_id=o.id, revision_id=r2.id, outcome="changes", name="Mr Singh", email=SINGH, how="portal", note="make it white")
        s.add_all([a1, a2]); s.flush()
        for _ in range(2):
            s.add(db.ClientAction(order_id=o.id, approval_id=a1.id, kind="reject", text="No change made.", by="Kushal"))
        # a marked request decided with the new Recommend
        a3 = db.Approval(order_id=o.id, revision_id=r3.id, outcome="changes", name="Mr Singh", email=SINGH, how="portal", note="[1] 4 shelves")
        s.add(a3); s.flush()
        l3 = s.query(db.OrderLine).filter_by(no=3).one()
        s.add(db.Mark(line_id=l3.id, shown="r%d" % r3.id, no=1, x=10, y=10, label="4 shelves", by="Client: Mr Singh", client_no=1, ask_id=a3.id,
                      decision="recommend", decision_text="3 shelves fit this height"))
        s.commit()
    v = cl.get("%s/d/%d" % (P, r1.id)).text
    assert "No change made" not in v and "We could not make this change" not in v       # 1
    assert "waiting for you" in v and "Encore has answered your request" in v and "will come back to you as a new revision" not in v   # 2
    v2 = cl.get("%s/d/%d" % (P, r2.id)).text
    assert "change asked" in v2 and "will come back to you as a new revision" in v2       # not answered yet: still with Encore
    m = cl.get(P + "/messages").text
    assert "You have not asked for any changes" not in m                                  # 3
    assert "add 3 shelves" in m and "make it white" in m and "Waiting for Encore" in m
    assert "Encore answered: the drawing stays as it is" in m and "point 1: add 3 shelves" not in m   # answered (old empty answer)
    assert "We recommend: 3 shelves fit this height" in m and m.count("4 shelves") == 1   # an old marked request is not listed twice
    o_ = cl.get(P).text
    assert "2 waiting for you" in o_ or "Waiting for you" in o_
