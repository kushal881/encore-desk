"""v5 N30 (Kushal 8-Dec-2026): the client's change request answered in the product chat. Bell and Client approval tab open
it; per point Accept / Partly / Reject / Recommend; Send to client issues the next revision when a point is accepted (a waiting
change is accepted first) or sends the answers only; the client's portal chat shows the answers. The Client approvals box
under Project details is gone. Covers: old data (old decisions, a request without markers), a change still waiting, an
approved drawing, empty values (no reason). The last open question answered anywhere redraws by itself. Needs ENGINES_DIR."""
import os, sys, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from urllib.parse import unquote
from fastapi.testclient import TestClient
import desk.app as appmod
from desk.app import app
from desk import db, engines, issuing, clients as cl, portal

c = TestClient(app)
REF = "Q-2026-10-444"
A = "/orders/" + REF
CLIENT = "singh@achievers.in"


def rev(no):
    with db.Session() as s:
        return s.query(db.Revision).join(db.OrderLine).filter(db.OrderLine.no == no).order_by(db.Revision.id.desc()).first()


def card(no):
    return next(x for x in cl.cards(appmod.load(REF)) if x["l"].no == no)


def msg(r):
    return unquote(r.headers["location"]).replace("+", " ")


def test_client_chat(monkeypatch):
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    sent = []
    monkeypatch.setenv("SMTP_PASSWORD", "x")
    monkeypatch.setattr(issuing, "send", lambda to, cc, subject, body, att=None, name=None: sent.append((to, subject)))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)              # the desk's own change rules stand in for the AI
    c.post("/login/dev/1"); c.get(A)
    with db.Session() as s:
        qs = {q.key: q.id for q in s.query(db.Question)}
    for key, val in (("note", "Black bracket"), ("size", "L1200 D450 H750"), ("shelves", "1"), ("hinge", "Right")):
        c.post("%s/answer/%d" % (A, qs[key]), data={"value": val})
    c.post(A + "/draw")
    c.post(A + "/issue", data={"folder_no": "5", "back": "issue"})
    c.post(A + "/access", data={"email": CLIENT, "name": "Mr Singh", "can": "approve"})
    # approved drawing: nothing to decide
    c.post("%s/answer-from-client/%d" % (A, rev(1).id), data={"outcome": "approved", "name": "Mr Singh", "how": "phone", "note": "ok"})
    assert 'id="client"' not in c.get(A + "/view/1").text
    assert c.post("%s/client/%d/point" % (A, card(1)["ap"].id), data={"mid": 0, "decision": "accepted"}).status_code == 400
    # product 2: two points from the portal
    r2 = rev(2)
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref=REF).one()
        l2 = s.query(db.OrderLine).filter_by(no=2).one()
        ap = db.Approval(order_id=o.id, revision_id=r2.id, outcome="changes", name="Mr Singh", email=CLIENT, how="portal", note="see points", by="Portal: " + CLIENT)
        s.add(ap); s.flush()
        for k, t in enumerate(["Make it 1050 long", "Add 3 shelves"], 1):
            s.add(db.Mark(line_id=l2.id, shown="r%d" % r2.id, no=k, x=30 * k, y=40, label=t, by="Client: Mr Singh", client_no=k, ask_id=ap.id))
        s.commit(); aid = ap.id
        m1, m2 = [m.id for m in s.query(db.Mark).filter_by(ask_id=aid).order_by(db.Mark.client_no)]
    # the bell and the Client approval tab open the product chat; the Project details box is gone
    c.get("/")
    with db.Session() as s:
        n = s.query(db.Notification).filter_by(source="client:%d" % aid).first()
    assert n is not None and n.url == A + "/view/2#client"
    assert "/view/2#client" in c.get(A + "/review").text
    assert "Client approvals" not in c.get(A + "/work").text
    h = c.get(A + "/view/2").text
    assert 'id="client"' in h and "2 to decide" in h and "Send to client" in h and "Make it 1050 long" in h
    # empty values: send before deciding; Reject without a reason
    assert "Decide every point first" in msg(c.post("%s/client/%d/send" % (A, aid), follow_redirects=False))
    assert "Why not: write it first" in msg(c.post("%s/client/%d/point" % (A, aid), data={"mid": m1, "decision": "rejected", "text": " "}, follow_redirects=False))
    c.post("%s/client/%d/point" % (A, aid), data={"mid": m1, "decision": "accepted"})
    c.post("%s/client/%d/point" % (A, aid), data={"mid": m2, "decision": "recommend", "text": "2 shelves fit better at this height"})
    h = c.get(A + "/view/2").text
    assert "All decided" in h and "Client will see" in h and "We recommend: 2 shelves fit better" in h and "Goes out as Rev B" in h
    # accepted but the drawing not changed yet: refused
    assert "same as Rev A" in msg(c.post("%s/client/%d/send" % (A, aid), follow_redirects=False))
    # the change made in the chat, still waiting (not Accepted): Send accepts it, issues Rev B and emails the client
    c.post(A + "/view/2/ai", data={"text": "Product 2: make it 1050 long"})
    assert appmod.load(REF).lines[1].ai_waiting
    r = c.post("%s/client/%d/send" % (A, aid), follow_redirects=False)
    assert "Sent to the client as Rev B" in msg(r), msg(r)
    assert rev(2).rev == "B" and rev(2).spec["model"]["L"] == 1050 and sent and sent[-1][0] == [CLIENT]
    assert not card(2)["open"] and 'id="client"' not in c.get(A + "/view/2").text
    d2 = next(d for d in portal.drawings(appmod.load(REF)) if d["l"].no == 2)
    ev = " ".join(e.get("text") or "" for e in portal.chat_events(d2))
    assert "[1] Accepted." in ev and "[2] We recommend: 2 shelves fit better" in ev
    # product 3: a request without markers (phone): one decision, Reject -> answers only, no new revision
    c.post("%s/answer-from-client/%d" % (A, rev(3).id), data={"outcome": "changes", "name": "Mr Singh", "how": "phone", "note": "Hinge on the left please"})
    a3 = card(3)["ap"].id
    assert "Hinge on the left please" in c.get(A + "/view/3").text
    c.post("%s/client/%d/point" % (A, a3), data={"mid": 0, "decision": "rejected", "text": "The wall is on the left, so the hinge stays right"})
    assert "No new revision" in msg(c.post("%s/client/%d/send" % (A, a3), follow_redirects=False))
    assert rev(3).rev == "A" and not card(3)["open"] and appmod.load(REF).client_open == 0
    d3 = next(d for d in portal.drawings(appmod.load(REF)) if d["l"].no == 3)
    assert [x.kind for x in d3["replies"]] == ["answered"] and "hinge stays right" in d3["replies"][0].text
    # old data: points decided before (v5 N12: accepted / not, no reason) count as decided
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref=REF).one()
        l1 = s.query(db.OrderLine).filter_by(no=1).one()
        r1 = rev(1)
        ap = db.Approval(order_id=o.id, revision_id=r1.id, outcome="changes", name="Mr Singh", how="portal", note="old")
        s.add(ap); s.flush()
        s.add(db.Mark(line_id=l1.id, shown="r%d" % r1.id, no=9, x=10, y=10, label="Old point", by="Client: Mr Singh", client_no=1, ask_id=ap.id, decision="not"))
        s.commit()
    h = c.get(A + "/view/1").text
    assert "All decided" in h and "Not done." in h


def test_last_answer_redraws(monkeypatch):
    """The last open question answered from anywhere (not only on the drawing): the drawing updates by itself."""
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    with db.Session() as s:
        l2 = s.query(db.OrderLine).filter_by(no=2).one()
        before = l2.drawing.made_at
        q = db.Question(line_id=l2.id, key="note2", text="Any note?", options=[])
        s.add(q); s.commit(); qid = q.id
    c.post("%s/answer/%d" % (A, qid), data={"value": "None"})
    with db.Session() as s:
        after = s.query(db.OrderLine).filter_by(no=2).one().drawing.made_at
    assert after != before
