"""v5 N16: data saved by earlier desk versions keeps working under the v5 words.
One quotation is set up the way earlier versions saved it, every case at once:
- Product 1: issued and approved by the client on an old version name ("approval 3 (01 Oct 2026)") - locked.
- Product 2: a drawing uploaded by hand under the old BRIDGE marking, not yet checked by hand.
- Product 3: a preview drawn on an older engine version, with an AI change left waiting (Accept / Undo not pressed).
- An empty value: a line set aside with no reason, no areas anywhere.
Every main screen opens, shows the new words (To check, AI drew parts, Approved ...) and never an old status word; the
waiting AI change can still be undone; old not-ready reasons keep their short tags. Needs ENGINES_DIR for the drawings."""
import os, sys, tempfile, re
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from fastapi.testclient import TestClient
from desk.app import app, load, short_why, _why_not_ready
from desk import db, engines
from desk.products import rows_for

REF = "Q-2026-10-444"
A = "/orders/" + REF
c = TestClient(app)
c.post("/login/dev/1")
OLD_WORDS = re.compile(r">[^<]*\b(BRIDGE|Bridge|AI waiting|Your review|Could not draw|Ready to issue)\b[^<]*<")
S = {}


def visible(html):
    """The page without its scripts and styles (old words may live in code; only what people read counts)."""
    return re.sub(r"<(script|style)\b.*?</\1>", "", html, flags=re.S)


@pytest.fixture(scope="module", autouse=True)
def old_quotation():
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    c.get(A)
    for _ in range(4):                                              # answer every question with its first option
        with db.Session() as s:
            qs = [(q.id, (q.options or ["1"])[0]) for q in s.query(db.Question).join(db.OrderLine).join(db.Order)
                  .filter(db.Order.source_ref == REF) if not q.answer]
        if not qs:
            break
        for qid, v in qs:
            c.post("%s/answer/%d" % (A, qid), data={"value": v})
    c.post(A + "/draw")
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref=REF).one()
        ls = {l.no: l for l in s.query(db.OrderLine).filter_by(order_id=o.id)}
        if len(ls) < 3 or any(ls[n].drawing is None or ls[n].drawing.status == "failed" for n in (1, 2, 3)):
            pytest.skip("the sample products could not be drawn with these engines")
        d1 = ls[1].drawing                                          # 1: approved on an old version name
        r = db.Revision(line_id=ls[1].id, number="Encore-Oct-2026-09-01", rev="A", engine_version="approval 3 (01 Oct 2026)",
                        spec=d1.spec, files=d1.files, issued_by="old desk")
        s.add(r); s.flush()
        d1.made_at = r.issued_at
        s.add(db.Approval(order_id=o.id, revision_id=r.id, outcome="approved", name="Mr Singh", how="email", by="old desk"))
        d2 = ls[2].drawing                                          # 2: uploaded under the old BRIDGE marking
        d2.engine_version, d2.spec = "BRIDGE", dict(d2.spec or {}, bridge={"upload": 1, "request": 0})
        d3 = ls[3].drawing                                          # 3: older engine version + an AI change waiting
        d3.engine_version = "v9"
        t = db.AiTurn(line_id=ls[3].id, shown="d%d" % d3.id, typed="2 shelves", kind="change", said="Shelves 2",
                      status="trial", values={"model.shelves": 2}, by="old desk")
        s.add(t)
        s.add(db.NoDrawingLine(order_id=o.id, no=99, name="Installation and transport", qty=1, reason="", by=""))   # empty value
        s.commit()
        S["turn"] = t.id
    yield


@pytest.mark.parametrize("path", ["/", "/projects", A, A + "/work", A + "/products", A + "/issue",
                                  A + "/view/1", A + "/view/2", A + "/view/3", A + "/specify/2"])
def test_every_screen_opens_in_the_new_words(path):
    r = c.get(path)
    assert r.status_code == 200, (path, r.status_code)
    h = visible(r.text)
    m = OLD_WORDS.search(h)
    assert not m, (path, m and m.group(0))


def test_statuses_read_in_the_new_words():
    by = {r["no"]: r for r in rows_for(load(REF))}
    assert by[1]["text"] == "Approved" and not by[1]["pick"]                    # locked stays locked
    assert by[2]["bridge"] and by[2]["by"] == "AI" and by[2]["text"] in ("To check", "Ready")
    assert by[3]["key"] == "ai" and by[3]["text"] == "AI change waiting"
    assert by[99]["text"] == "No drawing · set aside"                          # empty reason
    h = visible(c.get(A + "/products").text)
    assert "AI drew parts" in h and "To check" in h and "Approved" in h


def test_old_bridge_needs_the_hand_check_in_plain_words():
    l2 = next(l for l in load(REF).lines if l.no == 2)
    why = _why_not_ready(l2)
    assert why.startswith("the parts the AI drew need the hand check") and short_why(why) == "hand check"
    v = visible(c.get(A + "/view/2").text)
    assert "Hand check needed" in v and "AI drew parts" in v


def test_old_reasons_keep_their_short_tags():
    assert short_why("the bridge drawing needs the hand check: Checked by hand (clash, sizes, true view)") == "hand check"
    assert short_why("the AI bridge drawing failed its automatic checks: x. Make it again") == "AI checks failed"
    assert short_why("it was drawn with engines v40; the approved engines are now v59. Draw the preview again") == "draw again (new version)"


def test_ai_change_left_waiting_can_still_be_undone():
    v = c.get(A + "/view/3").text
    assert "/ai/%d/undo" % S["turn"] in v or "/ai/%d/drop/" % S["turn"] in v
    r = c.post("%s/view/3/ai/%d/undo" % (A, S["turn"]), follow_redirects=False)
    assert r.status_code in (200, 303)
    with db.Session() as s:
        assert s.get(db.AiTurn, S["turn"]).status in ("undone", "withdrawn")
    assert c.get(A + "/view/3").status_code == 200


def test_approved_old_version_still_opens_and_never_changes():
    with db.Session() as s:
        r = s.query(db.Revision).filter_by(number="Encore-Oct-2026-09-01").one()
        rid, before = r.id, dict(r.files or {})
    v = c.get("%s/view/1?rev=%d" % (A, rid))
    assert v.status_code == 200 and not OLD_WORDS.search(visible(v.text))
    c.post(A + "/draw")                                                         # drawing again never touches it
    with db.Session() as s:
        r = s.get(db.Revision, rid)
        assert r.engine_version == "approval 3 (01 Oct 2026)" and dict(r.files or {}) == before


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
