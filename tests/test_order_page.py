"""Order page fixes (issue #69; since #84 the Products tab replaces the Drawings menu): no tab per product (Product N, never Drawing N), search
boxes that filter as you type and show everything when cleared, and the checklist chip in the same action words as the
"What to do next" bar. Drawing parts need ENGINES_DIR."""
import os, sys, tempfile, re
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from fastapi.testclient import TestClient
from desk.app import app, load, guide
from desk import db, engines
from desk.checklist import steps, summary

A = "/orders/Q-2026-10-444"
c = TestClient(app)
c.post("/login/dev/1")


def chip(html):
    m = re.search(r"Step (\d+) of (\d+) · ([^<]+)</span>", html)
    return m.group(3).strip() if m else ""


def nav(html):
    return html.split('aria-label="This order"', 1)[1].split("</nav>", 1)[0]


def test_drawings_menu_twelve_products():
    """An order with 12 drawn products: one Products tab (12), 'Product N' with a status each, no 'Drawing N' tabs."""
    c.get(A)
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref="Q-2026-10-444").one()
        first = s.query(db.OrderLine).filter_by(order_id=o.id).order_by(db.OrderLine.no).first()
        for no in range(4, 13):
            s.add(db.OrderLine(order_id=o.id, no=no, name="Pedestal %d (450 x 600)" % no, qty=1))
        s.commit()
        for l in s.query(db.OrderLine).filter_by(order_id=o.id):
            if l.drawing is None:
                l.drawing = db.Drawing(status="preview", engine_version="v11", spec={}, files={})
        s.query(db.OrderLine).filter_by(order_id=o.id, no=12).one().drawing.status = "failed"
        s.commit()
    n = nav(c.get(A).text)
    assert ">Drawings</a>" in n and not re.search(r">Drawing \d+<", n) and "Product 12" not in n
    p = c.get(A + "/products").text
    assert "Product 1 · " in p and "Product 12 · Pedestal 12" in p and "To check" in p
    v = c.get(A + "/view/2").text
    assert "Product 2 · 2 of 12 drawn" in v and "Drawing 2 of" not in v                 # the viewer: which product is open
    assert 'data-ptab="chat"' in v and 'data-ptab="details"' in v and '<div id="pdetails" hidden' in v   # v5 N18: Chat | Details
    assert "Description lines" in v and ("Edit details" in v or "Answer " in v)


def test_status_chips_issued_approved_changes():
    """Issued, Approved and Changes asked show in the menu (approved / locked and client-changes cases)."""
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref="Q-2026-10-444").one()
        ls = {l.no: l for l in s.query(db.OrderLine).filter_by(order_id=o.id)}
        for no in (1, 2, 3):
            l = ls[no]
            r = db.Revision(line_id=l.id, number="Encore-Nov-2026-09-%02d" % no, rev="A", engine_version="v11", spec={"model": None}, files={})
            s.add(r); s.flush()
            l.drawing.spec, l.drawing.engine_version, l.drawing.made_at = {"model": None}, "v11", r.issued_at
            if no == 2:
                s.add(db.Approval(order_id=o.id, revision_id=r.id, outcome="approved", name="Mr Singh", how="email"))
            if no == 3:
                s.add(db.Approval(order_id=o.id, revision_id=r.id, outcome="changes", name="Mr Singh", how="portal", note="wider"))
        s.commit()
    n = c.get(A + "/products").text
    row = lambda no: re.search(r'class="prow" role="row"[^>]*data-text="%d .*?</div>' % no, n, re.S).group(0)
    assert "Issued" in row(1) and "Rev A" in row(1)
    assert "Approved" in row(2) and "Changes asked" in row(3)


def test_search_clears_and_live():
    """Clearing the search shows all projects at once; the boxes filter as you type (data-live) on desk and portal."""
    c.get("/orders/SAMPLE-REPEAT-1")
    h = c.get("/projects?q=SAMPLE").text
    assert "SAMPLE-REPEAT-1" in h and "Q-2026-10-444" not in h
    h = c.get("/projects?q=").text
    assert "SAMPLE-REPEAT-1" in h and "Q-2026-10-444" in h
    assert 'type="search" data-live id="q"' in h and "desk-live-search" in h
    n = c.get("/new").text
    assert n.count("data-live id=") == 1 and "data-qsearch" in n                    # quotation box: live results (issue #86)
    portal_past = open(os.path.join(os.path.dirname(__file__), "..", "desk", "templates", "portal", "past.html")).read()
    assert "data-live" in portal_past


def test_chip_matches_next_step_bar():
    """The chip names the current step as an action, in the next-step bar's words; ticked steps keep the past tense."""
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    ref = "SAMPLE-REPEAT-1"
    o = load(ref)
    q = sum(l.open_count for l in o.lines)
    if q:
        h = c.get("/orders/" + ref).text
        assert chip(h) == guide(o)["title"] == "Answer %d question%s" % (q, "" if q == 1 else "s")
        assert "All questions answered" not in h.split("Order checklist", 1)[1].split("</summary>", 1)[0]
        with db.Session() as s:
            for qq in s.query(db.Question).join(db.OrderLine).join(db.Order).filter(db.Order.source_ref == ref):
                qq.answer = (qq.options or ["1"])[0]; qq.answered_by = "Kushal Singhal"; qq.answered_at = db.now()
            s.commit()
    o = load(ref)
    assert chip(c.get("/orders/" + ref).text) == guide(o)["title"] == "Draw the previews"
    c.post("/orders/%s/draw" % ref)
    h = c.get("/orders/" + ref).text
    items = steps(load(ref))
    assert next(x for x in items if x["title"] == "All questions answered")["state"] == "done"
    assert "All questions answered" in h                                                   # ticked steps: past tense
    assert chip(h) == summary(items)[0]["action"] and chip(h) != summary(items)[0]["title"]
    if summary(items)[0]["state"] != "blocked":                                          # a blocked step shows red, with its reason
        assert chip(h) == guide(load(ref))["title"]                                     # same words as the next-step bar


def test_old_order_unchanged():
    """An order with nothing drawn: no product menu, the Products tab still there; the other tabs are as before."""
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref="SAMPLE-REPEAT-1").one()
        for l in s.query(db.OrderLine).filter_by(order_id=o.id):
            if l.drawing:
                s.delete(l.drawing)
        s.commit()
    n = nav(c.get("/orders/SAMPLE-REPEAT-1").text)
    assert "drawmenu" not in n and "Client approval" in n and "Order and payments" in n and ">Drawings</a>" in n


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))


def test_open_questions_as_pins_on_the_drawing():
    """v5 N18: a question still open shows as a blue ? pin on its part (the N17 spot); answered questions, drawings without a
    part map (old data) and the production view show none."""
    import json, os
    with db.Session() as s:
        o = s.query(db.Order).filter_by(source_ref="Q-2026-10-444").one()
        l = s.query(db.OrderLine).filter_by(order_id=o.id, no=2).one()
        pm = os.path.join(os.environ["FILES_DIR"], "pm2.json")
        json.dump({"parts": [dict(part="shelf1", view="front", box=[0.3, 0.4, 0.5, 0.42], outline=[], order=1),
                             dict(part="side_L", view="front", box=[0.25, 0.2, 0.27, 0.7], outline=[], order=0)]}, open(pm, "w"))
        if l.drawing is None:
            l.drawing = db.Drawing(status="preview", engine_version="v11", spec={}, files={})
        l.drawing.files = dict(l.drawing.files or {}, parts=pm)
        for r in l.revisions:                                                       # the page shows the issued revision (earlier test)
            r.files = dict(r.files or {}, parts=pm)
        q = s.query(db.Question).filter_by(line_id=l.id, key="shelves").first() or db.Question(line_id=l.id, key="shelves", text="How many shelves inside?", options=["1", "2"])
        q.answer = ""; s.add(q); s.commit()
        qid = q.id
    v = c.get(A + "/view/2").text
    assert 'class="pin qpin"' in v and "Question: How many shelves inside?" in v and 'href="%s/specify/2#questions"' % A in v
    assert "Shelf (front view)" in v
    assert 'class="pin qpin"' not in c.get(A + "/view/2?mode=prod").text            # production view: none
    with db.Session() as s:
        s.get(db.Question, qid).answer = "2"; s.commit()
    assert "Question: How many shelves inside?" not in c.get(A + "/view/2").text      # answered: no pin
    with db.Session() as s:
        l = s.query(db.OrderLine).join(db.Order).filter(db.Order.source_ref == "Q-2026-10-444", db.OrderLine.no == 2).one()
        s.get(db.Question, qid).answer = ""
        l.drawing.files = {k: v_ for k, v_ in (l.drawing.files or {}).items() if k != "parts"}
        for r in l.revisions:
            r.files = {k: v_ for k, v_ in (r.files or {}).items() if k != "parts"}
        s.commit()
    assert 'class="pin qpin"' not in c.get(A + "/view/2").text                        # old drawing, no part map: none
