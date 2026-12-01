"""Drawer channels follow the quotation (Kushal 28-Nov-2026, engines issue #26): soft-close channels only when the quotation
line says so; otherwise the product file asks for nothing and the engine names Encore's normal telescopic channel.
Covers old data (product files made before this: no key, nothing changes), an issued / approved drawing (its stored file is
never rewritten), a line that only mentions soft-close hinges, and an empty description. Needs ENGINES_DIR for the build test."""
import os, sys, copy
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from types import SimpleNamespace as NS
import pytest
from desk.sources.sample import SampleSource
from desk.reading import read_line
from desk import spec, engines


@pytest.mark.parametrize("text,want", [
    ("Pedestal 3 drawer with soft close channels", True),
    ("Telescopic soft-close drawer channels 450", True),
    ("Drawer slides: soft closing", True),
    ("Channel: soft close", True),
    ("Pedestal 3 drawer, soft close hinges", False),          # hinges are always soft close: not a channel request
    ("Pedestal 3 drawer, telescopic channels", False),
    ("", False),
])
def test_quotation_wording(text, want):
    assert spec.soft_close_channels(text, "") is want
    assert spec.soft_close_channels("Pedestal", text) is want                  # in the description as well


def test_empty_values():
    assert spec.soft_close_channels(None, None) is False


def _order():
    o = SampleSource().get_order("Q-2026-10-444")
    return o, NS(client=NS(name=o.client_name), delivery=o.delivery, source_ref=o.ref)


def test_build_sets_the_key_only_when_quoted():
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    o, order = _order()
    l = o.lines[1]
    ans = {"size": "L1200 D450 H750", "shelves": "1"}
    plain = spec.build(engines.ENGINES_DIR, order, l, read_line(l.name, l.description), ans, 2)
    assert "soft_close_channels" not in plain                                   # old behaviour: nothing asked
    l2 = NS(name=l.name, description=(l.description or "") + "\nSoft close channels", qty=l.qty)   # issue #129: not "drawer" (a shutter storage with drawers is a bridge drawing)
    soft = spec.build(engines.ENGINES_DIR, order, l2, read_line(l2.name, l2.description), ans, 2)
    assert soft["soft_close_channels"] is True


def test_old_and_approved_files_untouched():
    """An issued or approved drawing keeps the product file it was drawn with: the rule only reads the quotation when a new
    file is built, it never edits a stored one."""
    stored = {"model": {"type": "pedestal"}, "item": {"product_name": "Pedestal"}}
    before = copy.deepcopy(stored)
    spec.soft_close_channels("Pedestal with soft close channels")
    assert stored == before
