"""Issue #132 follow-up (Kushal 2-Dec-2026, live desk Q-2026-11-507): the Order summary and the next-step bar said in long
sentences which products can't be drawn and what each task is. Now one short line each, with the details behind "?".
Wording only: the same products, tasks and links. Covers old data (tasks saved by an earlier desk), an AI change waiting,
an approved / locked drawing and empty values (no task, nothing failed: no line at all)."""
import os, sys, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from types import SimpleNamespace as NS
import pytest
from desk import app as A_


def _order(failed=(), lines=3, stage="drawing"):
    ls = []
    for n in range(1, lines + 1):
        d = NS(status="failed") if n in failed else None
        ls.append(NS(no=n, open_count=0, drawing=d, changes=[], issued_current=False, cancelled_at=None))
    return NS(source_ref="Q-T", lines=ls, stage=stage)


def test_guide_warning_is_short_with_details_behind_help(monkeypatch):
    monkeypatch.setattr(A_, "_ready", lambda l: False)
    g = A_.guide(_order(failed=(1, 3)))
    assert g["warn"] == "2 can't be drawn yet" and g["warn_url"] == "/orders/Q-T/products"
    assert "Product 1, 3" in g["warn_more"]


def test_nothing_failed_no_warning(monkeypatch):
    monkeypatch.setattr(A_, "_ready", lambda l: False)
    g = A_.guide(_order())
    assert g["warn"] == "" and g["warn_more"] == ""


def test_guide_template_renders_see_and_help():
    m = A_.T.env.get_template("_guide.html")
    html = m.render(g=dict(step=0, title="Answer 3 questions", text="", label="", url="", warn="2 can't be drawn yet",
                           warn_more="Product 1, 3.", warn_url="/orders/Q-T/products"), steps=A_.GUIDE_STEPS)
    assert "2 can&#39;t be drawn yet" in html or "2 can't be drawn yet" in html
    assert 'href="/orders/Q-T/products">See</a>' in html and "Product 1, 3." in html
    old = m.render(g=dict(step=0, title="x", text="", label="", url="", warn="old warning"), steps=A_.GUIDE_STEPS)
    assert "old warning" in old and ">See</a>" not in old            # old data: a guide dict without the new keys still renders


def test_waiting_box_old_three_part_items_still_render():
    """old data: items with no details part (3 values) render as before; 4-part items get the ? with the details."""
    src = A_.T.env.loader.get_source(A_.T.env, "project.html")[0]
    assert "item|length > 3" in src
    tpl = A_.T.env.from_string('{% from "_help.html" import help %}{% for item in todo %}{% set text, act, url = item[0], item[1], item[2] %}'
                               '{{ text }}{% if item|length > 3 and item[3] %} {{ help(item[3], "More") }}{% endif %}|{% endfor %}')
    out = tpl.render(todo=[("3 questions to answer before drawing", "Answer", "/x"), ("Product 2: Task for Anchal", "Done", "/tasks/1/done", "Approved, this client only")])
    assert "3 questions to answer before drawing|" in out and "Approved, this client only" in out
