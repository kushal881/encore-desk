"""Engines #68 (open storage, Kushal 5-Dec-2026) and #63 (drawers over shutters, Kushal 2-Dec-2026) used by the desk.
Open storage: compartments so every clear shelf span is at most 1000; shelves so the openings are about 330 high (files), unless
the description or an answer gives the count. Drawers over shutters: as many drawers as shutters (or "drawers over shutters")
= the console, one drawer over one shutter per bay (or a pair). Older approved engines without these templates: open storage
is not drawn as a shutter cabinet (asked as before), drawers + shutters side by side as before.
Covers old data (older engines), an AI change waiting (not touched by reading), empty values (no shelf count, no drawer count)."""
import os, sys, tempfile, shutil
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from types import SimpleNamespace as NS
import pytest
from desk import engines, spec
from desk.reading import read_line
from desk.sources import sample


def _need():
    if not engines.ENGINES_DIR or not os.path.exists(os.path.join(engines.ENGINES_DIR, "templates", "item_open_storage.json")):
        pytest.skip("needs the approved engines with the open storage template (engines #68)")


def _order():
    o = sample.SampleSource().get_order("Q-2026-10-444")
    return NS(client=NS(name=o.client_name), delivery=o.delivery, source_ref=o.ref)


def build(name, desc, answers=None, edir=None):
    return spec.build(edir or engines.ENGINES_DIR, _order(), NS(name=name, description=desc, qty=1), read_line(name, desc), answers or {}, 1)


def test_variants():
    f = lambda n, d: spec.variant("storage", n, read_line(n, d)["fields"], d)
    assert f("Open Storage", "Size: L1800 D400 H1200") == "open"
    assert f("Open shelving unit", "Size: L900 D400 H2100") == "open"
    assert f("Open storage with shutters", "Size: L900 D400 H1200") != "open"
    assert f("Storage 3 Drawer 3 Shutter", "Size: L1500 D450 H750") == "console"
    assert f("Storage 1 Drawer 2 Shutter", "Size: L900 D450 H750") == "mixed"
    assert spec.template_label(("storage", "open")) == "open storage (shelves, no shutters)"


def test_open_storage_spans_and_shelves():
    _need()
    m = build("Open Storage", "Size: L1800 D400 H1200")["model"]
    assert m["no_fronts"] is True and m["shutters"] == 2 and m["groups"] == [1, 1]          # 1764 clear: two spans under 1000
    assert m["shelves"] == 2                                                              # about 330 openings in 1064
    m = build("Open Storage", "Size: L900 D400 H2100")["model"]
    assert m["shutters"] == 1 and "groups" not in m and m["shelves"] == 5
    m = build("Open Storage", "Size: L900 D400 H1200\n3 shelves")["model"]                # the description wins
    assert m["shelves"] == 3
    m = build("Open Storage", "Size: L900 D400 H1200", {"shelves": "1"})["model"]          # the answer wins
    assert m["shelves"] == 1


def test_console_counts_and_hardware():
    _need()
    sp = build("Storage 2 Drawer 2 Shutter", "Size: L750 D400 H750\n1 shelf")
    m = sp["model"]
    assert (m["type"], m["bays"], m["shutters_per_bay"], m["shelves"]) == ("console", 2, 1, 1)
    hw = [h["desc"] for h in sp["hardware"]]
    assert "Telescopic channel 400, normal (2 pairs)" in hw and "Soft-close hinge x4, 2 shutters" in hw and hw[2].startswith("Drawer lock x2")
    m = build("Storage ESP 07", "Size: L1500 D450 H750\n2 drawers over 4 shutters")["model"]   # a pair under each drawer
    assert m["bays"] == 2 and "shutters_per_bay" not in m
    with pytest.raises(spec.CannotDraw, match="one drawer over one shutter"):
        build("Storage ESP 08", "Size: L1500 D450 H750\n2 drawers over 3 shutters")
    with pytest.raises(spec.CannotDraw, match="How many drawers"):                          # empty: no drawer count
        build("Storage drawers over shutters", "Size: L900 D450 H750")


def test_older_engines_keep_the_old_way():
    _need()
    old = tempfile.mkdtemp()
    shutil.copytree(os.path.join(engines.ENGINES_DIR, "templates"), os.path.join(old, "templates"))
    for t in ("item_open_storage.json", "item_console_drawers_over_shutters.json"):
        os.remove(os.path.join(old, "templates", t))
    with pytest.raises(spec.CannotDraw, match="open storage"):
        build("Open Storage", "Size: L1800 D400 H1200", edir=old)
    m = build("Storage 2 Drawer 2 Shutter", "Size: L750 D400 H750\n1 shelf", edir=old)["model"]
    assert m["type"] == "storage_combo" and [b["type"] for b in m["bays"]] == ["drawers", "shutters"]
    with pytest.raises(spec.CannotDraw, match="above or below"):
        build("Storage ESP 06", "Size: L900 D450 H750\n2 drawers over 2 shutters", edir=old)


def test_draws_on_the_engine():
    _need()
    for name, desc in (("Open Storage", "Size: L1800 D400 H1200"), ("Storage 2 Drawer 2 Shutter", "Size: L750 D400 H750\n1 shelf")):
        sp = build(name, desc)
        files = engines.draw(sp, "t/%s" % name.replace(" ", "_"))
        assert files.get("pdf") and os.path.exists(files["pdf"]), files


def test_rafix_or_adjustable_from_the_description():
    _need()
    has = '"rafix"' in open(os.path.join(engines.ENGINES_DIR, "tool", "encore_drawing.py"), encoding="utf-8").read()
    m = build("Open Storage", "Size: L900 D400 H2100\nShelves: Rafix")["model"]
    assert m.get("shelf_type") == ("rafix" if has else None)
    m = build("Open Storage", "Size: L900 D400 H2100\nAdjustable shelves")["model"]
    assert m.get("shelf_type") == ("adjustable" if has else None)
    assert "shelf_type" not in build("Open Storage", "Size: L900 D400 H2100")["model"]                  # default: fixed
    if has:
        files = engines.draw(build("Open Storage", "Size: L1800 D400 H2100\nShelves: Rafix"), "t/rafix")
        assert files.get("pdf") and all(ch["ok"] for ch in files.get("checks", []))
