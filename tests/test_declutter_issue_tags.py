"""Issue #132 follow-up (Kushal 2-Dec-2026, live desk Q-2026-11-507 Issue drawings): the "Not ready" list repeated whole sentences
("finishes not set (laminate, fabric). Answer them on Specify before issuing") for every product. Now each tag is "Product 1: finishes",
the full reason is the tag's tooltip, and the screen's name is "Fill in product details" everywhere (not "Specify").
Covers old data (a reason from a newer or older rule still shows), an AI change waiting ("accept or undo"), an approved / locked
drawing ("locked") and empty values."""
import os, sys, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from desk.app import short_why, T


@pytest.mark.parametrize("why,short", [
    ("finishes not set (laminate, fabric). Answer them in Fill in product details before issuing", "finishes"),
    ("questions to answer", "questions"),
    ("it could not be drawn", "can't be drawn"),
    ("the bridge drawing needs the hand check: Checked by hand (clash, sizes, true view)", "hand check"),
    ("Accept or Undo the change first", "accept or undo"),
    ("approved by the client, locked", "locked"),
    ("it was drawn with engines v40; the approved engines are now v59. Draw the preview again before issuing", "draw again (new version)"),
    ("the parts the AI drew need the hand check: Checked by hand (clash, sizes, true view)", "hand check"),          # v5 N01 wording
    ("the AI drawing failed its automatic checks: sizes. Make it again", "AI checks failed"),
    ("it was drawn with drawing version v40; the desk now draws with v59. Draw the preview again before sending", "draw again (new version)"),
    ("a change request is waiting for yes or no", "change to confirm"),
    ("a sketch size is not ticked", "a sketch size is not ticked"),
    ("some much longer reason from a newer rule that nobody shortened yet. More", "some much longer reason…"),
    ("", ""),
    (None, ""),
])
def test_short_why(why, short):
    assert short_why(why) == short


def test_tag_shows_short_with_full_reason_as_tooltip():
    from types import SimpleNamespace as N
    src = T.env.loader.get_source(T.env, "issue.html")[0]
    assert src.count('title="{{ why }}">Product {{ l.no }}: {{ short_why(why) }}') == 1     # v5 N05: shown once, under "Why not ready"
    out = T.env.from_string('{% for l, why in not_ready %}<span class="tag ask" title="{{ why }}">Product {{ l.no }}: {{ short_why(why) }}</span>{% endfor %}').render(
        not_ready=[(N(no=1), "finishes not set (laminate, fabric). Answer them in Fill in product details before issuing")])
    assert ">Product 1: finishes</span>" in out and 'title="finishes not set (laminate, fabric).' in out
