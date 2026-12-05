"""v5 N12 (desk Client approval): tiles and filters, the rule 'production can start once every drawing is approved', one
drawing's points with Accept / Don't accept / Edit / ticked, Make Rev B only when all are decided (accepted points go to the
change panel, the reason for the others to the client), and Record an approval (drawings ticked, who, proof needed).
Covers old data (a change request without marks), an approved drawing (no decisions), empty values (nothing ticked, no
proof, empty edit, no reason). Needs ENGINES_DIR."""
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
from desk import db, engines, clients as cl

c = TestClient(app)
A = "/orders/Q-2026-10-444"


def rev(no):
    with db.Session() as s:
        return s.query(db.Revision).join(db.OrderLine).filter(db.OrderLine.no == no).order_by(db.Revision.id.desc()).first()


def card(no):
    return next(x for x in cl.cards(appmod.load("Q-2026-10-444")) if x["l"].no == no)


def test_client_approval(monkeypatch):
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    c.post("/login/dev/1"); c.get(A)
    with db.Session() as s:
        qs = {q.key: q.id for q in s.query(db.Question)}
    for key, val in (("note", "Black bracket"), ("size", "L1200 D450 H750"), ("shelves", "1"), ("hinge", "Right")):
        c.post("%s/answer/%d" % (A, qs[key]), data={"value": val})
    c.post(A + "/draw")
    c.post(A + "/issue", data={"folder_no": "5", "back": "issue"})
    v = c.get(A + "/review").text
    assert "Production can start once the client approves every drawing" in v and "Record an approval" in v
    # Record an approval: nothing ticked / no proof refused; then product 1 approved with proof
    r1 = rev(1)
    r = c.post(A + "/review/record", data={"name": "Mr Singh", "how": "email"}, follow_redirects=False)
    assert "Tick+the+drawings" in unquote(r.headers["location"]) or "Tick the drawings" in unquote(r.headers["location"])
    r = c.post(A + "/review/record", data={"rid": str(r1.id), "name": "Mr Singh", "how": "email"}, follow_redirects=False)
    assert "proof" in unquote(r.headers["location"]).lower()
    c.post(A + "/review/record", data={"rid": str(r1.id), "name": "Mr Singh", "how": "email"}, files={"proof": ("ok.eml", b"Approved", "message/rfc822")})
    assert card(1)["status"] == "approved"
    # a change request on product 2 with three points
    r2 = rev(2)
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref="Q-2026-10-444").one()
        l2 = s.query(db.OrderLine).filter_by(no=2).one()
        ap = db.Approval(order_id=o.id, revision_id=r2.id, outcome="changes", name="Mr Singh", how="portal", note="see my points", by="Portal")
        s.add(ap); s.flush()
        for k, t in enumerate(["2 shelves", "Hinge on the left", "Black handles"], 1):
            s.add(db.Mark(line_id=l2.id, shown="r%d" % r2.id, no=k, x=20 * k, y=40, label=t, by="Client: Mr Singh", client_no=k, ask_id=ap.id))
        s.commit(); aid = ap.id
        mids = [m.id for m in s.query(db.Mark).filter_by(ask_id=aid).order_by(db.Mark.client_no)]
    v = c.get(A + "/review?f=changes").text
    assert "3 changes asked" in v and "/review/%d" % aid in v
    v = c.get("%s/review/%d" % (A, aid)).text
    assert "3 to decide" in v and "Accept change" in v and "Select all" in v
    r = c.post("%s/review/%d/rev" % (A, aid), follow_redirects=False)                 # not all decided
    assert "Decide" in unquote(r.headers["location"])
    r = c.post("%s/review/%d/decide" % (A, aid), data={"ids": "", "decision": "accepted"}, follow_redirects=False)
    assert "Tick" in unquote(r.headers["location"])
    c.post("%s/review/%d/decide" % (A, aid), data={"ids": "%d,%d" % (mids[0], mids[1]), "decision": "accepted"})
    r = c.post("%s/review/%d/decide" % (A, aid), data={"ids": str(mids[1]), "decision": "edited", "text": "  "}, follow_redirects=False)
    assert "empty" in unquote(r.headers["location"])
    c.post("%s/review/%d/decide" % (A, aid), data={"ids": str(mids[1]), "decision": "edited", "text": "Hinge on the left side"})
    c.post("%s/review/%d/decide" % (A, aid), data={"ids": str(mids[2]), "decision": "not"})
    v = c.get("%s/review/%d" % (A, aid)).text
    assert "All decided" in v and "Accepted with your edit" in v and "Not accepted" in v
    r = c.post("%s/review/%d/rev" % (A, aid), data={"why": ""}, follow_redirects=False)    # a reason is needed
    assert "why" in unquote(r.headers["location"]).lower() or "Say" in unquote(r.headers["location"])
    r = c.post("%s/review/%d/rev" % (A, aid), data={"why": "Handles stay aluminium as quoted"}, follow_redirects=False)
    assert r.status_code == 303 and "/view/2" in unquote(r.headers["location"])
    with db.Session() as s:
        acts = [(a.kind, a.text) for a in s.query(db.ClientAction).filter_by(approval_id=aid)]
    assert any(k == "applied" and "2 shelves" in t and "Hinge on the left side" in t for k, t in acts)
    assert any(k == "reply" and "Handles stay aluminium" in t for k, t in acts)
    # old data: a change request with no marks still opens
    r3 = rev(3)
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref="Q-2026-10-444").one()
        ap3 = db.Approval(order_id=o.id, revision_id=r3.id, outcome="changes", name="Mr Singh", how="", note="Old request: 2 shelves")
        s.add(ap3); s.commit(); a3 = ap3.id
    assert "without marking the drawing" in c.get("%s/review/%d" % (A, a3)).text
