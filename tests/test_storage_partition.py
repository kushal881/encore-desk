"""Storage with 1 or 2 shutters (e.g. L900 D450 H750): the desk used to drop "partition_after" without saying how the shutters
are grouped, so the engine's default put a partition after shutter 2 - on the right side panel ("CLASH: 'side_R' and
'partition1' overlap"). The desk now writes one compartment ("groups": [shutters]) into the product file. Values only:
the engine is not changed. Needs ENGINES_DIR for the drawing parts."""
import os, sys, tempfile, copy
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
os.environ["DESK_DEV_LOGIN"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from types import SimpleNamespace as NS
from desk.sources.sample import SampleSource
from desk.reading import read_line
from desk import spec, engines, viewer

need_engines = pytest.mark.skipif(not os.path.exists(os.path.join(engines.ENGINES_DIR or "", "tool", "encore_drawing.py")),
                                  reason="needs ENGINES_DIR (a copy of the approved engines)")


def _storage():
    o = SampleSource().get_order("Q-2026-10-444")
    l = o.lines[1]
    return NS(client=NS(name=o.client_name), delivery=o.delivery, source_ref=o.ref), l, read_line(l.name, l.description)


def _build(size, changes=None, answers=None):
    order, l, read = _storage()
    return spec.build(engines.ENGINES_DIR, order, l, read, dict({"size": size}, **(answers or {})), 2, changes=changes)


def _partitions(model):
    return sorted(p["name"] for p in engines.model_parts(model) if p["name"].startswith("partition"))


def _draws(sp, key):
    r = engines.draw(sp, key)
    assert viewer.all_pass(r["checks"]), r["checks"]
    return r


# ---- the rule itself (no engine needed) -------------------------------------------------------------------------------

def test_rule_one_or_two_shutters_is_one_compartment():
    assert spec.storage_groups(dict(type="cabinet", shutters=2)) == dict(type="cabinet", shutters=2, groups=[2])
    assert spec.storage_groups(dict(type="cabinet", shutters=1)) == dict(type="cabinet", shutters=1, groups=[1])
    # a partition after shutter 2 with 2 shutters would sit on the side panel: dropped
    assert spec.storage_groups(dict(type="cabinet", shutters=2, partition_after=2)) == dict(type="cabinet", shutters=2, groups=[2])
    # a real partition asked for (after shutter 1 of 2): kept, no single compartment
    assert spec.storage_groups(dict(type="cabinet", shutters=2, partition_after=1, groups=[2])) == dict(type="cabinet", shutters=2, partition_after=1)


def test_rule_leaves_three_or_more_shutters_alone():
    for m in (dict(type="cabinet", shutters=3, partition_after=2), dict(type="cabinet", shutters=4), dict(type="cabinet", shutters=5)):
        assert spec.storage_groups(copy.deepcopy(m)) == m
    # groups that no longer add up to the shutters (shutters changed afterwards) are dropped, so the engine's own rule applies
    assert spec.storage_groups(dict(type="cabinet", shutters=3, groups=[2])) == dict(type="cabinet", shutters=3)


def test_empty_or_missing_values():
    assert spec.storage_groups(None) is None
    assert spec.storage_groups({}) == {}
    assert spec.storage_groups(dict(type="cabinet")) == dict(type="cabinet")                 # no shutters: engine default 3, untouched
    assert spec.storage_groups(dict(type="pedestal", shutters=1)) == dict(type="pedestal", shutters=1)   # other products untouched


def test_old_data_specs_from_earlier_versions():
    """A specification saved by an earlier desk (no "groups"): 3-shutter ones are unchanged; a 2-shutter one is mended."""
    old3 = dict(type="cabinet", L=1200, D=450, H=750, shutters=3, partition_after=2, shelves=1)
    assert spec.storage_groups(copy.deepcopy(old3)) == old3
    old2 = dict(type="cabinet", L=900, D=450, H=750, shutters=2, shelves=1)
    assert spec.storage_groups(copy.deepcopy(old2)) == dict(old2, groups=[2])


# ---- with the approved engine -------------------------------------------------------------------------------------------

@need_engines
def test_l900_draws_with_one_compartment():
    sp = _build("L900 D450 H750", answers={"shelves": "1"})
    m = sp["model"]
    assert (m["shutters"], m["groups"], "partition_after" in m) == (2, [2], False)
    assert _partitions(m) == []
    _draws(sp, "t900")


@need_engines
def test_shutters_changed_to_two_or_one():
    sp = _build("L1200 D450 H750", changes={"shutters": 2})
    assert (sp["model"]["shutters"], sp["model"]["groups"]) == (2, [2])
    _draws(sp, "t1200_2")
    sp = _build("L500 D450 H750", changes={"shutters": 1})
    assert (sp["model"]["shutters"], sp["model"]["groups"]) == (1, [1])
    _draws(sp, "t500_1")


@need_engines
def test_wider_storages_unchanged():
    """1200 / 1800 / 2400: the same values as before this fix (no "groups"), and they still draw."""
    for size, ns, pa, parts in (("L1200 D450 H750", 3, 2, ["partition1"]), ("L1800 D450 H750", 4, None, ["partition1"]),
                                ("L2400 D450 H750", 5, None, ["partition1"])):
        sp = _build(size)
        m = sp["model"]
        assert (m["shutters"], m.get("partition_after"), "groups" in m) == (ns, pa, False), size
        assert _partitions(m) == parts, size
        _draws(sp, "w" + size[1:5])


@need_engines
def test_ai_change_waiting_follows_the_shutters():
    """A trial (AI change not yet accepted) built through make_spec: model.* values written after the desk's own values."""
    from desk import app as desk_app, db
    order, l, read = _storage()
    line = NS(remake=None, confirmed={}, read=read, questions=[NS(key="size", answer="L900 D450 H750")], no=2, qty=l.qty,
              name=l.name, description=l.description, areas=[])
    with db.Session() as s:
        sp = desk_app.make_spec(s, order, line, extra={"model.shutters": 3})          # AI asks for 3 shutters on the 900 unit
        assert sp["model"]["shutters"] == 3 and "groups" not in sp["model"]
        _draws(sp, "ai3")
        sp = desk_app.make_spec(s, order, line, extra={"model.partition_after": 1})   # AI asks for a partition after shutter 1
        assert sp["model"].get("partition_after") == 1 and "groups" not in sp["model"]
        assert _partitions(sp["model"]) == ["partition1"]
        _draws(sp, "aipa")
        sp = desk_app.make_spec(s, order, line, extra={"model.groups": [1, 1]})      # an explicit grouping from the AI is kept as given
        assert sp["model"]["groups"] == [1, 1]
        sp = desk_app.make_spec(s, order, line)                                       # Undo: no trial values, back to one compartment
        assert sp["model"]["groups"] == [2]


@need_engines
def test_approved_drawing_is_not_rebuilt():
    """An approved / issued drawing is made again (remake) exactly from its saved specification: the rule is not re-applied."""
    order, l, _ = _storage()
    past = _build("L1200 D450 H750")
    past["model"]["groups"] = [1, 2]                                                    # whatever the approved drawing had
    again = spec.remake(order, NS(qty=1), past, 3)
    assert again["model"] == past["model"]


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
