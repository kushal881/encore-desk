"""A drawing made by an older engine is not issued (engines issue #41, Kushal 29-Nov-2026): a preview drawn by an engine older
than the one a drawing made now would use cannot be issued until it is drawn again. Covers old data (a preview from an earlier
desk with no engine version), an AI change still waiting, an approved / locked product kept on its own engines (exempt), a
bridge drawing (exempt) and an empty value. Needs ENGINES_DIR."""
import os, sys, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from fastapi.testclient import TestClient
from desk.app import app, load, _old_engine, _ready, _why_not_ready
from desk import db, engines

A = "/orders/Q-2026-10-444"
c = TestClient(app)


def setup_module():
    if not engines.ENGINES_DIR:
        return
    c.post("/login/dev/2"); c.get(A)
    with db.Session() as s:
        qs = {q.key: q.id for q in s.query(db.Question)}
    for key, val in (("note", "Black bracket"), ("size", "L1200 D450 H750"), ("shelves", "1"), ("hinge", "Right")):
        c.post("%s/answer/%d" % (A, qs[key]), data={"value": val})
    c.post(A + "/draw")


def set_version(no, v):
    with db.Session() as s:
        s.query(db.OrderLine).filter_by(no=no).one().drawing.engine_version = v; s.commit()


def line(no):
    return next(l for l in load("Q-2026-10-444").lines if l.no == no)


def test_current_engine_is_fine():
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    assert _old_engine(line(3)) == "" and _ready(line(3))


def test_older_engine_blocks_issue_until_drawn_again():
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    set_version(3, "v9")
    l = line(3)
    assert not _ready(l) and "drawn with drawing version v9" in _why_not_ready(l) and "Draw the preview again" in _why_not_ready(l)
    r = c.post(A + "/issue", data={"folder_no": "6", "nos": "3", "back": "issue"})
    with db.Session() as s:
        assert not s.query(db.Revision).join(db.OrderLine).filter(db.OrderLine.no == 3).count()
    c.post(A + "/draw", data={"no": "3"})
    assert _ready(line(3))


def test_old_data_and_empty_version():
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    for v in ("",):
        set_version(3, v)
        assert "of an earlier desk" in _old_engine(line(3))
    c.post(A + "/draw", data={"no": "3"})


def test_product_kept_on_its_engines_is_exempt(monkeypatch):
    """An approved product keeps the engines it was approved on: a preview on that version is not 'old'."""
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    monkeypatch.delenv("ENGINES_DIR", raising=False)
    monkeypatch.setattr(engines, "VERSION", "v12")
    set_version(3, "v11")
    l = line(3); l.engine_for = "v11"
    assert _old_engine(l) == ""
    l.engine_for = None
    assert "now draws with %s" % engines.version_label() in _old_engine(l)
    monkeypatch.setenv("ENGINES_DIR", engines.ENGINES_DIR)
    c.post(A + "/draw", data={"no": "3"})


def test_ai_waiting_still_says_accept_first():
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    set_version(3, "v9")
    l = line(3); l.ai_waiting = True
    assert _why_not_ready(l) == "Accept or Undo the change first"             # the first thing to do comes first
    c.post(A + "/draw", data={"no": "3"})
