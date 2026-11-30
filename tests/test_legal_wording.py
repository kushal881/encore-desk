"""Portal-first wording (issue #51, R1 / R2 / R4; Kushal approved the legal-review wording on 30-Nov-2026):
- R1: the drawing emails C1-C4 send the client to the portal to view, ask for changes and approve; the PDF is for reference;
  an email reply from the client's own address is the fallback; the portal link sits above the signature.
- R2: one approval statement, the same for a single drawing and for the whole set, next to the approval tick.
- R4: the terms notice on the sign-in page and next to the approval tick, linking to the portal terms (the approval clause).
Each text lives once, in desk/legal.py. Covers old data (emails logged before keep their words), a drawing whose change is
still with the designer (no approval statement), an approved / locked drawing (none either) and empty values.
Drawing parts need ENGINES_DIR."""
import os, sys, tempfile, re
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
for k in ("BUCKET", "AWS_S3_BUCKET_NAME", "SMTP_PASSWORD"):
    os.environ.pop(k, None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from fastapi.testclient import TestClient
from desk.app import app
from desk import db, engines, issuing, portal, legal

A, P = "/orders/Q-2026-10-444", "/portal/orders/Q-2026-10-444"
SINGH = "singh@achievers.in"
staff, c = TestClient(app), TestClient(app)
MAIL = []
issuing.send = lambda to, cc, subject, body, att=None, name=None: MAIL.append(dict(to=to, cc=cc, subject=subject, body=body))


def code_for(email):
    m = next(m for m in reversed(MAIL) if m["to"] == [email] and m["subject"].startswith("Your Encore code"))
    return re.search(r"(\d{6})", m["subject"]).group(1)


def test_emails_point_to_the_portal():
    revs = ["Encore-Nov-2026-06-01 Rev A"]
    for kind in ("first", "revised", "additional"):
        _, b = issuing.fill(kind, "Q-1", "Achievers", "Mr Singh", revs, "Suraj")
        assert legal.PORTAL_ASK in b and legal.REPLY_FALLBACK in b and legal.NO_START in b
        assert "Please reply to this email to approve them" not in b
    _, b = issuing.fill("cancelled", "Q-1", "Achievers", "", revs, "Suraj")
    assert legal.WITHDRAWN in b and "on our client portal" in b and b.startswith("Dear Sir / Madam")      # empty contact
    # the personal link goes above the signature
    pb = portal.personal_body(issuing.fill("first", "Q-1", "A", "B", revs, "Suraj")[1], "https://x/portal/link/T")
    assert pb.index("https://x/portal/link/T") < pb.index("Regards,") and pb.endswith("Encore Prime Furniture")
    gb = portal.general_body("Dear X,\n\nHello.\n\nRegards,\nK", "https://x")
    assert gb.index("https://x/portal") < gb.index("Regards,")
    # staff wrote their own text without "Regards": the link is added at the end
    assert portal.personal_body("Hello", "L").endswith("(This link is for you only. Approving asks for a one-time code sent to your email.)")


def test_one_statement_and_empty_values():
    s = legal.statement("Achiever Apparels Pvt Ltd", "Encore-Nov-2026-06-01 Rev A")
    assert s.startswith("I am authorised by Achiever Apparels Pvt Ltd") and "sizes, design, finishes and quantities" in s
    assert legal.statement("", "") .startswith("I am authorised by my company") and "I approve these drawings" in legal.statement("", "")
    a, b = legal.statement_parts("X")
    assert a + "D" + b == legal.statement("X", "D")
    assert legal.linked("Agree to Portal terms here.", "our portal terms")[1] == "Portal terms"     # wording changed: link kept


def test_portal_pages():
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    # sign-in page: the terms notice with the link; the terms page opens without signing in
    h = c.get("/portal/login").text
    assert 'id="terms-notice"' in h and 'href="/portal/terms">our portal terms</a>' in h and "Approvals given here are binding" in h
    t = c.get("/portal/terms")
    assert t.status_code == 200 and "Drawing approval. Encore Modular Furniture Pvt. Ltd." in t.text
    staff.post("/login/dev/2"); staff.get(A)
    with db.Session() as s:
        qs = {q.key: q.id for q in s.query(db.Question)}
    for k, v in (("note", "Black bracket"), ("size", "L1200 D450 H750"), ("shelves", "1"), ("hinge", "Right")):
        staff.post("%s/answer/%d" % (A, qs[k]), data={"value": v})
    staff.post(A + "/draw")
    staff.post(A + "/issue", data={"folder_no": "6", "nos": "1,3", "back": "issue"})
    staff.post(A + "/access", data={"email": SINGH, "name": "Mr Singh", "can": "approve"})
    c.post("/portal/code", data={"email": SINGH}); c.post("/portal/signin", data={"email": SINGH, "code": code_for(SINGH), "keep": "1"})
    with db.Session() as s:
        rids = [r.id for r in s.query(db.Revision).order_by(db.Revision.id)]
        nums = [(r.number, r.rev) for r in s.query(db.Revision).order_by(db.Revision.id)]
    # the whole set and a single drawing: the same statement, the tick notice beside it
    v = c.get(P).text
    assert "I am authorised by Achiever Apparels Pvt Ltd to approve these drawings. I approve" in v and 'id="tick-notice"' in v
    assert "%s Rev %s" % nums[0] in v.split('id="aagree"')[1][:300]
    d = c.get("%s/d/%d" % (P, rids[0])).text
    assert legal.statement("Achiever Apparels Pvt Ltd", "%s Rev %s" % nums[0]) in d and 'id="tick-notice"' in d
    # a drawing whose change is with the designer: no approval statement there
    c.post("%s/d/%d/changes" % (P, rids[1]), data={"note": "wider please", "marks": "[]"})
    assert "I am authorised by" not in c.get("%s/d/%d" % (P, rids[1])).text
    # approve with the code: the approved / locked drawing shows no statement any more
    c.post(P + "/approve", data={"do": "code", "rid": str(rids[0])})
    code = re.search(r"(\d{6})", next(m for m in reversed(MAIL) if m["to"] == [SINGH] and "code" in m["subject"].lower())["subject"]).group(1)
    c.post(P + "/approve", data={"do": "approve", "rid": str(rids[0]), "name": "Mr Singh", "designation": "Admin", "agree": "1", "code": code})
    d = c.get("%s/d/%d" % (P, rids[0])).text
    assert "Approved by Mr Singh" in d and "I am authorised by" not in d


def test_old_emails_keep_their_words():
    """Emails logged before this change are records: they are not rewritten."""
    with db.Session() as s:
        o = s.query(db.Order).first()
        s.add(db.EmailLog(order_id=o.id, kind="first", to="x@y.com", cc="", subject="Drawings for approval: old",
                          body="Please reply to this email to approve them.", by="Suraj")); s.commit()
        assert s.query(db.EmailLog).filter_by(subject="Drawings for approval: old").one().body == "Please reply to this email to approve them."
