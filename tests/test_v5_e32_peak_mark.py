"""Plan row E32 (engines #32, Kushal 28-Nov-2026): Peak legs are bought complete from the vendor. Production and vendor sets
ask the engine (v68+) to list them as BOUGHT FROM VENDOR on the Metal Shop sheet ("peak_bought_mark"); the engine adds the
line only for products with Peak legs and never on the client drawing. Covers: the mark on production sets only, a value
already in the product file kept, old specs (no model, empty values), a drawing with an AI change waiting, an approved
(locked) client drawing not touched, and a real production set of a Peak table with the approved engines."""
import copy, os, sys, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.sqlite3")
os.environ["FILES_DIR"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pytest
from desk import engines

PEAK = {"item": {"product_name": "Peak table", "product_code": "3000 x 1200 x 750"},
        "model": {"type": "peak_table", "L": 3000, "D": 1200, "H": 750, "top_t": 25, "leg_x0": 450}}


def test_mark_added_to_a_copy():
    sp = copy.deepcopy(PEAK)
    out = engines.shop_marks(sp)
    assert out["model"]["peak_bought_mark"] is True
    assert "peak_bought_mark" not in sp["model"]                    # the product's own spec is not changed


@pytest.mark.parametrize("val", [False, True])
def test_value_in_the_product_file_kept(val):
    sp = copy.deepcopy(PEAK); sp["model"]["peak_bought_mark"] = val
    assert engines.shop_marks(sp)["model"]["peak_bought_mark"] is val


@pytest.mark.parametrize("sp", [None, {}, {"model": None}, {"model": "old text"}, {"item": {}}], ids=["none", "empty", "model_none", "model_text", "no_model"])
def test_old_and_empty_specs_pass_through(sp):
    assert engines.shop_marks(sp) == sp


def test_ai_change_waiting_kept_as_is():
    """A drawing with an AI change still waiting (Accept / Undo not pressed): every other value of the spec stays as it is."""
    sp = copy.deepcopy(PEAK); sp["model"]["L"] = 3200; sp["ai_note"] = "change waiting"
    out = engines.shop_marks(sp)
    assert out["model"]["L"] == 3200 and out["ai_note"] == "change waiting"
    out["model"].pop("peak_bought_mark")
    assert out == sp


def test_only_production_sets_get_it(monkeypatch):
    """draw_set (production / vendor) sends the mark; draw (the client drawing, also an approved / locked one) does not."""
    seen = []
    def fake_run(spec, edir):
        seen.append(copy.deepcopy(spec)); raise RuntimeError("stop here")
    monkeypatch.setattr(engines, "_run", fake_run)
    sp = dict(copy.deepcopy(PEAK), drawing_set="PRODUCTION")
    with pytest.raises(RuntimeError):
        engines.draw_set(sp, "t/peak/prod", "/x")
    client = dict(copy.deepcopy(PEAK), drawing={"approved": "CLIENT", "approval_date": "01 DEC 2026"})
    with pytest.raises(RuntimeError):
        engines.draw(client, "t/peak/client", "/x")
    assert seen[0]["model"]["peak_bought_mark"] is True
    assert "peak_bought_mark" not in seen[1]["model"]
    assert "peak_bought_mark" not in sp["model"]


def test_real_production_set_of_a_peak_table():
    if not engines.ENGINES_DIR:
        pytest.skip("ENGINES_DIR not set")
    import json
    edir = engines.dir_for(None)[0]
    sp = json.load(open(os.path.join(edir, "templates", "item_vertex_table_side_unit.json"), encoding="utf-8"))
    sp.update(model=copy.deepcopy(PEAK["model"]), drawing_set="PRODUCTION",
              production=dict(job_order="JO-E32", job_order_date="8 DEC 2026", deadline="15 DEC 2026"))
    files = engines.draw_set(sp, "t/peak/prodset", edir)
    titles = [f["title"] for f in files]
    assert titles[0] == "Complete product" and any("Metal" in t for t in titles), titles
    assert all(os.path.exists(f["pdf"]) and f["pages"] >= 1 for f in files)
